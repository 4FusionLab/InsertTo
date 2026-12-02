"""Maintain fitted SVG geometry when a linked sketch frame changes."""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
import traceback
from uuid import uuid4

from . import fusion_import, svg_geometry


_RECORD = '4FusionLab.InsertTo.FrameLink.v1'
_CURVES = '4FusionLab.InsertTo.LinkedCurves.v1'
_CURVE_INDEX = '4FusionLab.InsertTo.CurveTokens.v1'
# Attribute values have a 2 MiB limit. Leave room even for UTF-16 storage.
_MAX_INDEX_CHARS = 1024 * 1024 - 1
_REFRESH = '4FusionLab_InsertTo_RefreshFrames'
_CHECK = '4FusionLab_InsertTo_CheckFrames'
_listeners = None


@dataclass(frozen=True)
class _Page:
    width_mm: float
    height_mm: float


def _pose(target):
    return [target.left_mm, target.bottom_mm, target.width_mm, target.height_mm, target.rotation]


def _same_pose(a, b):
    return all(math.isclose(x, y, rel_tol=1e-12, abs_tol=1e-7) for x, y in zip(a, b))


def _matrix(old, new):
    import adsk.core

    a, b, c, d, tx, ty = svg_geometry.placement_delta(old, new)
    matrix = adsk.core.Matrix3D.create()
    for row, values in enumerate(((a, c, 0, tx / 10), (b, d, 0, ty / 10))):
        for col, value in enumerate(values):
            matrix.setCell(row, col, value)
    return matrix


def _frame_reference(sketch, selected):
    import adsk.fusion

    frame = fusion_import.frame_bounds(sketch, selected)
    profile = adsk.fusion.Profile.cast(selected[0])
    curves = list(selected)
    if not profile and len(curves) == 1 and not fusion_import._closed_chain(curves):
        curves = list(sketch.findConnectedCurves(selected[0]))
        if not fusion_import._closed_chain(curves):
            loop = fusion_import._isolated_profile_loop(sketch, selected[0])
            profile = loop.parentProfile if loop else None
    if profile:
        outer = next(loop for loop in profile.profileLoops if loop.isOuter)
        curves = [edge.sketchEntity for edge in outer.profileCurves]
        # Profile portions may be trimmed by intersections. In that case the
        # whole defining curves do not represent the selected frame.
        try:
            candidate = fusion_import.frame_bounds(sketch, curves)
            if not _same_pose((*frame, frame.angle), (*candidate, candidate.angle)):
                curves = []
        except (ValueError, RuntimeError):
            curves = []
    return {'curves': [c.entityToken for c in curves],
            'axis': fusion_import.capture_frame_axis(curves, frame),
            'profile': profile.entityToken if profile else None}


def _resolve_frame(design, sketch, reference):
    def resolve(token):
        entities = design.findEntityByToken(token)
        if len(entities) == 1 and entities[0].parentSketch == sketch:
            return entities[0]
        return None

    # Whole source edges survive profile subdivision caused by the artwork.
    curves = [resolve(token) for token in reference['curves']]
    if curves and all(curves):
        if reference.get('axis'):
            oriented = fusion_import.resolve_frame_axis(curves, reference['axis'])
            if oriented is not None:
                return oriented
        return fusion_import.frame_bounds(sketch, curves)
    if reference['profile']:
        profile = resolve(reference['profile'])
        if profile:
            return fusion_import.frame_bounds(sketch, [profile])
    raise ValueError('The linked frame is missing or has changed topology.')


class _RestoreFailed(RuntimeError):
    """The entire Fusion command transaction must roll back."""


