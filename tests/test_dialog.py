"""Offline checks for the command's decisions at Fusion event boundaries."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import InsertTo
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
        self.session.design = Mock(isValid=True)
        self.session.owner_document = self.session.app.activeDocument
        self.session.sketch = self.session.app.activeEditObject
        self.session.sketch.isValid = True
        self.session.document = SimpleNamespace(width_mm=20., height_mm=10.)
        self.session.browse = SimpleNamespace(text='previous.svg')
        self.session.file_error = self.session.preview_error = ''
        self.session.frame = Mock(selectionCount=1)
        self.session.frame_sketch = self.session.sketch
        self.session.plane = Mock(selectionCount=0)
        self.session.inset = Mock(isValidExpression=True, value=0.)
        self.session.link = Mock(value=False)
        self.session.artwork_bounds = None
        self.session.transform = Mock()
        self.session.transform.values.return_value = (0., 0., 0., 1.)
        self.session.status = SimpleNamespace(text='')
        self.session.bounds = None
        for name, index in [('scaling', 0), ('anchor', 4), ('fit_x', 1), ('fit_y', 1), ('extent', 0)]:
            control = SimpleNamespace(selectedItem=SimpleNamespace(index=index), isVisible=True)
            setattr(self.session, name, control)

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
            self.assertTrue(args.areInputsValid)  # Clearing the frame enables free placement.
            self.assertFalse(self.session.scaling.isVisible)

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


    def test_artwork_measurement_is_transactional_and_cached_across_transforms(self):
        session = self.session
        session.extent.selectedItem.index = 1
        session.frame.selectionCount = 0
        args = SimpleNamespace()
        with patch.object(fusion_import, 'measure_artwork', return_value=(2, 1, 12, 8)) as measure, \
                patch.object(fusion_import, 'import_svg') as insert:
            session._validate(args)
            self.assertTrue(args.areInputsValid)
            measure.assert_not_called()
            session._preview(args)
            self.assertTrue(args.isValidResult)
            self.assertEqual(insert.call_args.args[2].selected_box, (-5, -3.5, 5, 3.5))
            session.transform.values.return_value = (4, 6, 0, 2)
            session._preview(args)
            self.assertEqual(insert.call_args.args[2].selected_box, (-6, -1, 14, 13))
            measure.assert_called_once_with(session.sketch, session.document)
            self.assertEqual(session.transform.position.call_args.args[1], (0, 0))

    def test_fit_alignment_follows_available_space_and_inset(self):
        session = self.session
        session.bounds = fusion_import.Frame((0, 0, 30, 30))
        session.inset.value = 0.2  # 2 mm in internal cm.
        session.fit_y.selectedItem.index = 0
        _, target, _ = session._placements()
        self.assertTrue(session.fit_y.isVisible)
        self.assertFalse(session.fit_x.isVisible)
        self.assertEqual(target.selected_box, (2, 15, 28, 28))
        session.scaling.selectedItem.index = 1
        _, target, _ = session._placements()
        self.assertFalse(session.fit_y.isVisible)
        self.assertFalse(session.anchor.isVisible)
        self.assertEqual(target.selected_box, (2, 2, 28, 28))
        session.scaling.selectedItem.index = 2
        session.anchor.selectedItem.index = 8
        _, target, _ = session._placements()
        self.assertTrue(session.anchor.isVisible)
        self.assertEqual(target.selected_box, (8, 2, 28, 12))

    def test_empty_plane_preview_is_removed_after_import_failure(self):
        session = self.session
        session.sketch = None
        session.frame.selectionCount = 0
        session.plane.selectionCount = 1
        args = SimpleNamespace()
        with patch.object(fusion_import, 'validate_plane'), \
                patch.object(fusion_import, 'sketch_for_target') as create, \
                patch.object(fusion_import, 'import_svg', side_effect=ValueError('No curves.')):
            self.changed('targetPlane')
            self.assertFalse(session.frame.isVisible)
            session._validate(args)
            self.assertTrue(args.areInputsValid)
            create.assert_not_called()
            session._preview(args)
            create.return_value.deleteMe.assert_called_once()
            self.assertFalse(args.isValidResult)
            session.plane.selectionCount = 0
            self.changed('targetPlane')
            self.assertTrue(session.frame.isVisible)

    def test_linked_fit_persists_the_same_settings_used_for_the_preview(self):
        session = self.session
        session.bounds = fusion_import.Frame((0, 0, 30, 40))
        session.inset.value = 0.1
        session.fit_y.selectedItem.index = 2
        session.link.value = True
        session.transform.values.return_value = (2, 5, 0.3, 1.2)
        args = SimpleNamespace()
        with patch.object(InsertTo, 'frame_link', create=True) as link, \
                patch.object(fusion_import, 'import_svg') as plain:
            session._preview(args)
            self.assertTrue(args.isValidResult)
            plain.assert_not_called()
            sketch, doc, target, entities = link.insert.call_args.args
            settings = link.insert.call_args.kwargs
            self.assertEqual(settings, dict(mode='fit', anchor='bottom-center', bounds=None,
                                            inset_mm=1., x_mm=2, y_mm=5, rotation=0.3, scale=1.2))
            self.assertIs(sketch, session.sketch)
            self.assertEqual(entities, [session.frame.selection(0).entity])
            self.assertEqual(target, svg_geometry.placement(doc, session.bounds, **settings))

            session.scaling.selectedItem.index = 2
            session._preview(args)
            self.assertTrue(args.isValidResult)
            plain.assert_called_once()
            link.insert.assert_called_once()
