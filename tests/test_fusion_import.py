import math
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from InsertTo import fusion_import as adapter
from InsertTo.svg_geometry import Placement


def segment(a, b):
    start = SimpleNamespace(x=a[0], y=a[1])
    end = SimpleNamespace(x=b[0], y=b[1])
    geometry = SimpleNamespace(objectType='adsk::core::Line3D', startPoint=start, endPoint=end,
                               evaluator=SimpleNamespace(getEndPoints=lambda: (True, start, end)))
    return SimpleNamespace(objectType='adsk::fusion::SketchLine', geometry=geometry)


def loop(points):
    return [segment(points[i - 1], point) for i, point in enumerate(points)]


class FrameTests(unittest.TestCase):
    def test_only_one_complete_contour(self):
        shape = loop([(0, 0), (3, 0), (3, 3), (0, 3)])
        self.assertTrue(adapter._closed_chain([shape[i] for i in [3, 1, 0, 2]]))
        self.assertFalse(adapter._closed_chain(shape[:-1]))
        self.assertFalse(adapter._closed_chain(shape + [segment((0, 0), (1, 1))]))
        self.assertFalse(adapter._closed_chain(shape + loop([(6, 6), (7, 6), (7, 7)])))

    def test_rotated_rectangle_has_reproducible_local_axes(self):
        points = [(1, 1), (3, 2), (2.5, 3), (.5, 2)]
        for order in (points, list(reversed(points)), points[1:] + points[:1]):
            self.assertAlmostEqual(adapter._rectangle_angle([s.geometry for s in loop(order)]),
                                   math.atan2(1, 2))

    def test_general_polygon_uses_sketch_axes(self):
        trapezoid = loop([(1, 1), (3, 2), (2, 4), (0, 2)])
        self.assertEqual(adapter._rectangle_angle([s.geometry for s in trapezoid]), 0)

    @patch.object(adapter.svg_geometry, 'normalized_svg', return_value='<svg/>')
    def test_native_origin_uses_rotated_top_left_in_centimetres(self, normalize):
        angle = math.radians(30)
        frame = adapter.Frame((10, 20, 50, 80), angle)
        target = Placement(10, 20, 40, 60)
        calls = []
        curves = SimpleNamespace(count=0)

        def insert(path, x, y, scale):
            calls.append((Path(path), x, y, scale))
            self.assertEqual(Path(path).read_text(), '<svg/>')
            curves.count += 1
            return True

        adapter.import_svg(SimpleNamespace(sketchCurves=curves, importSVG=insert), None, target, frame)
        path, x, y, scale = calls[0]
        self.assertFalse(path.exists())
        self.assertAlmostEqual(x, math.cos(angle) - 8 * math.sin(angle))
        self.assertAlmostEqual(y, 5 * math.sin(angle) + 8 * math.cos(angle))
        self.assertEqual(scale, 1)
        normalize.assert_called_once_with(None, target, rotation=angle)
