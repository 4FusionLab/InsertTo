"""Trace Image command and its session-scoped raster and geometry caches."""

from dataclasses import dataclass
import math
from pathlib import Path
import traceback

import adsk.core

from . import fusion_import, image_trace, svg_geometry, trace_render
from .dialog import _Dialog, _listen, _show


@dataclass(frozen=True)
class ImagePage:
    width_mm: float
    height_mm: float


_PREVIEW_MODES = ('source', 'overlay', 'filled')
_TRACE_MODES = ('Object in photo', 'Logo or drawing')
_DENSE_LINE_COUNT = 3000
_TRACE_INPUTS = {'imageWidth', 'traceMethod', 'traceDetail', 'traceCoverage', 'traceRegion',
                 'traceReverse', 'tracePreviewMode'}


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
        self.artwork_mode = 'dark'
        self.ink_threshold = 128
        self._focus_pick = False
        self._dense_count = 0
        self._analysis_key = self._result_key = None
        super().__init__(command)
        self.transform.group.isExpanded = False
        self.handlers.append(_listen(command.preSelect, adsk.core.SelectionEventHandler, self._preselect))

    def _source_options(self, inputs):
        real = adsk.core.ValueInput.createByReal
        self.method = _choices(inputs, 'traceMethod', 'Trace', _TRACE_MODES, 0)
        self.method.tooltip = 'Trace one object in a photo, or all the ink in a logo or drawing.'
        self.pick = inputs.addSelectionInput('traceSubject', 'Pick object', 'Click inside the object in the image.')
        self.pick.addSelectionFilter('CustomGraphics')
        self.pick.setSelectionLimits(0, 1)
        self.pick.isUseCurrentSelections = False
        self.pick.tooltip = 'Click inside a trunk, body or other solid part of the object.'
        self.reset = inputs.addBoolValueInput('traceAutoSubject', 'Object', False, '', False)
        self.reset.text = 'Use automatic outline'
        self.region = inputs.addIntegerSliderCommandInput('traceRegion', 'Object coverage', 0, 100)
        self.region.valueOne = 50
        self.region.setText('Less', 'More')
        self.region.tooltip = 'Move right to include more neighboring pixels similar to the one you picked.'
        self.detail = inputs.addIntegerSliderCommandInput('traceDetail', 'Outline detail', 0, 10)
        self.detail.valueOne = 5
        self.detail.setText('Simple', 'Detailed')
        self.detail.tooltip = 'Move right to follow smaller bends in the same silhouette.'
        self.coverage = inputs.addIntegerSliderCommandInput('traceCoverage', 'Ink coverage', 0, 100)
        self.coverage.valueOne = 50
        self.coverage.setText('Less ink', 'More ink')
        self.coverage.tooltip = 'Move right to include more shades or partially transparent pixels.'

        self.view = inputs.addGroupCommandInput('traceView', 'Size and preview')
        self.view.isExpanded = False
        self.reverse = self.view.children.addBoolValueInput('traceReverse', 'Switch light and dark', True, '', False)
        self.reverse.tooltip = 'Use this when the background is outlined instead of the ink.'
        self.width = self.view.children.addValueInput('imageWidth', 'Image width', 'mm', real(10))
        self.width.tooltip = 'Set the physical width of the image. Height follows its aspect ratio.'
        self.preview_mode = _choices(self.view.children, 'tracePreviewMode', 'Preview',
                                     ('Source image', 'Contours over source', 'Filled result'), 1)
        self.confirm = inputs.addBoolValueInput('traceConfirmDense', 'Insert all sketch lines', True, '', False)
        self.confirm.isVisible = False
        self._show_trace_controls()

    def _show_trace_controls(self):
        loaded = self.raster is not None
        photo = loaded and self.method.selectedItem.index == 0
        _show(self.method, loaded)
        source_visible = loaded and self.preview_mode.selectedItem.index != 2
        _show(self.pick, photo and source_visible)
        _show(self.reset, photo and self.seed is not None)
        _show(self.region, photo and self.seed is not None)
        _show(self.detail, photo and self.seed is None)
        _show(self.coverage, loaded and not photo)
        _show(self.reverse, loaded and not photo and self.artwork_mode != 'alpha')
        _show(self.view, loaded)

    def _is_source_entity(self, entity):
        if self.preview_renderer is None:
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
            self.command.doExecutePreview()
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
        self.close()
        self.document = self.raster = self.analysis = self.result = None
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
            defaults = image_trace.artwork_defaults(raster)
            self.artwork_mode = defaults.mode
            self.ink_threshold = defaults.threshold
            self.method.listItems.item(1 if defaults.is_artwork else 0).isSelected = True
            self.preview_mode.listItems.item(1).isSelected = True
            self.reverse.value = False
            self.region.valueOne = 50
            self._focus_pick = not defaults.is_artwork
            self.detail.valueOne = 5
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
            self.command.doExecutePreview()
            return
        if changed in _TRACE_INPUTS and self.raster is not None:
            if changed in ('traceMethod', 'tracePreviewMode'):
                self._show_trace_controls()
                self._focus_pick = self.pick.isVisible
            self.preview_error = ''
            self.command.doExecutePreview()
            return
        super()._changed(args)

    def _move_graphics(self):
        # Cached rings remain valid when the user only moves or rotates the triad.
        self.command.doExecutePreview()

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
        mode = self.method.selectedItem.index
        sx, sy = target.width_mm / self.raster.width, target.height_mm / self.raster.height
        if mode == 0:
            if self.seed is None:
                key = ('silhouette', 128, False, None)
                # Work in source pixels: changing the image size preserves its detail.
                tolerance = min(sx, sy) * 10 * 2 ** (-self.detail.valueOne / 2.5)
            else:
                key = ('silhouette', round(255 * self.region.valueOne / 100), False, self.seed)
                tolerance = min(sx, sy) * 2.5
        else:
            coverage = self.coverage.valueOne
            if self.artwork_mode == 'alpha':
                key = ('alpha', 255 - round(255 * coverage / 100), False)
            else:
                light = (self.artwork_mode == 'light') != self.reverse.value
                key = ('ink', image_trace.ink_cutoff(self.ink_threshold, coverage, light), light)
            tolerance = min(sx, sy) * .65
        if self._analysis_key != key:
            self.analysis = image_trace.analyze(self.raster, *key)
            self._analysis_key = key
            self._result_key = None
        result_key = (sx, sy, tolerance, 0.)
        if self._result_key != result_key:
            self.result = image_trace.trace(self.analysis, *result_key)
            self._result_key = result_key
        return self.result

    def _dimensions(self, target):
        result = self._result(target)
        count = result.curve_count
        dense_count = count if count > _DENSE_LINE_COUNT else 0
        if dense_count != self._dense_count:
            self._dense_count = dense_count
            self.confirm.value = False
            _show(self.confirm, bool(dense_count))
        if dense_count:
            if self.method.selectedItem.index == 0:
                action = 'Reduce Object coverage.' if self.seed else 'Pick one object or reduce Outline detail.'
            else:
                action = 'Reduce Ink coverage or pick one object in the photo.'
            self._status(f'{count:,} sketch lines may take time to insert.\n{action}')
            return
        if not result.rings:
            if self.method.selectedItem.index == 0:
                message = ('Click inside the object in the image to trace it.' if self.pick.isVisible else
                           'Choose Contours over source in Size and preview to pick an object.')
                self._status(message)
            else:
                self._status('No outlines found. Move Ink coverage right.')
            return
        size = f'{target.width_mm:.6g} × {target.height_mm:.6g} mm'
        contours = len(result.rings)
        contour_label = 'contour' if contours == 1 else 'contours'
        hint = ''
        if self.method.selectedItem.index == 1:
            if self.artwork_mode == 'alpha':
                hint = 'Tracing all visible shapes on the transparent background.'
            elif (self.artwork_mode == 'light') != self.reverse.value:
                hint = 'Tracing all light shapes.'
            else:
                hint = 'Tracing all dark shapes.'
        elif self.pick.isVisible:
            hint = 'Click inside an object to trace it.' if self.seed is None else 'Click another object to switch.'
        self._status(f'{size}  ·  {contours} {contour_label}  ·  {count} sketch lines' + (f'\n{hint}' if hint else ''))

    def _validate(self, args):
        super()._validate(args)
        if not args.areInputsValid:
            if self.preview_renderer is not None:
                self.preview_renderer.clear()
        elif self._dense_count and not self.confirm.value:
            args.areInputsValid = False
        elif self.result is not None and not self.result.rings:
            # Keep source/overlay visible so the user can adjust the threshold.
            args.areInputsValid = False

    def _preview_graphics(self, sketch, plane):
        baseline, target, _ = self._placements()
        result = self._result(target)
        destination = fusion_import.sketch_for_target(self.design, sketch, plane)
        try:
            self.transform.position(destination, baseline.pivot)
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
            if result.curve_count > _DENSE_LINE_COUNT and (
                    self._dense_count != result.curve_count or not self.confirm.value):
                raise ValueError(f'Confirm insertion of all {result.curve_count:,} sketch lines.')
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
