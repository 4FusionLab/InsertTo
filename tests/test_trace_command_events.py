"""Trace dialog input and validation callbacks must leave Fusion's transaction alone."""

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from InsertTo.image_trace import Raster


class TraceCommandEventsTests(unittest.TestCase):
    def setUp(self):
        sdk = Mock()
        with patch.dict(sys.modules, {'adsk': sdk, 'adsk.core': sdk.core, 'adsk.fusion': sdk.fusion}):
            self.module = importlib.import_module('InsertTo.trace_dialog')
        self.dialog = self.module.TraceDialog.__new__(self.module.TraceDialog)
        self.dialog.command = Mock()
        self.dialog.graphics = None
        self.dialog.transform = Mock()
        self.dialog.preview_renderer = Mock()
        self.dialog.raster = self.dialog.preview_renderer.raster
        self.dialog.pick = Mock()
        self.dialog.preview_mode = Mock()
        self.dialog._show_trace_controls = Mock()

    def test_native_inputs_and_mouse_drags_do_not_start_a_preview_inside_the_callback(self):
        for input_id in ('traceDetail', 'traceEdgeCoverage', 'traceSmallShapes',
                         'traceRecognizeArcs', 'traceRecognizeCircles', 'traceRecognizeEllipses',
                         'tracePreviewMode', 'imageWidth', 'traceAutoSubject'):
            self.dialog._changed(SimpleNamespace(input=SimpleNamespace(id=input_id)))
        self.dialog.transform.read_drag.return_value = True
        self.dialog._dragged(None)
        self.dialog.command.doExecutePreview.assert_not_called()
        self.dialog.preview_renderer.draw.assert_not_called()

    def test_invalid_validation_does_not_delete_live_graphics(self):
        args = SimpleNamespace(areInputsValid=False)
        with patch.object(self.module._Dialog, '_validate'):
            self.dialog._validate(args)
        self.assertFalse(args.areInputsValid)
        self.dialog.preview_renderer.clear.assert_not_called()
        self.dialog.preview_renderer.close.assert_not_called()

    def test_new_file_replaces_old_graphics_only_at_native_preview(self):
        dialog = self.dialog
        old = dialog.preview_renderer
        for field in ('confirm', 'browse', 'width', 'detail', 'small_shapes', 'arcs',
                      'circles', 'ellipses', 'coverage'):
            setattr(dialog, field, Mock())
        dialog._fits = {}
        raster = Raster(1, 1, bytes((0, 0, 0, 255)), True)
        with patch.object(self.module.image_trace, 'load_image', return_value=raster):
            dialog._load_file('new-source.png')
        self.assertTrue(dialog.raster)
        self.assertFalse(dialog._is_source_entity(old._source_entity))
        old.close.assert_not_called()

        target = object()
        dialog._placements = Mock(return_value=(SimpleNamespace(pivot=(0, 0)), target, None))
        result = Mock()
        dialog._result = Mock(return_value=result)
        dialog._dimensions = Mock()
        dialog.preview_mode.selectedItem.index = 1
        dialog.design = Mock()
        sketch = Mock()
        with patch.object(self.module.fusion_import, 'sketch_for_target', return_value=sketch), \
                patch.object(self.module.trace_render, 'Preview') as make_renderer:
            dialog._preview_graphics(sketch, None)
        old.close.assert_called_once_with()
        make_renderer.assert_called_once_with(dialog.raster)
        make_renderer.return_value.draw.assert_called_once_with(sketch, target, result, 'overlay')
