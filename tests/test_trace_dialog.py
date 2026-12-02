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
        session.method = SimpleNamespace(selectedItem=SimpleNamespace(index=1), isVisible=True)
        session.seed = None
        session.preview_error = ''
        session._focus_pick = False
        session._dense_count = 0
        session.ink_threshold = 128
        session.artwork_mode = 'alpha'
        session.reverse = SimpleNamespace(value=False, isVisible=False)
        session.pick = Mock(id='traceSubject', isVisible=False)
        session.reset = SimpleNamespace(isVisible=False)
        session.region = SimpleNamespace(valueOne=50, isVisible=False)
        session.confirm = SimpleNamespace(value=False, isVisible=False)
        session.preview_mode = Mock(selectedItem=SimpleNamespace(index=1))
        session.detail = SimpleNamespace(valueOne=5, isVisible=False)
        session.coverage = SimpleNamespace(valueOne=50, isVisible=True)
        session.view = SimpleNamespace(isVisible=True)
        session._analysis_key = session._result_key = session.analysis = session.result = None
        self.original = svg_geometry.Placement(0, 0, 20, 18)
        self.moved = svg_geometry.Placement(11, -9, 20, 18, rotation=.3)

    def test_move_rotation_and_refit_reuse_pixel_analysis(self):
        session = self.session
        with patch.object(image_trace, 'analyze', wraps=image_trace.analyze) as analyze, \
                patch.object(image_trace, 'trace', wraps=image_trace.trace) as trace:
            session.method.selectedItem.index = 0
            first = session._result(self.original)
            self.assertIs(session._result(self.moved), first)
            self.assertEqual(trace.call_count, 1)
            session.detail.valueOne = 7
            session._result(self.moved)
            scaled = svg_geometry.Placement(11, -9, 40, 18, rotation=.3)
            session._result(scaled)
            self.assertEqual(trace.call_count, 3)
            self.assertEqual(analyze.call_count, 1)
            session.method.selectedItem.index = 1
            session._result(scaled)
            self.assertEqual(analyze.call_count, 2)

    def test_replacing_file_selects_a_suitable_mode_and_resets_sliders(self):
        session = self.session
        session.preview_renderer = None
        session.browse = Mock()
        session.width = Mock()
        items = session.method.listItems = Mock()

        def item(index):
            session.method.selectedItem.index = index
            return Mock()

        items.item.side_effect = item
        fixtures = Path(__file__).with_name('fixtures')
        for filename, artwork in (('transparent-logo.png', True), ('noisy-print.jpg', False)):
            session.seed = (1, 1)
            session.detail.valueOne = 0
            session.coverage.valueOne = 100
            session.region.valueOne = 2
            defaults = SimpleNamespace(is_artwork=artwork, mode='alpha' if artwork else 'dark', threshold=128)
            with patch.object(image_trace, 'artwork_defaults', return_value=defaults):
                session._load_file(str(fixtures / filename))
            self.assertEqual(session.method.selectedItem.index, int(artwork))
            self.assertEqual(session.coverage.isVisible, artwork)
            self.assertEqual(session.detail.isVisible, not artwork)
            self.assertIsNone(session.seed)
            self.assertEqual(session.detail.valueOne, 5)
            self.assertEqual(session.coverage.valueOne, 50)
            self.assertEqual(session.region.valueOne, 50)

    def test_artwork_coverage_adds_pixels_in_every_artwork_mode(self):
        session = self.session
        colors = ((0, 0, 0, 255), (100, 100, 100, 180), (160, 160, 160, 100), (255, 255, 255, 255))
        for mode in ('dark', 'light', 'alpha'):
            has_alpha = mode == 'alpha'
            pixels = bytes(v for r, g, b, a in colors for v in (r, g, b, a if has_alpha else 255))
            session.raster = image_trace.Raster(4, 1, pixels, has_alpha)
            session.artwork_mode = mode
            areas = []
            for coverage in (20, 50, 80):
                session.coverage.valueOne = coverage
                rings = session._result(self.original).rings
                areas.append(sum(image_trace._area(ring) for ring in rings))
            self.assertEqual(areas, sorted(areas))
            self.assertGreater(areas[-1], areas[0])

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

    def test_only_the_active_mode_slider_is_visible(self):
        session = self.session
        for mode, seed, slider in ((0, None, session.detail), (0, (1, 2), session.region),
                                   (1, None, session.coverage)):
            session.method.selectedItem.index = mode
            session.seed = seed
            session._show_trace_controls()
            self.assertEqual([s for s in (session.detail, session.region, session.coverage) if s.isVisible],
                             [slider])
        session.raster = None
        session._show_trace_controls()
        self.assertFalse(any(c.isVisible for c in (session.method, session.coverage, session.detail,
                                                   session.region, session.pick, session.view)))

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
        session.method.selectedItem.index = 0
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
        self.assertTrue(session.region.isVisible)
        self.assertFalse(session.detail.isVisible)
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
        session.artwork_mode = 'light'
        session.coverage.valueOne = 0
        args = SimpleNamespace()
        session._preview(args)
        session._validate(args)
        self.assertFalse(args.areInputsValid)
        self.assertFalse(session.result.rings)
        renderer.draw.assert_called_with(sketch, self.moved, session.result, 'source')
        renderer.clear.assert_not_called()
        insert.assert_not_called()
