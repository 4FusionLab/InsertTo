"""Native Smart Insert command inputs and transactional sketch preview."""

from pathlib import Path
import traceback

import adsk.core
import adsk.fusion

from . import fusion_import, svg_geometry


_RESOURCES = Path(__file__).with_name('resources')
_MODES = (('Fit', 'fit'), ('Stretch', 'stretch'), ('Original size', 'original'))
_ANCHORS = (
    ('Top left', 'top-left'), ('Top center', 'top-center'), ('Top right', 'top-right'),
    ('Center left', 'center-left'), ('Center', 'center'), ('Center right', 'center-right'),
    ('Bottom left', 'bottom-left'), ('Bottom center', 'bottom-center'), ('Bottom right', 'bottom-right'),
)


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
        self.sketch = adsk.fusion.Sketch.cast(self.app.activeEditObject)
        self.document = None
        self.bounds = None
        self.file_error = ''
        self.preview_error = ''

        command.isExecutedWhenPreEmpted = False
        command.okButtonText = 'Insert'
        inputs = command.commandInputs
        self.browse = inputs.addBoolValueInput('svgFile', 'SVG file', False, '', False)
        self.browse.text = 'Choose file…'
        self.frame = inputs.addSelectionInput(
            'frame', 'Frame', 'Select a sketch profile or a closed contour'
        )
        self.frame.addSelectionFilter('Profiles')
        self.frame.addSelectionFilter('SketchCurves')
        self.frame.setSelectionLimits(1, 0)
        self.frame.tooltip = 'Select a profile, a closed curve, or curves forming one closed contour.'
        self.scaling = _icon_list(inputs, 'scale', 'Scale', _MODES, 'fit')
        self.anchor = _icon_list(inputs, 'anchor', 'Anchor', _ANCHORS, 'center')
        self.anchor.tooltip = 'Align this point on the SVG page with the same point on the frame.'
        self.anchor.isVisible = False
        self.status = inputs.addTextBoxCommandInput('importStatus', '', '', 2, True)
        self.status.isFullWidth = True
        self._status('Choose an SVG file.' if self.sketch else 'Edit a sketch to import an SVG.')
        self.handlers = [
            _listen(command.inputChanged, adsk.core.InputChangedEventHandler, self._changed),
            _listen(command.validateInputs, adsk.core.ValidateInputsEventHandler, self._validate),
            _listen(command.executePreview, adsk.core.CommandEventHandler, self._preview),
            _listen(command.execute, adsk.core.CommandEventHandler, self._execute),
        ]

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
        self.file_error = ''
        try:
            self.document = svg_geometry.read_svg(filename)
        except (ValueError, OSError) as exc:
            self.file_error = str(exc)
        return True

    def _changed(self, args):
        changed = args.input.id
        if changed not in ('svgFile', 'frame', 'scale', 'anchor'):
            return
        try:
            if changed == 'svgFile':
                if not self._choose_file():
                    return
            elif changed == 'frame':
                self.bounds = None
            elif changed == 'scale':
                self.anchor.isVisible = self._mode() == 'original'
            self.preview_error = ''
        except Exception as exc:
            self.app.log(traceback.format_exc())
            self.preview_error = str(exc)

    def _mode(self):
        return _MODES[self.scaling.selectedItem.index][1]

    def _placement(self):
        if not self.sketch or not self.sketch.isValid or self.app.activeEditObject != self.sketch:
            raise ValueError('Edit a sketch to import an SVG.')
        if self.document is None:
            raise ValueError(self.file_error or 'Choose an SVG file.')
        if self.frame.selectionCount == 0:
            raise ValueError('Select a sketch profile or a closed contour for the frame.')
        if self.bounds is None:
            entities = [self.frame.selection(i).entity for i in range(self.frame.selectionCount)]
            self.bounds = fusion_import.frame_bounds(self.sketch, entities)
        anchor = _ANCHORS[self.anchor.selectedItem.index][1]
        return svg_geometry.placement(self.document, self.bounds, self._mode(), anchor)

    def _validate(self, args):
        try:
            target = self._placement()
            if self.preview_error:
                raise ValueError(self.preview_error)
        except Exception as exc:
            args.areInputsValid = False
            self._status(str(exc))
            return
        args.areInputsValid = True
        self._status(f'SVG   {self.document.width_mm:.6g} × {self.document.height_mm:.6g} mm\n'
                     f'Insert   {target.width_mm:.6g} × {target.height_mm:.6g} mm')

    def _preview(self, args):
        args.isValidResult = False
        try:
            target = self._placement()
        except (ValueError, RuntimeError) as exc:
            self._status(str(exc))
            return
        try:
            fusion_import.import_svg(self.sketch, self.document, target, self.bounds)
            self.preview_error = ''
            # Fusion owns the preview transaction and rolls it back on change or Cancel.
            args.isValidResult = True
        except Exception as exc:
            self.app.log(traceback.format_exc())
            self.preview_error = f'Preview failed. {exc}'
            self._status(self.preview_error)

    def _execute(self, args):
        try:
            target = self._placement()
            fusion_import.import_svg(self.sketch, self.document, target, self.bounds)
        except Exception as exc:
            self.app.log(traceback.format_exc())
            args.executeFailed = True
            args.executeFailedMessage = f'SVG import failed. {exc}'


def attach(command):
    """Return the command session. Its owner retains it until command.destroy."""
    return _Dialog(command)
