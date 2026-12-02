"""Offline checks for the command's decisions at Fusion event boundaries."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from InsertTo import drag_graphics, frame_link, fusion_import, preview_source, svg_geometry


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
        command = Mock()
        command.commandInputs.addSelectionInput.return_value.selectionCount = 0
        with patch.object(module, '_listen'), patch.object(module, 'SizeControls'):
            self.session = module._Dialog(command)
        self.session.sizes.update.return_value = (1, 1)
        self.session.sizes.handles.return_value = False
        self.capture = self.enterContext(patch.object(drag_graphics.DragGraphics, 'capture'))
        self.simple = self.enterContext(patch.object(preview_source, 'simple_curves', return_value=None))
        self.source = self.enterContext(patch.object(fusion_import, 'source_curves'))
        self.graphics = self.capture.return_value
        self.graphics.artwork_bounds.return_value = (0, 0, 20, 10)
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
        with patch.object(fusion_import, 'source_curves', side_effect=ValueError('No curves.')):
            self.session._preview(args)
        self.assertFalse(args.isValidResult)
        self.session.transform.hide.assert_called_once()
        self.session.transform.position.assert_not_called()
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
            self.assertFalse(args.isValidResult)
            self.assertEqual(self.graphics.show.call_args.args[0], svg_geometry.Placement(0, 0, 20, 10))

            self.session.frame.selectionCount = 0
            self.changed('frame')
            self.session._validate(args)
            self.assertTrue(args.areInputsValid)  # Clearing the frame enables free placement.
            self.assertFalse(self.session.scaling.isVisible)

            self.session.frame.selectionCount = 1
            self.session.frame.selection.return_value.entity = 'second profile'
            self.changed('frame')
            self.session._preview(args)
            self.assertFalse(args.isValidResult)
            preview = self.graphics.show.call_args.args[0]
            self.assertEqual(preview, svg_geometry.Placement(30, 40, 60, 30))
            self.capture.assert_called_once()
            self.graphics.clear.assert_not_called()
            self.session._execute(args)
            self.assertEqual(insert.call_args.args, (
                self.session.sketch, self.session.document, preview, second
            ))
            self.assertEqual([call.args[1] for call in bounds.call_args_list],
                             [['first profile'], ['second profile']])

    def test_selecting_a_frame_discards_the_free_placement_pose_before_preview(self):
        session = self.session
        session.frame.selectionCount = 0
        session.transform.values.return_value = (25., 0., 0., 1.)
        session.transform.start_at_anchor.side_effect = lambda: setattr(
            session.transform.values, 'return_value', (0., 0., 0., 1.)
        )
        args = SimpleNamespace()
        session._preview(args)
        self.assertEqual(self.graphics.show.call_args.args[0].pivot, (25, 0))

        with patch.object(fusion_import, 'frame_bounds', return_value=fusion_import.Frame((30, 40, 90, 70))):
            session.frame.selectionCount = 1
            session.frame.selection.return_value.entity = 'frame'
            session._preview(args)
            session.transform.start_at_anchor.assert_called_once_with()
            self.assertEqual(self.graphics.show.call_args.args[0].selected_box, (30, 40, 90, 70))
            self.changed('frame')
            session.transform.start_at_anchor.assert_called_once_with()


    def test_artwork_measurement_is_transactional_and_cached_across_transforms(self):
        session = self.session
        session.extent.selectedItem.index = 1
        session.frame.selectionCount = 0
        args = SimpleNamespace()
        with patch.object(self.graphics, 'artwork_bounds', return_value=(2, 1, 12, 8)) as measure, \
                patch.object(fusion_import, 'import_svg') as insert:
            session._validate(args)
            self.assertTrue(args.areInputsValid)
            measure.assert_not_called()
            session._preview(args)
            self.assertFalse(args.isValidResult)
            self.assertEqual(self.graphics.show.call_args.args[0].selected_box, (-5, -3.5, 5, 3.5))
            insert.assert_not_called()
            session.transform.values.return_value = (4, 6, 0, 2)
            session._preview(args)
            self.assertEqual(self.graphics.show.call_args.args[0].selected_box, (-6, -1, 14, 13))
            self.capture.assert_called_once()
            insert.assert_not_called()
            measure.assert_called_once_with()
            self.graphics.set_outline.assert_called_with((2, 1, 12, 8))
            self.assertEqual(session.transform.position.call_args.args[1], (0, 0))

    def test_mouse_drag_updates_cached_graphics_without_another_command_preview(self):
        session = self.session
        session.frame.selectionCount = 0
        args = SimpleNamespace()
        with patch.object(fusion_import, 'import_svg') as insert:
            session._preview(args)
            self.source.assert_called_once_with(session.sketch, session.document)
            session.transform.read_drag.return_value = True
            for x in range(1, 21):
                session.transform.values.return_value = (x, -2, 0, 1)
                session._dragged(args)
            insert.assert_not_called()
            self.capture.assert_called_once()
            session.command.doExecutePreview.assert_not_called()
            self.assertEqual(self.graphics.show.call_args.args[0].selected_box, (10, -7, 30, 3))
            self.graphics.clear.assert_not_called()
            session.close()
            self.graphics.clear.assert_called_once()

    def test_free_page_preview_keeps_the_page_placement_and_rotates_about_the_artwork_center(self):
        session = self.session
        session.frame.selectionCount = 0
        self.graphics.artwork_bounds.return_value = (12, 4, 18, 8)
        args = SimpleNamespace()
        with patch.object(fusion_import, 'import_svg') as insert:
            session._preview(args)
            initial = self.graphics.show.call_args.args[0]
            self.assertEqual(initial.selected_box, (-10, -5, 10, 5))
            self.assertEqual(initial.pivot, (5, 1))
            session.transform.values.return_value = (4, 3, 0.6, 2)
            session.transform.changed.return_value = True
            self.changed('placementTransform')
            preview = self.graphics.show.call_args.args[0]
            self.assertEqual(preview.pivot, (9, 4))
            self.assertEqual(preview.rotation, 0.6)
            self.assertEqual(preview.width_mm, 40)
            self.assertEqual(session.app.activeViewport.refresh.call_count, 2)
            session._execute(args)
            self.assertEqual(insert.call_args.args[2], preview)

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
                patch.object(fusion_import, 'source_curves', side_effect=ValueError('No curves.')):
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
        with patch.object(preview_source, 'simple_curves', return_value=[Mock()]) as source, \
                patch.object(frame_link, 'insert') as link, \
                patch.object(fusion_import, 'import_svg') as plain:
            session._preview(args)
            self.assertFalse(args.isValidResult)
            plain.assert_not_called()
            link.assert_not_called()
            session.transform.values.return_value = (4, 5, 0.3, 1.2)
            session._preview(args)
            source.assert_called_once()
            self.capture.assert_called_once()
            session._execute(args)
            sketch, doc, target, entities = link.call_args.args
            self.assertEqual(target, self.graphics.show.call_args.args[0])
            settings = link.call_args.kwargs.copy()
            self.assertIs(settings.pop('source_curves'), source.return_value)
            self.assertEqual(settings, dict(mode='fit', anchor='bottom-center', bounds=None,
                                            inset_mm=1., x_mm=4, y_mm=5, rotation=0.3, scale=1.))
            self.assertIs(sketch, session.sketch)
            self.assertEqual(entities, [session.frame.selection(0).entity])
            self.assertEqual(target, svg_geometry.placement(doc, session.bounds, **settings))

    def test_scaling_alignment_and_inset_reuse_page_geometry(self):
        session = self.session
        session.bounds = fusion_import.Frame((0, 0, 30, 40))
        args = SimpleNamespace()
        session._preview(args)
        for mode, inset in ((1, 0), (0, 0.1), (2, 0.1)):
            session.scaling.selectedItem.index = mode
            session.inset.value = inset
            self.changed('scale')
            session._preview(args)
        self.source.assert_called_once()
        self.capture.assert_called_once()
        self.assertEqual(self.graphics.show.call_count, 4)

    def test_numeric_size_uses_unrotated_artwork_dimensions_before_final_scale(self):
        session = self.session
        session.frame.selectionCount = 0
        session.extent.selectedItem.index = 1
        session.artwork_bounds = (2, 1, 12, 6)
        session.sizes.update.return_value = (3, 4)
        session.transform.values.return_value = (15, -4, 0.6, 2)
        _, target, settings = session._placements()
        session.sizes.update.assert_called_once_with(10, 5, 2)
        self.assertEqual(target.pivot, (15, -4))
        left, bottom, right, top = target.selected_box
        self.assertAlmostEqual(right - left, 60)
        self.assertAlmostEqual(top - bottom, 40)
        self.assertEqual(settings['scale'], 2)

    def test_only_original_size_uses_manual_dimensions_and_scale(self):
        session = self.session
        session.bounds = fusion_import.Frame((0, 0, 80, 60))
        session.sizes.update.return_value = (2, 3)
        session.transform.values.return_value = (4, 5, 0.3, 1.5)
        for index, expected in ((0, (80, 40)), (1, (80, 60))):
            session.scaling.selectedItem.index = index
            self.changed('scale')
            _, target, settings = session._placements()
            self.assertEqual((target.width_mm, target.height_mm), expected)
            self.assertEqual(target.rotation, 0.3)
            self.assertEqual(target.pivot, (44, 35))
            self.assertEqual(settings['scale'], 1)
            session.sizes.set_visible.assert_called_with(False)
            session.transform.show_scale.assert_called_with(False)
        session.sizes.update.assert_not_called()
        session.scaling.selectedItem.index = 2
        self.changed('scale')
        _, target, _ = session._placements()
        self.assertEqual((target.width_mm, target.height_mm), (60, 45))
        session.sizes.set_visible.assert_called_with(True)
        session.transform.show_scale.assert_called_with(True)
