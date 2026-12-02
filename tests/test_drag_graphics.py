"""Drawing updates stay independent of sketch size and handle non-XY sketch planes."""

import math
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from InsertTo.drag_graphics import DragGraphics, _world_matrix
from InsertTo.svg_geometry import Placement, placement_delta


class DragGraphicsTests(unittest.TestCase):
    def test_world_transform_for_a_rotated_drawing_on_offset_yz_plane(self):
        basis = [(5, 6, 7), (0, 1, 0), (0, 0, 1), (1, 0, 0)]
        source = Placement(10, 20, 100, 50)
        target = Placement(70, 50, 200, 150, math.pi / 2)
        cells = _world_matrix(basis, placement_delta(source, target))
        for point, expected in [([1, 2, 0, 1], [5, 1, 14]),
                                ([11, 7, 0, 1], [5, -14, 34])]:
            for i, world in enumerate(expected):
                actual = sum(cells[4*i+j]*p for j, p in enumerate(point))
                self.assertAlmostEqual(actual, world)

    def test_drag_reuses_uploaded_coordinates_and_recovers_after_rollback(self):
        root, sdk, coords = Mock(), Mock(), [0, 0, 0, 0, 1, 0]
        page = Placement(0, 0, 100, 50)
        next_page = Placement(20, 10, 100, 50)
        basis = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
        group1, group2 = Mock(isValid=True), Mock(isValid=True)
        root.customGraphicsGroups.add.side_effect = [group1, group2]
        drawing = DragGraphics(root, basis, page, [(False, coords, [0, 1])])
        with patch.dict(sys.modules, {'adsk': sdk, 'adsk.core': sdk.core, 'adsk.fusion': sdk.fusion}):
            drawing.show(page)
            drawing.show(next_page)
            drawing.show(next_page)
            self.assertEqual(root.customGraphicsGroups.add.call_count, 1)
            group1.addLines.assert_called_once_with(sdk.fusion.CustomGraphicsCoordinates.create.return_value, [0, 1], False)
            self.assertEqual(sdk.core.Matrix3D.create.call_count, 2)
            group1.isValid = False
            drawing.show(next_page)
            group2.addLines.assert_called_once_with(sdk.fusion.CustomGraphicsCoordinates.create.return_value, [0, 1], False)
            drawing.clear()
            group2.deleteMe.assert_called_once()

    def test_changing_free_outline_only_updates_outline_batch(self):
        sdk, root = Mock(), Mock()
        art, page_outline, art_outline = Mock(), Mock(), Mock()
        group = root.customGraphicsGroups.add.return_value
        group.addLines.side_effect = [art, page_outline, art_outline]
        page = Placement(0, 0, 100, 50)
        basis = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
        drawing = DragGraphics(root, basis, page, [(False, [0, 0, 0, 0, 1, 0], [0, 1])])
        with patch.dict(sys.modules, {'adsk': sdk, 'adsk.core': sdk.core, 'adsk.fusion': sdk.fusion}):
            drawing.set_outline((0, 0, 100, 50))
            drawing.show(page)
            self.assertGreater(art.weight, page_outline.weight)
            self.assertGreater(art.depthPriority, page_outline.depthPriority)
            styles = sdk.fusion.LineStylePatterns
            self.assertEqual(art.lineStylePattern, styles.continuousLineStylePattern)
            self.assertEqual(page_outline.lineStylePattern, styles.dashedLineStylePattern)
            self.assertEqual(art.color, sdk.fusion.CustomGraphicsShowThroughColorEffect.create.return_value)
            self.assertEqual(page_outline.color, sdk.fusion.CustomGraphicsSolidColorEffect.create.return_value)
            drawing.set_outline((12, 4, 12, 30))
            drawing.show(page)
            page_outline.deleteMe.assert_called_once()
            self.assertEqual(group.addLines.call_args.args[1], [0, 2])
            drawing.set_outline(None)
            drawing.show(page)
            art_outline.deleteMe.assert_called_once()
            art.deleteMe.assert_not_called()
            self.assertEqual(group.addLines.call_count, 3)

    def test_artwork_extents_are_measured_lazily_and_cached_in_mm(self):
        sdk = Mock()
        curves = [object(), object()]
        drawing = DragGraphics(None, None, None, [], curves)
        manager = sdk.fusion.TemporaryBRepManager.get.return_value
        box = SimpleNamespace(minPoint=SimpleNamespace(x=1.5, y=-2),
                              maxPoint=SimpleNamespace(x=4, y=8))
        manager.createWireFromCurves.return_value = SimpleNamespace(preciseBoundingBox=box), []
        manager.createWireFromCurves.assert_not_called()
        with patch.dict(sys.modules, {'adsk': sdk, 'adsk.fusion': sdk.fusion}):
            self.assertEqual(drawing.artwork_bounds(), (15, -20, 40, 80))
            self.assertEqual(drawing.artwork_bounds(), (15, -20, 40, 80))
        manager.createWireFromCurves.assert_called_once_with(curves, True)
