"""Trace Image command and its session-scoped raster and geometry caches."""

from dataclasses import dataclass
import math
from pathlib import Path
import traceback

import adsk.core

from . import fusion_import, image_trace, svg_geometry, trace_primitives, trace_render
from .dialog import _Dialog, _listen, _show


@dataclass(frozen=True)
class ImagePage:
    width_mm: float
    height_mm: float


_PREVIEW_MODES = ('source', 'overlay', 'filled')
_DENSE_CURVE_COUNT = 3000
_TRACE_INPUTS = {'imageWidth', 'traceDetail', 'traceSmallShapes', 'traceEdgeCoverage', 'tracePreviewMode',
                 'traceRecognizeCircles', 'traceRecognizeArcs', 'traceRecognizeEllipses'}


def _picked_pixel(world_point, transform, raster):
    # The preview uses (x, -y, 0) in image pixels before its placement matrix.
    if world_point is None:
        return None
    inverse = transform.copy()
    point = world_point.copy()
    if not inverse.invert() or not point.transformBy(inverse):
        return None
    x, y = math.floor(point.x), math.floor(-point.y)
    if 0 <= x < raster.width and 0 <= y < raster.height:
        return x, y
    return None


def _choices(inputs, id_, label, choices, selected):
    dropdown = inputs.addDropDownCommandInput(id_, label, adsk.core.DropDownStyles.TextListDropDownStyle)
    for index, name in enumerate(choices):
        dropdown.listItems.add(name, index == selected)
    return dropdown


