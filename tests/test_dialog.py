"""Offline checks for the command's decisions at Fusion event boundaries."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from InsertTo import fusion_import, svg_geometry


def load_dialog():
    # Use a private module instance so the SDK stand-in cannot leak into other tests.
    spec = importlib.util.spec_from_file_location(
        'InsertTo._dialog_under_test', Path(svg_geometry.__file__).with_name('dialog.py')
    )
    module = importlib.util.module_from_spec(spec)
    sdk = Mock()
    modules = {'adsk': sdk, 'adsk.core': sdk.core, 'adsk.fusion': sdk.fusion}
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


class DialogEventsTests(unittest.TestCase):
    def setUp(self):
        module = load_dialog()
        self.session = module._Dialog.__new__(module._Dialog)
        self.session.app = Mock()
        self.session.sketch = self.session.app.activeEditObject
        self.session.sketch.isValid = True
        self.session.document = SimpleNamespace(width_mm=20., height_mm=10.)
        self.session.browse = SimpleNamespace(text='previous.svg')
        self.session.file_error = self.session.preview_error = ''
        self.session.frame = Mock(selectionCount=1)
        self.session.status = SimpleNamespace(text='')
        self.session.bounds = None
        self.session.scaling = self.session.anchor = SimpleNamespace(
            selectedItem=SimpleNamespace(index=0)
        )

    def changed(self, input_id):
        self.session._changed(SimpleNamespace(input=SimpleNamespace(id=input_id)))

    def test_cancel_file_picker_preserves_failed_preview_and_chosen_file(self):
        self.session.bounds = fusion_import.Frame((0, 0, 20, 10), 0)
        args = SimpleNamespace()
        with patch.object(fusion_import, 'import_svg', side_effect=ValueError('No curves.')):
            self.session._preview(args)
        self.assertFalse(args.isValidResult)
        previous = self.session.document
        self.changed('svgFile')  # The picker did not return DialogOK.
        self.assertIs(self.session.document, previous)
        self.assertEqual(self.session.browse.text, 'previous.svg')
        self.session._validate(args)
        self.assertFalse(args.areInputsValid)
        self.assertEqual(self.session.status.text, 'Preview failed. No curves.')

    def test_profile_replacement_after_preview_uses_new_frame_for_execute(self):
        first = fusion_import.Frame((0, 0, 20, 10), 0)
        second = fusion_import.Frame((30, 40, 90, 70), 0)
        with patch.object(fusion_import, 'frame_bounds', side_effect=[first, second]) as bounds, \
                patch.object(fusion_import, 'import_svg') as insert:
            args = SimpleNamespace()
            self.session.frame.selection.return_value.entity = 'first profile'
            self.session._preview(args)
            self.assertTrue(args.isValidResult)
            self.assertIs(insert.call_args.args[-1], first)

            self.session.frame.selectionCount = 0
            self.changed('frame')
            self.session._validate(args)
            self.assertFalse(args.areInputsValid)

            self.session.frame.selectionCount = 1
            self.session.frame.selection.return_value.entity = 'second profile'
            self.changed('frame')
            self.session._preview(args)
            preview = insert.call_args
            self.assertTrue(args.isValidResult)
            self.assertIs(preview.args[-1], second)
            self.assertEqual(preview.args[-2], svg_geometry.Placement(30, 40, 60, 30))
            self.session._execute(args)  # Fallback if Fusion requests explicit execution.
            self.assertEqual(insert.call_args, preview)
            self.assertEqual([call.args[1] for call in bounds.call_args_list],
                             [['first profile'], ['second profile']])