@contextmanager
def _batch_edit(sketch):
    """Solve once while keeping downstream features out of the deferred edit."""
    if sketch.isComputeDeferred:
        yield
        return
    timeline = sketch.parentComponent.parentDesign.timeline
    marker = timeline.markerPosition if timeline else 0
    moved = False
    try:
        if timeline and timeline.count:
            item = sketch.timelineObject
            index = item.index if item else -1
            if index < 0 or marker <= index:
                # A suppressed sketch or collapsed timeline group has no safe
                # marker to roll to. Keep Fusion's normal per-curve solve.
                yield
                return
            if marker != index + 1:
                moved = True
                try:
                    rolled = item.rollTo(False)
                except RuntimeError:
                    rolled = False
                if not rolled:
                    # Some edit contexts prohibit moving the timeline.
                    # Retain the usual eager insert in the original context.
                    if timeline.markerPosition != marker:
                        timeline.markerPosition = marker
                    yield
                    return
        sketch.isComputeDeferred = True
        try:
            yield
        finally:
            try:
                sketch.isComputeDeferred = False
            except Exception as error:
                raise _RestoreFailed('Fusion could not recompute the linked sketch.') from error
    finally:
        if moved and timeline.markerPosition != marker:
            try:
                timeline.markerPosition = marker
            except Exception as error:
                raise _RestoreFailed('Fusion could not restore the timeline position.') from error


def insert(sketch, doc, target, frame_entities, mode, anchor, *, bounds=None, inset_mm=0,
           x_mm=0, y_mm=0, rotation=0, width_factor=1, height_factor=1, scale=1, source_curves=None):
    """Create associative curves and their record in the execute transaction."""
    if mode not in ('fit', 'stretch'):
        raise ValueError('A frame link requires Fit or Stretch.')
    reference = _frame_reference(sketch, list(frame_entities))
    geometry = fusion_import.source_curves(sketch, doc) if source_curves is None else source_curves
    if not geometry:
        raise ValueError('The SVG contains no curves that can be linked.')
    matrix = _matrix(svg_geometry.Placement(0, 0, doc.width_mm, doc.height_mm), target)
    link_id = uuid4().hex
    added = []
    with _batch_edit(sketch):
        splines = sketch.sketchCurves.sketchFixedSplines
        index_attr = None
        try:
            for source in geometry:
                # A preview can own these transient curves until command teardown.
                nurbs = (source.copy() if source.objectType == 'adsk::core::NurbsCurve3D'
                         else source.asNurbsCurve)
                if not nurbs or not nurbs.transformBy(matrix):
                    raise ValueError('Fusion could not position a linked SVG curve.')
                curve = splines.addByNurbsCurve(nurbs)
                if not curve:
                    raise ValueError('Fusion could not create a linked SVG curve.')
                added.append(curve)
            record = {'frame': reference, 'page': [doc.width_mm, doc.height_mm],
                      'pose': _pose(target), 'count': len(added),
                      'options': dict(mode=mode, anchor=anchor, bounds=bounds, inset_mm=inset_mm,
                                      x_mm=x_mm, y_mm=y_mm, rotation=rotation, scale=scale)}
            if width_factor != 1 or height_factor != 1:
                record['options'].update(width_factor=width_factor, height_factor=height_factor)
            tokens = [curve.entityToken for curve in added]
            encoded = json.dumps(tokens, separators=(',', ':'))
            if all(tokens) and len(encoded) <= _MAX_INDEX_CHARS:
                index_attr = sketch.attributes.add(_CURVE_INDEX, link_id, encoded)
                if not index_attr:
                    raise ValueError('Fusion could not save the linked curve references.')
                record['curveIndex'] = True
            else:
                for curve in added:
                    if not curve.attributes.add(_CURVES, link_id, '1'):
                        raise ValueError('Fusion could not tag a linked curve.')
            if not sketch.attributes.add(_RECORD, link_id, json.dumps(record)):
                raise ValueError('Fusion could not save the frame link.')
        except Exception:
            if index_attr and index_attr.isValid:
                index_attr.deleteMe()
            for curve in reversed(added):
                if curve.isValid:
                    curve.deleteMe()
            raise


