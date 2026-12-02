"""Native Smart Insert command inputs and transactional sketch preview."""

from pathlib import Path
import traceback
from uuid import uuid4

import adsk.core
import adsk.fusion

from . import drag_graphics, frame_link, fusion_import, preview_source, svg_geometry
from .dimensions import SizeControls
from .manipulator import TransformControls, TriadControls


_RESOURCES = Path(__file__).with_name('resources')
_MODES = (('Fit', 'fit'), ('Stretch', 'stretch'), ('Original size', 'original'))
_ANCHORS = (
    ('Top left', 'top-left'), ('Top center', 'top-center'), ('Top right', 'top-right'),
    ('Center left', 'center-left'), ('Center', 'center'), ('Center right', 'center-right'),
    ('Bottom left', 'bottom-left'), ('Bottom center', 'bottom-center'), ('Bottom right', 'bottom-right'),
)


_ALIGN_HORIZONTAL = (('Left', 'center-left'), ('Center', 'center'), ('Right', 'center-right'))
_ALIGN_VERTICAL = (('Top', 'top-center'), ('Center', 'center'), ('Bottom', 'bottom-center'))
_RESET_FIELDS = ('X Distance', 'Y Distance', 'Z Angle', 'Scale Plane XY')


def _show(control, visible):
    if control.isVisible != visible:
        control.isVisible = visible


def _icon_list(inputs, id_, label, choices, default):
    control = inputs.addDropDownCommandInput(
        id_, label, adsk.core.DropDownStyles.LabeledIconDropDownStyle
    )
    for name, key in choices:
        control.listItems.add(name, key == default, str(_RESOURCES / key))
    return control


def _listen(event, base, callback):
    class Handler(base):
        def notify(self, args):
            callback(args)

    handler = Handler()
    event.add(handler)
    return handler