class TraceDialog(_Dialog):
    file_id = 'traceFile'
    file_label = 'Image file'
    file_prompt = 'Choose a PNG or JPEG image.'
    frame_tooltip = 'Select a profile or closed contour to fit the image to its frame.'

    def __init__(self, command):
        self.raster = self.preview_renderer = None
        self.analysis = self.result = None
        self.seed = None
        self.defaults = None
        self._focus_pick = False
        self._dense_count = 0
        self._analysis_key = self._result_key = None
        self._outlines = None
        self._fits = {}
        command.setDialogMinimumSize(360, 240)
        command.setDialogInitialSize(460, 540)
        super().__init__(command)
        self.transform.group.isExpanded = False
        self.handlers.append(_listen(command.preSelect, adsk.core.SelectionEventHandler, self._preselect))

    def _source_options(self, inputs):
        real = adsk.core.ValueInput.createByReal
        self.detail = inputs.addIntegerSliderCommandInput('traceDetail', 'Outline detail', 0, 10)
        self.detail.valueOne = 5
        self.detail.setText('Simple', 'Detailed')
        self.detail.tooltip = 'Move left for fewer sketch curves or right to follow smaller bends.'
        self.small_shapes = inputs.addIntegerSliderCommandInput('traceSmallShapes', 'Remove small shapes', 0, 100)
        self.small_shapes.valueOne = 0
        self.small_shapes.tooltip = ('Remove separate shapes smaller than this area in source pixels (px²). '
                                     'Zero keeps all shapes. Holes stay with their surrounding shape.')
        self.recognition = inputs.addGroupCommandInput('traceRecognition', 'Recognize')
        self.recognition.isExpanded = True
        shapes = self.recognition.children
        self.circles = shapes.addBoolValueInput('traceRecognizeCircles', 'Circles', True, '', True)
        self.circles.tooltip = 'Use a single sketch circle for an outline that follows a full circle.'
        self.arcs = shapes.addBoolValueInput('traceRecognizeArcs', 'Arcs', True, '', True)
        self.arcs.tooltip = 'Use circular arcs for rounded sections. Full circles have a separate option.'
        self.ellipses = shapes.addBoolValueInput('traceRecognizeEllipses', 'Ellipses', True, '', True)
        self.ellipses.tooltip = 'Use a single sketch ellipse for a closed oval with unequal axes.'
        self.pick = inputs.addSelectionInput('traceSubject', 'Object', 'Click inside the object in the image.')
        self.pick.addSelectionFilter('CustomGraphics')
        self.pick.setSelectionLimits(0, 1)
        self.pick.isUseCurrentSelections = False
        self.pick.tooltip = 'Click inside the object or ink stroke you want to trace.'
        self.reset = inputs.addBoolValueInput('traceAutoSubject', 'Object', False, '', False)
        self.reset.text = 'Reset selection'
        self.reset.tooltip = 'Return to the outlines chosen when you opened the image.'

        self.view = inputs.addGroupCommandInput('traceView', 'More options')
        self.view.isExpanded = False
        self.coverage = self.view.children.addIntegerSliderCommandInput('traceEdgeCoverage', 'Edge coverage', 0, 100)
        self.coverage.valueOne = 50
        self.coverage.setText('Less', 'More')
        self.coverage.tooltip = 'The middle (50) uses the automatic boundary. Move right to include more of the image.'

        self.width = self.view.children.addValueInput('imageWidth', 'Image width', 'mm', real(10))
        self.width.tooltip = 'Set the physical width of the image. Height follows its aspect ratio.'
        self.preview_mode = _choices(self.view.children, 'tracePreviewMode', 'Preview',
                                     ('Source image', 'Contours over source', 'Filled result'), 1)
        self.confirm = inputs.addBoolValueInput('traceConfirmDense', 'Insert all sketch curves', True, '', False)
        self.confirm.isVisible = False
        self._show_trace_controls()

    def _show_trace_controls(self):
        loaded = self.raster is not None
        _show(self.pick, loaded and self.preview_mode.selectedItem.index != 2)
        _show(self.reset, loaded and self.seed is not None)
        _show(self.detail, loaded)
        _show(self.small_shapes, loaded)
        _show(self.recognition, loaded)
        # Growing an unpicked photo silhouette can jump to a different subject.
        _show(self.coverage, loaded and (self.defaults.is_artwork or self.seed is not None))
        _show(self.view, loaded)

    def _is_source_entity(self, entity):
        if self.preview_renderer is None or self.preview_renderer.raster is not self.raster:
            return False
        source = self.preview_renderer._source_entity
        return source is not None and (entity == source or getattr(entity, 'parent', None) == source)

    def _preselect(self, args):
        if args.activeInput and args.activeInput.id == self.pick.id:
            args.isSelectable = self._is_source_entity(args.selection.entity)

    def _pick_object(self):
        if not self.pick.selectionCount:
            return
        selection = self.pick.selection(0)
        seed = None
        if self._is_source_entity(selection.entity):
            seed = _picked_pixel(selection.point, self.preview_renderer._group.transform, self.raster)
        # Re-arm the input so the next click on the same image can pick another object.
        self.pick.clearSelection()
        if seed is not None:
            self.seed = seed
            self.preview_mode.listItems.item(1).isSelected = True
            self._show_trace_controls()
            self.preview_error = ''
        self.pick.hasFocus = True

    def _link_option(self, inputs):
        # The source raster is used only while this command is open.
        return None

    def _use_artwork(self):
        return False

    def _show_target_controls(self):
        super()._show_target_controls()
        _show(self.width, self._mode() == 'original')

    def _choose_file(self):
        picker = self.app.userInterface.createFileDialog()
        picker.title = 'Trace Image'
        picker.filter = 'PNG and JPEG images (*.png;*.jpg;*.jpeg)'
        picker.isMultiSelectEnabled = False
        if picker.showOpen() != adsk.core.DialogResults.DialogOK:
            return False
        self._load_file(picker.filename)
        return True

    def _load_file(self, filename):
        # The file chooser runs in inputChanged. Replace native graphics in
        # executePreview, after Fusion has finished changing the command inputs.
        self.document = self.raster = self.analysis = self.result = self._outlines = None
        self._fits.clear()
        self._analysis_key = self._result_key = None
        self.seed = None
        self._dense_count = 0
        self.confirm.value = False
        self.confirm.isVisible = False
        self.browse.text = Path(filename).name
        self.browse.tooltip = filename
        self.file_error = ''
        try:
            raster = image_trace.load_image(filename)
            width = raster.width * svg_geometry.MM_PER_PX
            self.width.value = width / 10
            self.defaults = image_trace.artwork_defaults(raster)
            self.preview_mode.listItems.item(1).isSelected = True
            self._focus_pick = True
            self.detail.valueOne = 5
            self.small_shapes.valueOne = 0
            self.arcs.value = self.circles.value = self.ellipses.value = True
            self.coverage.valueOne = 50
            self.document = ImagePage(width, raster.height * svg_geometry.MM_PER_PX)
            self.raster = raster
        except (ValueError, OSError) as exc:
            self.file_error = str(exc)
        self._show_trace_controls()

    def _changed(self, args):
        changed = args.input.id
        if changed == 'traceSubject':
            self._pick_object()
            return
        if changed == 'traceAutoSubject':
            self.seed = None
            self._focus_pick = True
            self._show_trace_controls()
            self.preview_error = ''
            return
        if changed in _TRACE_INPUTS and self.raster is not None:
            if changed == 'tracePreviewMode':
                self._show_trace_controls()
                self._focus_pick = self.pick.isVisible
            self.preview_error = ''
            return
        super()._changed(args)

    def _destination(self):
        sketch, plane = super()._destination()
        if sketch is not None:
            timeline = sketch.timelineObject
            if timeline and (timeline.isRolledBack or timeline.isSuppressed):
                raise ValueError('The destination sketch is unavailable at the current timeline position.')
        return sketch, plane

    def _placements(self):
        if self._mode() == 'original':
            if not self.width.isValidExpression or self.width.value <= 0:
                raise ValueError('Enter a positive image width.')
            width = self.width.value * 10
            self.document = ImagePage(width, width * self.raster.height / self.raster.width)
        return super()._placements()

    def _result(self, target):
        sx, sy = target.width_mm / self.raster.width, target.height_mm / self.raster.height
        detail = self.detail.valueOne
        if self.defaults.is_artwork:
            light = self.defaults.mode == 'light'
            if self.defaults.mode == 'alpha':
                mode = 'alpha'
                # The opacity comparison includes the threshold itself.
                cutoff = image_trace.ink_cutoff(self.defaults.threshold, self.coverage.valueOne, True)
            else:
                mode = 'ink'
                cutoff = image_trace.ink_cutoff(self.defaults.threshold, self.coverage.valueOne, light)
            if self.seed is not None:
                mode += '_object'
            key = (mode, cutoff, light, self.seed)
            tolerance_px = .65 * 2 ** ((5 - detail) / 5)
        else:
            cutoff = 128 if self.seed is None else round(255 * self.coverage.valueOne / 100)
            key = ('silhouette', cutoff, False, self.seed)
            tolerance_px = 2.5 * 2 ** ((5 - detail) / 2.5)
        # Detail is expressed in source pixels and never changes the foreground mask.
        tolerance = min(sx, sy) * tolerance_px
        if self._analysis_key != key:
            self.analysis = image_trace.analyze(self.raster, *key)
            self._analysis_key = key
            self._result_key = None
        result_key = (sx, sy, tolerance, self.small_shapes.valueOne * (sx * sy))
        if self._result_key != result_key:
            self._outlines = image_trace.trace(self.analysis, *result_key)
            self._result_key = result_key
            self._fits.clear()
        options = (self.circles.value, self.arcs.value, self.ellipses.value)
        if not any(options):
            self.result = self._outlines
        else:
            if options not in self._fits:
                self._fits[options] = trace_primitives.recognize(
                    self.analysis, self._outlines, sx, sy, tolerance, *options)
            self.result = self._fits[options]
        return self.result

    def _dimensions(self, target):
        result = self._result(target)
        count = result.curve_count
        dense_count = count if count > _DENSE_CURVE_COUNT else 0
        if dense_count != self._dense_count:
            self._dense_count = dense_count
            self.confirm.value = False
            _show(self.confirm, bool(dense_count))
        if not result.rings:
            if self.small_shapes.valueOne:
                self._status(f'No outlines at {self.small_shapes.valueOne} px². Reduce Remove small shapes.')
            elif self.pick.isVisible:
                self._status('No outline here. Click inside the object or an ink stroke.')
            else:
                self._status('No outline here. Choose Contours over source to pick an object.')
            return
        size = f'{target.width_mm:.6g} × {target.height_mm:.6g} mm'
        contours = len(result.rings)
        contour_label = 'contour' if contours == 1 else 'contours'
        counts = result.type_counts
        types = ', '.join(f'{n:,} {name}{"s" if n != 1 else ""}'
                          for n, name in zip(counts, ('line', 'arc', 'circle', 'ellipse')) if n)
        curve_label = 'sketch curve' if count == 1 else 'sketch curves'
        summary = f'{size}  ·  {contours} {contour_label}  ·  {count:,} {curve_label} ({types})'
        if dense_count:
            self._status(summary + '\nInsertion may take time. Reduce Outline detail or increase Remove small shapes.')
            return
        if self.small_shapes.valueOne:
            summary += f'\nMinimum shape area {self.small_shapes.valueOne} px²'
        elif self.pick.isVisible:
            summary += '\nClick another object to switch.' if self.seed else '\nClick inside an object to trace just that object.'
        self._status(summary)

    def _validate(self, args):
        super()._validate(args)
        # Validation can fire while Fusion is committing a command. Leave
        # native graphics to the preview, execute and destroy handlers.
        if not args.areInputsValid:
            return
        if self._dense_count and not self.confirm.value:
            args.areInputsValid = False
        elif self.result is not None and not self.result.rings:
            # Keep source/overlay visible so the user can pick another object.
            args.areInputsValid = False

    def _preview_graphics(self, sketch, plane):
        baseline, target, _ = self._placements()
        result = self._result(target)
        destination = fusion_import.sketch_for_target(self.design, sketch, plane)
        try:
            self.transform.position(destination, baseline.pivot)
            if self.preview_renderer is not None and self.preview_renderer.raster is not self.raster:
                self.close()
            if self.preview_renderer is None:
                self.preview_renderer = trace_render.Preview(self.raster)
            self.preview_renderer.draw(destination, target, result,
                                       _PREVIEW_MODES[self.preview_mode.selectedItem.index])
            if self._focus_pick and self.pick.isVisible:
                self._focus_pick = False
                self.pick.hasFocus = True
            self._dimensions(target)
        finally:
            if sketch is None and destination.isValid:
                destination.deleteMe()

    def _execute(self, args):
        try:
            self.close()
            self.transform.read_drag()
            sketch, plane = self._destination()
            _, target, _ = self._placements()
            result = self._result(target)
            if result.curve_count > _DENSE_CURVE_COUNT and (
                    self._dense_count != result.curve_count or not self.confirm.value):
                raise ValueError(f'Confirm insertion of all {result.curve_count:,} sketch curves.')
            if not result.rings:
                raise ValueError('The selected settings produced no contours.')
            destination = fusion_import.sketch_for_target(self.design, sketch, plane)
            try:
                if sketch is None:
                    destination.name = 'Smart Insert Trace Image'
                trace_render.insert_curves(destination, target, self.raster, result)
            except Exception:
                if sketch is None and destination.isValid:
                    destination.deleteMe()
                raise
        except Exception as exc:
            self.app.log(traceback.format_exc())
            args.executeFailed = True
            args.executeFailedMessage = f'Image insert failed. {exc}'

    def close(self):
        if self.preview_renderer is not None:
            self.preview_renderer.close()
            self.preview_renderer = None