def _changed(design, attr):
    sketch = attr.parent
    if not sketch or not sketch.isValid:
        return None
    record = json.loads(attr.value)
    frame = _resolve_frame(design, sketch, record['frame'])
    target = svg_geometry.placement(_Page(*record['page']), frame, **record['options'])
    if _same_pose(record['pose'], _pose(target)):
        return None
    return record, target


def _owned_curves(design, attr, record):
    sketch = attr.parent
    if not record.get('curveIndex'):
        # Earlier drawings and oversized token lists store ownership on the curves.
        curves = [tag.parent for tag in design.findAttributes(_CURVES, attr.name)]
        return [c for c in curves if c and c.isValid and c.parentSketch == sketch
                and c.objectType == 'adsk::fusion::SketchFixedSpline']

    import adsk.core

    index = sketch.attributes.itemByName(_CURVE_INDEX, attr.name)
    if not index:
        return []
    tokens = json.loads(index.value)
    if not isinstance(tokens, list) or len(tokens) != record['count']:
        return []
    curves = adsk.core.ObjectCollection.create()
    for token in tokens:
        if not isinstance(token, str) or not token:
            return []
        matches = design.findEntityByToken(token)
        if len(matches) != 1:
            return []
        curve = matches[0]
        if (not curve.isValid or curve.objectType != 'adsk::fusion::SketchFixedSpline'
                or curve.parentSketch != sketch or curves.contains(curve)):
            return []
        if not curves.add(curve):
            return []
    return curves


def _refresh(attr, record, target, curves):
    matrix = _matrix(svg_geometry.Placement(*record['pose']), target)
    edits = []
    for curve in curves:
        original = curve.geometry
        updated = original.copy()
        if not updated.transformBy(matrix):
            raise ValueError('Fusion could not transform a linked curve.')
        edits.append((curve, original, updated))

    with _batch_edit(attr.parent):
        applied = []
        try:
            for curve, original, updated in edits:
                if not curve.replaceGeometry(updated):
                    raise ValueError('Fusion could not update a linked curve.')
                applied.append((curve, original))
            attr.value = json.dumps(dict(record, pose=_pose(target)))
        except Exception:
            try:
                for curve, original in reversed(applied):
                    if not curve.replaceGeometry(original):
                        raise _RestoreFailed('Fusion could not restore a linked curve.')
            except Exception as error:
                raise _RestoreFailed('Fusion could not restore the linked geometry.') from error
            raise


def _attach(event, base, notify):
    class Handler(base):
        def notify(self, args):
            notify(args)

    handler = Handler()
    event.add(handler)
    return event, handler