class _Dialog:
    def __init__(self, command):
        self.app = adsk.core.Application.get()
        self.design = adsk.fusion.Design.cast(self.app.activeProduct)
        self.owner_document = self.app.activeDocument
        self.sketch = adsk.fusion.Sketch.cast(self.app.activeEditObject)
        self.document = None
        self.bounds = None
        self.frame_sketch = None
        self.artwork_bounds = None
        self.source_document = None
        self.source_curves = None
        self.file_error = ''
        self.preview_error = ''

        self.graphics = None
        self.graphics_key = None
        self.graphics_pivot = None
        self._selected_target = None

        command.isExecutedWhenPreEmpted = False
        command.okButtonText = 'Insert'
        inputs = command.commandInputs
        self.browse = inputs.addBoolValueInput('svgFile', 'SVG file', False, '', False)
        self.browse.text = 'Choose file…'
        self.plane = inputs.addSelectionInput(
            'targetPlane', 'Sketch plane', 'Select a construction plane or a planar face'
        )
        self.plane.addSelectionFilter('ConstructionPlanes')
        self.plane.addSelectionFilter('PlanarFaces')
        self.plane.setSelectionLimits(0, 1)
        self.plane.tooltip = 'Create a sketch on this plane or face.'
        self.frame = inputs.addSelectionInput(
            'frame', 'Frame (optional)', 'Select a sketch profile or a closed contour'
        )
        self.frame.addSelectionFilter('Profiles')
        self.frame.addSelectionFilter('SketchCurves')
        self.frame.setSelectionLimits(0, 0)
        self.frame.tooltip = 'Select a profile or closed contour to fit the SVG to its frame.'
        self.extent = inputs.addDropDownCommandInput(
            'svgBounds', 'Use bounds of', adsk.core.DropDownStyles.TextListDropDownStyle
        )
        self.extent.listItems.add('SVG page', True)
        self.extent.listItems.add('Artwork', False)
        self.extent.tooltip = 'Artwork measures the imported paths and ignores empty margins in the SVG page.'
        self.scaling = _icon_list(inputs, 'scale', 'Fit to frame', _MODES, 'fit')
        self.anchor = _icon_list(inputs, 'anchor', 'Align from', _ANCHORS, 'center')
        self.fit_x = _icon_list(inputs, 'fitAlignX', 'Align', _ALIGN_HORIZONTAL, 'center')
        self.fit_y = _icon_list(inputs, 'fitAlignY', 'Align', _ALIGN_VERTICAL, 'center')
        self.anchor.tooltip = 'Match this point on the source bounds to the same point on the frame.'
        units = self.design.unitsManager.defaultLengthUnits if self.design else 'mm'
        self.inset = inputs.addValueInput(
            'frameInset', 'Inset', units, adsk.core.ValueInput.createByReal(0)
        )
        self.inset.minimumValue = 0
        self.inset.tooltip = 'Apply an equal margin inside all four sides of the frame.'
        self.link = inputs.addBoolValueInput('linkFrame', 'Link to frame', True, '', True)
        self.link.tooltip = 'Update the inserted curves when the source frame changes.'
        if self.link is None:
            self.transform = TransformControls(inputs, units)
            self.sizes = None
        else:
            self.transform = TriadControls(inputs)
            children = self.transform.group.children
            self.sizes = SizeControls(children, units)
            self.transform.create_fields()
            reset_all = children.addBoolValueInput('resetTransform', '', False, '', False)
            reset_all.text = 'Reset all'
            reset_all.isFullWidth = True
            reset_all.tooltip = 'Restore the size and Transform values for the current placement.'
            self.reset_field = children.addDropDownCommandInput(
                'resetTransformField', 'Reset field', adsk.core.DropDownStyles.TextListDropDownStyle
            )
            self.reset_field.listItems.add('Choose…', True)
            for name in _RESET_FIELDS:
                self.reset_field.listItems.add(name, False)
        self.command = command
        self.status = inputs.addTextBoxCommandInput('importStatus', '', '', 2, True)
        self.status.isFullWidth = True
        self._show_target_controls()
        self._show_alignment(None)
        self._status('Choose an SVG file.')
        self.handlers = [
            _listen(command.inputChanged, adsk.core.InputChangedEventHandler, self._changed),
            _listen(command.validateInputs, adsk.core.ValidateInputsEventHandler, self._validate),
            _listen(command.executePreview, adsk.core.CommandEventHandler, self._preview),
            _listen(command.mouseUp, adsk.core.MouseEventHandler, self._dragged),
            _listen(command.mouseDragEnd, adsk.core.MouseEventHandler, self._dragged),
            _listen(command.mouseDrag, adsk.core.MouseEventHandler, self._dragged),
            _listen(command.execute, adsk.core.CommandEventHandler, self._execute),
        ]
        if self.link is None:
            self.handlers.append(_listen(command.mouseMove, adsk.core.MouseEventHandler,
                                         self.transform.check_angle_origin))
        else:
            self._triad_event_id = f'4FusionLab_InsertTo_PlaceTriad_{uuid4().hex}'
            event = self.app.registerCustomEvent(self._triad_event_id)
            self.handlers.extend((
                _listen(event, adsk.core.CustomEventHandler, self._apply_triad_pose),
                _listen(command.destroy, adsk.core.CommandEventHandler, self._release_triad_event),
            ))

    def _status(self, message):
        if self.status.text != message:
            self.status.text = message

    def _choose_file(self):
        picker = self.app.userInterface.createFileDialog()
        picker.title = 'Insert SVG'
        picker.filter = 'Scalable Vector Graphics (*.svg)'
        picker.isMultiSelectEnabled = False
        if picker.showOpen() != adsk.core.DialogResults.DialogOK:
            return False

        filename = picker.filename
        self.browse.text = Path(filename).name
        self.browse.tooltip = filename
        self.document = None
        self.artwork_bounds = None
        self.source_document = None
        self.source_curves = None
        self.file_error = ''
        try:
            self.document = svg_geometry.read_svg(filename)
        except (ValueError, OSError) as exc:
            self.file_error = str(exc)
        return True

    def _changed(self, args):
        changed = args.input.id
        try:
            if changed == 'resetTransform':
                self.sizes.reset()
                self._reset_pose()
                self.command.doExecutePreview()
                return
            if changed == 'resetTransformField':
                index = self.reset_field.selectedItem.index
                if index:
                    self.reset_field.listItems.item(0).isSelected = True
                    self._reset_pose((index - 1,))
                    self.command.doExecutePreview()
                return
            if self.sizes is not None and self.sizes.handles(changed):
                self.preview_error = ''
                if self.sizes.changed(changed):
                    self._move_graphics()
                return
            if changed not in ('svgFile', 'frame', 'targetPlane', 'scale', 'anchor',
                               'fitAlignX', 'fitAlignY', 'svgBounds', 'frameInset', 'linkFrame'):
                if self.transform.handles(changed):
                    self.preview_error = ''
                    if self.transform.changed(changed):
                        self._move_graphics()
                return
            if changed == 'svgFile' and not self._choose_file():
                return
            if changed in ('frame', 'targetPlane'):
                self.bounds = None
                self.frame_sketch = None
                self._show_target_controls()
            self.preview_error = ''
        except Exception as exc:
            self.app.log(traceback.format_exc())
            self.preview_error = str(exc)

    def _reset_pose(self, axes=None):
        if axes is None:
            self.transform.reset()
        else:
            self.transform.reset(axes)
        self.graphics_pivot = None
        self.preview_error = ''

    def _sync_target_selection(self):
        selected = tuple(tuple(control.selection(i).entity for i in range(control.selectionCount))
                         for control in (self.frame, self.plane))
        if self._selected_target is not None and selected != self._selected_target:
            self.bounds = self.frame_sketch = None
            self._reset_pose()
        self._selected_target = selected

    def _dragged(self, _args):
        if self.transform.read_drag():
            self.preview_error = ''
            self._move_graphics()

    def _apply_triad_pose(self, _args):
        try:
            if self.transform.apply_position():
                self.app.activeViewport.refresh()
        except Exception as exc:
            self.app.log(traceback.format_exc())
            self.transform.hide()
            self.close()
            self.preview_error = f'Preview failed. {exc}'
            self._status(self.preview_error)

    def _release_triad_event(self, _args):
        self.app.unregisterCustomEvent(self._triad_event_id)

    def _move_graphics(self):
        if self.graphics:
            try:
                _, target, _ = self._placements()
                self._show_preview(target)
                self._dimensions(target)
            except Exception as exc:
                self.preview_error = str(exc)
                self._status(self.preview_error)

    def _show_preview(self, target):
        self.graphics.show(target)
        self.app.activeViewport.refresh()

    def close(self):
        if self.graphics:
            self.graphics.clear()
        self.graphics = self.graphics_key = self.graphics_pivot = None

    def _mode(self):
        if not self.frame.selectionCount:
            return 'original'
        return _MODES[self.scaling.selectedItem.index][1]

    def _show_target_controls(self):
        has_frame = bool(self.frame.selectionCount)
        has_plane = bool(self.plane.selectionCount)
        # Keep both available when starting outside a sketch. Once chosen, the
        # active target stays visible so the user can clear or replace it.
        _show(self.plane, self.sketch is None and (not has_frame or has_plane))
        _show(self.frame, self.sketch is not None or not has_plane or has_frame)
        _show(self.scaling, has_frame)
        _show(self.inset, has_frame)
        _show(self.link, has_frame and self._mode() in ('fit', 'stretch'))

    def _show_alignment(self, fit_options):
        _show(self.anchor, bool(self.frame.selectionCount) and self._mode() == 'original')
        _show(self.fit_x, bool(fit_options and 'center-left' in fit_options))
        _show(self.fit_y, bool(fit_options and 'top-center' in fit_options))

    def _destination(self):
        if self.document is None:
            raise ValueError(self.file_error or 'Choose an SVG file.')
        if not self.design or not self.design.isValid or self.app.activeDocument != self.owner_document:
            raise ValueError('Open a Fusion design to insert an SVG.')
        if self.sketch and (not self.sketch.isValid or self.app.activeEditObject != self.sketch):
            raise ValueError('The destination sketch is no longer being edited.')
        if self.sizes is not None:
            self._sync_target_selection()
        if self.frame.selectionCount:
            if self.plane.selectionCount:
                raise ValueError('Choose a sketch frame or a new sketch plane.')
            if self.bounds is None:
                entities = [self.frame.selection(i).entity for i in range(self.frame.selectionCount)]
                self.frame_sketch = self.sketch or entities[0].parentSketch
                self.bounds = fusion_import.frame_bounds(self.frame_sketch, entities)
            if not self.frame_sketch.isValid:
                raise ValueError('The frame sketch is no longer available.')
            return self.frame_sketch, None
        if self.sketch:
            return self.sketch, None
        plane = self.plane.selection(0).entity if self.plane.selectionCount else None
        fusion_import.validate_plane(plane)
        return None, plane

    def _use_artwork(self):
        return self.extent.selectedItem.index == 1

    def _needs_artwork_bounds(self):
        return self._use_artwork() or not self.frame.selectionCount

    def _placements(self):
        frame = self.bounds if self.frame.selectionCount else None
        mode = self._mode()
        artwork = self.artwork_bounds if self._use_artwork() else None
        if frame and not self.inset.isValidExpression:
            raise ValueError('Enter a valid inset distance.')
        inset = self.inset.value * 10 if frame else 0
        fit_options = None
        anchor = 'center'
        if mode == 'fit':
            fit_options = svg_geometry.fit_anchors(self.document, frame, bounds=artwork, inset_mm=inset)
            if 'center-left' in fit_options:
                anchor = _ALIGN_HORIZONTAL[self.fit_x.selectedItem.index][1]
            elif 'top-center' in fit_options:
                anchor = _ALIGN_VERTICAL[self.fit_y.selectedItem.index][1]
        elif mode == 'original' and frame:
            anchor = _ANCHORS[self.anchor.selectedItem.index][1]
        self._show_alignment(fit_options)
        settings = dict(mode=mode, anchor=anchor, bounds=artwork, inset_mm=inset)
        if frame is None and self.artwork_bounds is not None:
            x0, y0, x1, y1 = self.artwork_bounds
            settings['free_pivot'] = ((x0 + x1) / 2, (y0 + y1) / 2)
        baseline = svg_geometry.placement(self.document, frame, **settings)
        if self.sizes is not None:
            left, bottom, right, top = baseline.selected_box
            original_w, original_h = self.document.width_mm, self.document.height_mm
            if artwork is not None:
                original_w, original_h = artwork[2] - artwork[0], artwork[3] - artwork[1]
            aspect = original_w / original_h if original_w > 0 and original_h > 0 else None
            width_factor, height_factor = self.sizes.update(right - left, top - bottom, aspect)
            if width_factor != 1 or height_factor != 1:
                settings.update(width_factor=width_factor, height_factor=height_factor)
        dx, dy, angle, scale = self.transform.values()
        settings.update(x_mm=dx, y_mm=dy, rotation=angle, scale=scale)
        target = svg_geometry.placement(self.document, frame, **settings)
        return baseline, target, settings

    def _dimensions(self, target):
        left, bottom, right, top = target.selected_box
        self._status(f'SVG page   {self.document.width_mm:.6g} × {self.document.height_mm:.6g} mm\n'
                     f'Insert   {right - left:.6g} × {top - bottom:.6g} mm')

    def _validate(self, args):
        try:
            self._show_target_controls()
            self._destination()
        except Exception as exc:
            args.areInputsValid = False
            self._show_alignment(None)
            self.transform.hide()
            self._status(str(exc))
            return
        try:
            if self.preview_error:
                raise ValueError(self.preview_error)
            if self._needs_artwork_bounds() and self.artwork_bounds is None:
                # A temporary measuring sketch is allowed only in preview/execute.
                self._show_alignment(None)
                self._status('Measuring artwork…')
            else:
                _, target, _ = self._placements()
                self._dimensions(target)
            args.areInputsValid = True
        except Exception as exc:
            args.areInputsValid = False
            self._status(str(exc))

    def _linked(self, settings):
        return self.frame.selectionCount and self.link.value and settings['mode'] in ('fit', 'stretch')

    def _preview_graphics(self, sketch, plane):
        # Keep the SVG in its own coordinate system. Frame and Transform
        # changes then affect only the graphics matrix and the outline.
        key = (self.document, sketch, plane)
        destination = sketch
        try:
            if self.graphics is None or self.graphics_key != key:
                self.close()
                destination = fusion_import.sketch_for_target(self.design, sketch, plane)
                source = svg_geometry.Placement(0, 0, self.document.width_mm, self.document.height_mm)
                if self.source_document is not self.document:
                    curves = preview_source.simple_curves(self.document)
                    if curves is None:
                        curves = fusion_import.source_curves(destination, self.document)
                    self.source_curves = curves
                    self.source_document = self.document
                self.graphics = drag_graphics.DragGraphics.capture(destination, self.source_curves, source)
                self.graphics_key = key
            if self._needs_artwork_bounds() and self.artwork_bounds is None:
                self.artwork_bounds = self.graphics.artwork_bounds()
            baseline, target, _ = self._placements()
            if baseline.pivot != self.graphics_pivot or not self.transform.group.isVisible:
                if destination is None:
                    destination = fusion_import.sketch_for_target(self.design, sketch, plane)
                if self.transform.position(destination, baseline.pivot):
                    # Fusion ignores writes to the native triad during executePreview.
                    self.app.fireCustomEvent(self._triad_event_id)
                self.graphics_pivot = baseline.pivot
            outline = None
            if not self.frame.selectionCount:
                outline = (self.artwork_bounds if self._use_artwork() else
                           (0, 0, self.document.width_mm, self.document.height_mm))
            self.graphics.set_outline(outline)
        finally:
            if sketch is None and destination is not None and destination.isValid:
                destination.deleteMe()
        self._show_preview(target)
        self._dimensions(target)

    def _insert(self, sketch, plane):
        destination = fusion_import.sketch_for_target(self.design, sketch, plane)
        try:
            if self._needs_artwork_bounds() and self.artwork_bounds is None:
                self.artwork_bounds = fusion_import.measure_artwork(destination, self.document)
            _, target, settings = self._placements()
            if self._linked(settings):
                entities = [self.frame.selection(i).entity for i in range(self.frame.selectionCount)]
                curves = self.source_curves if self.source_document is self.document else None
                frame_link.insert(destination, self.document, target, entities, source_curves=curves,
                                  **settings)
            else:
                fusion_import.import_svg(destination, self.document, target, self.bounds)
            self._dimensions(target)
        except Exception:
            if sketch is None and destination.isValid:
                destination.deleteMe()
            raise

    def _preview(self, args):
        args.isValidResult = False
        try:
            sketch, plane = self._destination()
        except Exception as exc:
            self._status(str(exc))
            self.transform.hide()
            self.close()
            return
        try:
            self._preview_graphics(sketch, plane)
            self.preview_error = ''
        except Exception as exc:
            self.app.log(traceback.format_exc())
            self.transform.hide()
            self.close()
            self.preview_error = f'Preview failed. {exc}'
            self._status(self.preview_error)

    def _execute(self, args):
        try:
            self.close()
            self.transform.read_drag()
            self._insert(*self._destination())
        except Exception as exc:
            self.app.log(traceback.format_exc())
            args.executeFailed = True
            args.executeFailedMessage = f'SVG insert failed. {exc}'


def attach(command):
    """Return the command session. Its owner retains it until command.destroy."""
    return _Dialog(command)
