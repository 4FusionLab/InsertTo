"""Verify what Fusion's Preview, Execute and Destroy events do to a trace."""

import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from InsertTo import image_trace, svg_geometry


class TraceDialogTests(unittest.TestCase):
    def setUp(self):
        sdk = Mock()
        sdk_modules = {'adsk': sdk, 'adsk.core': sdk.core, 'adsk.fusion': sdk.fusion}
        with patch.dict(sys.modules, sdk_modules):
            self.module = importlib.import_module('InsertTo.trace_dialog')

        self.session = self.module.TraceDialog.__new__(self.module.TraceDialog)
        session = self.session
        session.raster = image_trace.load_image(str(Path(__file__).with_name('fixtures') /
                                                   'transparent-logo.png'))
        session.seed = None
        session.preview_error = ''
        session._focus_pick = False
        session._dense_count = 0
        session.defaults = image_trace.artwork_defaults(session.raster)
        session.pick = Mock(id='traceSubject', isVisible=False)
        session.reset = SimpleNamespace(isVisible=False)
        session.confirm = SimpleNamespace(value=False, isVisible=False)
        session.preview_mode = Mock(selectedItem=SimpleNamespace(index=1))
        session.detail = SimpleNamespace(valueOne=5, isVisible=False)
        session.small_shapes = SimpleNamespace(valueOne=0, isVisible=True)
        session.coverage = SimpleNamespace(valueOne=50, isVisible=True)
        session.view = SimpleNamespace(isVisible=True)
        session._analysis_key = session._result_key = session.analysis = session.result = None
        self.original = svg_geometry.Placement(0, 0, 20, 18)
        self.moved = svg_geometry.Placement(11, -9, 20, 18, rotation=.3)

    def test_move_rotation_and_refit_reuse_pixel_analysis(self):
        session = self.session
        with patch.object(image_trace, 'analyze', wraps=image_trace.analyze) as analyze, \
                patch.object(image_trace, 'trace', wraps=image_trace.trace) as trace:
            first = session._result(self.original)
            self.assertIs(session._result(self.moved), first)
            self.assertEqual(trace.call_count, 1)
            session.detail.valueOne = 7
            session._result(self.moved)
            scaled = svg_geometry.Placement(11, -9, 40, 18, rotation=.3)
            session._result(scaled)
            self.assertEqual(trace.call_count, 3)
            self.assertEqual(analyze.call_count, 1)
            session.coverage.valueOne = 38
            session._result(scaled)
            self.assertEqual(analyze.call_count, 2)

    def test_new_file_starts_automatic_and_resets_the_controls(self):
        session = self.session
        session.preview_renderer = None
        session.browse = Mock()
        session.width = Mock()
        fixtures = Path(__file__).with_name('fixtures')
        for filename in ('transparent-logo.png', 'noisy-print.jpg'):
            session.seed = (1, 1)
            session.detail.valueOne = 0
            session.coverage.valueOne = 100
            session.small_shapes.valueOne = 32
            session._load_file(str(fixtures / filename))
            self.assertEqual(session.defaults, image_trace.artwork_defaults(session.raster))
            self.assertTrue(session.detail.isVisible)
            self.assertTrue(session.pick.isVisible)
            self.assertFalse(session.reset.isVisible)
            self.assertIsNone(session.seed)
            self.assertEqual((session.detail.valueOne, session.small_shapes.valueOne, session.coverage.valueOne),
                             (5, 0, 50))

    def test_edge_coverage_grows_the_mask_for_opaque_and_transparent_artwork(self):
        session = self.session
        colors = ((0, 0, 0, 255), (100, 100, 100, 180), (160, 160, 160, 100), (255, 255, 255, 255))
        for mode in ('dark', 'light', 'alpha'):
            has_alpha = mode == 'alpha'
            pixels = bytes(v for r, g, b, a in colors for v in (r, g, b, a if has_alpha else 255))
            session.raster = image_trace.Raster(4, 1, pixels, has_alpha)
            session.defaults = image_trace.ArtworkDefaults(True, mode, 128)
            areas = []
            for coverage in (20, 50, 80):
                session.coverage.valueOne = coverage
                rings = session._result(self.original).rings
                areas.append(sum(image_trace._area(ring) for ring in rings))
            self.assertEqual(areas, sorted(areas))
            self.assertGreater(areas[-1], areas[0])

    def test_filter_uses_source_pixel_area_and_keeps_holes_when_the_image_is_resized(self):
        session = self.session
        rows = ('.......', '.###...', '.#.#.#.', '.###...', '.......')
        pixels = bytes(v for row in rows for c in row for v in (0, 0, 0, 255 if c == '#' else 0))
        session.raster = image_trace.Raster(7, 5, pixels, True)
        with patch.object(image_trace, 'analyze', wraps=image_trace.analyze) as analyze:
            self.assertEqual(len(session._result(self.original).rings), 3)
            session.small_shapes.valueOne = 2
            cleaned = session._result(self.original)
            self.assertEqual(len(cleaned.rings), 2)
            self.assertEqual(sum(image_trace._area(r) for r in cleaned.rings), 8)
            scaled = svg_geometry.Placement(0, 0, 70, 5)
            self.assertEqual(cleaned.rings, session._result(scaled).rings)
            self.assertEqual(analyze.call_count, 1)

    def test_default_artwork_keeps_a_one_pixel_slot_open_in_transparent_png(self):
        session = self.session
        rows = ('##.##',) * 4 + ('#####',) * 2
        pixels = bytes(v for row in rows for c in row for v in (0, 0, 0, 255 if c == '#' else 0))
        session.raster = image_trace.Raster(5, 6, pixels, True)
        target = svg_geometry.Placement(0, 0, 5, 6)
        result = session._result(target)
        self.assertEqual(len(result.rings), 1)
        self.assertIn((2, 4), result.rings[0])
        self.assertIn((3, 4), result.rings[0])

    def test_same_controls_for_any_image_and_no_edge_growth_until_photo_object_is_picked(self):
        session = self.session
        for artwork in (False, True):
            for seed in (None, (1, 2)):
                session.defaults = image_trace.ArtworkDefaults(artwork, 'dark', 128)
                session.seed = seed
                session._show_trace_controls()
                self.assertTrue(all(c.isVisible for c in (session.detail, session.small_shapes, session.pick)))
                self.assertEqual(session.reset.isVisible, seed is not None)
                self.assertEqual(session.coverage.isVisible, artwork or seed is not None)
        session.raster = None
        session._show_trace_controls()
        self.assertFalse(any(c.isVisible for c in (session.small_shapes, session.coverage, session.detail,
                                                   session.reset, session.pick, session.view)))

    def test_unified_dialog_builds_two_main_sliders_and_no_trace_type_picker(self):
        inputs = Mock()
        self.session._source_options(inputs)
        ids = [call.args[0] for call in inputs.addIntegerSliderCommandInput.call_args_list]
        self.assertEqual(ids, ['traceDetail', 'traceSmallShapes'])
        inputs.addDropDownCommandInput.assert_not_called()
        children = inputs.addGroupCommandInput.return_value.children
        self.assertEqual(children.addIntegerSliderCommandInput.call_args.args[0], 'traceEdgeCoverage')
        self.assertEqual(children.addDropDownCommandInput.call_args.args[0], 'tracePreviewMode')

    def test_pick_inside_artwork_keeps_only_the_selected_shape_and_its_hole(self):
        session = self.session
        rows = ('.........', '.###..##.', '.#.#..##.', '.###.....', '.........')
        for mode in ('alpha', 'light', 'dark'):
            pixels = bytearray()
            for row in rows:
                for c in row:
                    ink = c == '#'
                    value = 255 if ink == (mode == 'light') else 0
                    alpha = 0 if mode == 'alpha' and not ink else 255
                    pixels.extend((value, value, value, alpha))
            session.raster = image_trace.Raster(9, 5, bytes(pixels), mode == 'alpha')
            session.defaults = image_trace.artwork_defaults(session.raster)
            self.assertTrue(session.defaults.is_artwork)
            session._analysis_key = None
            session.seed = None
            self.assertEqual(len(session._result(self.original).rings), 3)
            session.seed = (1, 1)
            selected = session._result(self.original)
            self.assertEqual(len(selected.rings), 2)
            self.assertLess(max(x for ring in selected.rings for x, _ in ring), 6)
            session.seed = (2, 2)
            self.assertFalse(session._result(self.original).rings)

    def test_select_photo_pixel_reuses_the_rendered_placement_and_excludes_other_graphics(self):
        session = self.session
        source = object()
        tile = SimpleNamespace(parent=source)
        transform = Mock()
        session.preview_renderer = SimpleNamespace(_source_entity=source, _group=SimpleNamespace(transform=transform))
        picked_point = Mock()
        picked_point.copy.return_value = SimpleNamespace(x=8.75, y=-13.5, transformBy=Mock(return_value=True))
        session.pick.selection.return_value = SimpleNamespace(point=picked_point, entity=tile)
        session.pick.selectionCount = 1
        session.command = Mock()
        session.defaults = image_trace.ArtworkDefaults(False, 'dark', 128)
        args = SimpleNamespace(activeInput=session.pick, selection=SimpleNamespace(entity=object()))
        session._preselect(args)
        self.assertFalse(args.isSelectable)
        args.selection.entity = tile
        session._preselect(args)
        self.assertTrue(args.isSelectable)
        session._changed(SimpleNamespace(input=session.pick))
        self.assertEqual(session.seed, (8, 13))
        transform.copy.return_value.invert.assert_called_once()
        picked_point.copy.return_value.transformBy.assert_called_once_with(transform.copy.return_value)
        self.assertTrue(session.coverage.isVisible)
        self.assertTrue(session.detail.isVisible)
        session.pick.clearSelection.assert_called_once()
        session.command.doExecutePreview.assert_called_once()
        with patch.object(image_trace, 'analyze', wraps=image_trace.analyze) as analyze:
            session._result(self.original)
            analyze.assert_called_with(session.raster, 'silhouette', 128, False, (8, 13))
        session._changed(SimpleNamespace(input=SimpleNamespace(id='traceAutoSubject')))
        self.assertIsNone(session.seed)
        self.assertTrue(session.detail.isVisible)

    def test_dense_trace_confirms_current_line_count_and_keeps_preview_available(self):
        session = self.session
        self.prepare_preview()
        session._show_target_controls = Mock()
        result = SimpleNamespace(curve_count=3456, rings=[()])
        session._result = Mock(return_value=result)
        args = SimpleNamespace()
        session._validate(args)
        self.assertFalse(args.areInputsValid)
        self.assertTrue(session.confirm.isVisible)
        self.assertIn('3,456', session.status.text)
        session.confirm.value = True
        session._validate(args)
        self.assertTrue(args.areInputsValid)
        result.curve_count = 4000
        session._validate(args)
        self.assertFalse(args.areInputsValid)
        self.assertFalse(session.confirm.value)
        result.curve_count = 60
        session._validate(args)
        self.assertTrue(args.areInputsValid)
        self.assertFalse(session.confirm.isVisible)

    def prepare_preview(self, plane=None):
        session = self.session
        session.preview_renderer = None
        session.transform = Mock()
        session.app = Mock()
        session.design = Mock()
        session.status = SimpleNamespace(text='')
        session.preview_mode = SimpleNamespace(selectedItem=SimpleNamespace(index=0))
        destination = Mock(isValid=True)
        session._destination = Mock(return_value=(None, plane) if plane else (destination, None))
        session._placements = Mock(return_value=(self.original, self.moved, {}))
        self.enterContext(patch.object(self.module.fusion_import, 'sketch_for_target',
                                       return_value=destination))
        make_renderer = self.enterContext(patch.object(self.module.trace_render, 'Preview'))
        insert = self.enterContext(patch.object(self.module.trace_render, 'insert_curves'))
        return destination, make_renderer.return_value, insert

    def test_preview_modes_update_without_inserting_and_cancel_releases_renderer(self):
        session = self.session
        scratch, renderer, insert = self.prepare_preview(plane=object())
        args = SimpleNamespace()
        with patch.object(image_trace, 'analyze', wraps=image_trace.analyze) as analyze:
            for index, mode in enumerate(('source', 'overlay', 'filled')):
                session.preview_mode.selectedItem.index = index
                session._preview(args)
                self.assertFalse(args.isValidResult)
                self.assertEqual(session.preview_error, '')
                renderer.draw.assert_called_with(scratch, self.moved, session.result, mode)
            self.assertEqual(analyze.call_count, 1)
        self.assertIn('20 × 18 mm', session.status.text)
        self.assertIn('2 contours', session.status.text)
        self.assertIn('8 sketch lines', session.status.text)
        self.assertEqual(scratch.deleteMe.call_count, 3)
        session.close()  # Destroy/Cancel from Fusion.
        session.close()
        renderer.close.assert_called_once()
        insert.assert_not_called()

    def test_insert_commits_displayed_contours_at_displayed_placement(self):
        session = self.session
        sketch, renderer, insert = self.prepare_preview()
        session.preview_mode.selectedItem.index = 2
        args = SimpleNamespace()
        session._preview(args)
        shown_sketch, shown_target, shown_result, _ = renderer.draw.call_args.args
        with patch.object(image_trace, 'analyze') as analyze:
            session._execute(args)
            analyze.assert_not_called()
        insert.assert_called_once_with(shown_sketch, shown_target, session.raster, shown_result)
        renderer.close.assert_called_once()
        sketch.deleteMe.assert_not_called()

    def test_empty_mask_disables_insert_keeps_source_available(self):
        session = self.session
        sketch, renderer, insert = self.prepare_preview()
        session._show_target_controls = Mock()
        session.raster = image_trace.Raster(4, 4, bytes((255, 255, 255, 255)) * 16, False)
        session.defaults = image_trace.ArtworkDefaults(True, 'light', 255)
        args = SimpleNamespace()
        session._preview(args)
        session._validate(args)
        self.assertFalse(args.areInputsValid)
        self.assertFalse(session.result.rings)
        renderer.draw.assert_called_with(sketch, self.moved, session.result, 'source')
        renderer.clear.assert_not_called()
        insert.assert_not_called()