class _Listeners:
    def __init__(self, app):
        self.app = app
        self.ui = app.userInterface
        self.handlers = []
        self.pending = False
        self.history_changed = False
        self.suppressed = {}
        self.definition = None
        self.event = None
        self.running = False
        self.dispatched = False

    def start(self):
        import adsk.core

        self.definition = self.ui.commandDefinitions.addButtonDefinition(
            _REFRESH, 'Update linked SVG', 'Update SVG curves from their sketch frames.'
        )
        self.event = self.app.registerCustomEvent(_CHECK)
        self.handlers = [
            _attach(self.definition.commandCreated, adsk.core.CommandCreatedEventHandler, self.created),
            _attach(self.event, adsk.core.CustomEventHandler, self.check),
            _attach(self.ui.commandTerminated, adsk.core.ApplicationCommandEventHandler, self.terminated),
            _attach(self.app.documentActivated, adsk.core.DocumentEventHandler, self.schedule),
            _attach(self.app.documentOpened, adsk.core.DocumentEventHandler, self.schedule),
        ]
        self.schedule()

    def schedule(self, args=None):
        if not self.pending and not self.running and not self.dispatched:
            self.pending = True
            self.app.fireCustomEvent(_CHECK)

    def terminated(self, args):
        if args.commandId in (_REFRESH, 'SelectCommand'):
            return
        if 'undo' in args.commandId.lower() or 'redo' in args.commandId.lower():
            self.history_changed = True
        self.schedule()

    def design(self):
        import adsk.fusion

        design = adsk.fusion.Design.cast(self.app.activeProduct)
        if design and (not design.timeline or design.timeline.markerPosition == design.timeline.count):
            return design
        return None

    def changes(self, design):
        for attr in design.findAttributes(_RECORD, ''):
            try:
                change = _changed(design, attr)
            except (ValueError, TypeError, RuntimeError, KeyError) as error:
                self.app.log(f'Smart Insert frame link: {error}')
                continue
            key = (self.app.activeDocument.creationId, attr.name)
            if self.history_changed:
                if change:
                    self.suppressed[key] = _pose(change[1])
                else:
                    self.suppressed.pop(key, None)
            elif change:
                last = self.suppressed.get(key)
                if last is None or not _same_pose(last, _pose(change[1])):
                    try:
                        curves = _owned_curves(design, attr, change[0])
                    except (ValueError, TypeError, RuntimeError) as error:
                        self.app.log(f'Smart Insert curve references: {error}')
                        continue
                    if len(curves) == change[0]['count']:
                        yield attr, *change, curves
            else:
                self.suppressed.pop(key, None)

    def check(self, args):
        self.pending = False
        if self.running or self.dispatched or self.ui.activeCommand != 'SelectCommand':
            return
        try:
            design = self.design()
            if design and next(self.changes(design), None):
                self.dispatched = True
                if not self.definition.execute():
                    self.dispatched = False
            self.history_changed = False
        except Exception:
            self.app.log(traceback.format_exc())

    def created(self, args):
        import adsk.core

        command = args.command
        command.isAutoExecute = True
        execute = _attach(command.execute, adsk.core.CommandEventHandler, self.execute)
        self.handlers.append(execute)

        def destroyed(_args):
            self.dispatched = False
            self.handlers.remove(execute)
            self.handlers.remove(destroy)

        destroy = _attach(command.destroy, adsk.core.CommandEventHandler, destroyed)
        self.handlers.append(destroy)

    def execute(self, args):
        self.running = True
        try:
            design = self.design()
            if not design:
                return
            # A linked SVG can itself serve as the next SVG's frame. Resolve
            # the full chain inside this same undoable command.
            records = design.findAttributes(_RECORD, '')
            for _ in range(len(records)):
                updated = False
                for attr, record, target, curves in self.changes(design):
                    try:
                        _refresh(attr, record, target, curves)
                        updated = True
                    except _RestoreFailed:
                        raise
                    except (ValueError, RuntimeError) as error:
                        self.suppressed[(self.app.activeDocument.creationId, attr.name)] = _pose(target)
                        self.app.log(f'Smart Insert frame link: {error}')
                if not updated:
                    break
            else:
                if next(self.changes(design), None):
                    raise ValueError('The linked SVG frames have a circular dependency.')
        except Exception as error:
            # Failing a Fusion command rolls the whole refresh transaction back.
            args.executeFailed = True
            args.executeFailedMessage = f'Could not update linked SVG curves: {error}'
            self.app.log(traceback.format_exc())
        finally:
            self.running = False

    def stop(self):
        for event, handler in reversed(self.handlers):
            if event.isValid:
                event.remove(handler)
        self.handlers.clear()
        if self.event:
            self.app.unregisterCustomEvent(_CHECK)
        if self.definition and self.definition.isValid:
            self.definition.deleteMe()


def install(app):
    global _listeners
    if _listeners is None:
        _listeners = _Listeners(app)
        try:
            _listeners.start()
        except Exception:
            uninstall()
            raise


def uninstall():
    global _listeners
    if _listeners:
        try:
            _listeners.stop()
        finally:
            _listeners = None
