import math
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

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

    def test_linked_rectangle_follows_its_original_edge_through_large_rotations(self):
        def rotated_rectangle(degrees, reverse):
            co, si = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
            points = [(co*x - si*y, si*x + co*y) for x, y in ((2, 5), (10, 5), (10, 9), (2, 9))]
            edges = [(points[i], points[(i+1) % 4]) for i in (3, 0, 2, 1)]
            if reverse:
                edges = [(b, a) for a, b in reversed(edges)]
            return [segment(a, b) for a, b in edges]

        for reverse in (False, True):
            initial = rotated_rectangle(44, reverse)
            frame = adapter.Frame((20, 50, 100, 90), math.radians(44))
            axis = adapter.capture_frame_axis(initial, frame)
            self.assertIsNotNone(axis)
            for degrees in (45, 46, 90, 134, 180, 224, 314):
                with self.subTest(degrees=degrees, reverse=reverse):
                    updated = adapter.resolve_frame_axis(rotated_rectangle(degrees, reverse), axis)
                    self.assertAlmostEqual(math.cos(updated.angle), math.cos(math.radians(degrees)))
                    self.assertAlmostEqual(math.sin(updated.angle), math.sin(math.radians(degrees)))
                    for actual, expected in zip(updated.bounds, frame.bounds):
                        self.assertAlmostEqual(actual, expected)

    def test_linked_axis_rejects_an_open_or_deformed_rectangle(self):
        edges = loop([(0, 0), (3, 0), (3, 1), (0, 1)])
        frame = adapter.Frame((0, 0, 30, 10))
        axis = adapter.capture_frame_axis(edges, frame)
        self.assertIsNotNone(axis)
        trapezoid = loop([(0, 0), (3, 0), (2, 1), (0, 1)])
        self.assertIsNone(adapter.resolve_frame_axis(trapezoid, axis))
        self.assertIsNone(adapter.capture_frame_axis(trapezoid, frame))
        self.assertIsNone(adapter.resolve_frame_axis(edges[:3] + [edges[0]], axis))

    def test_general_polygon_uses_sketch_axes(self):
        trapezoid = loop([(1, 1), (3, 2), (2, 4), (0, 2)])
        self.assertEqual(adapter._rectangle_angle([s.geometry for s in trapezoid]), 0)

    @patch.object(adapter.svg_geometry, 'normalized_svg', return_value='<svg/>')
    def test_native_origin_uses_rotated_top_left_in_centimetres(self, normalize):
        angle = math.radians(30)
        frame = adapter.Frame((10, 20, 50, 80), angle)
        target = Placement(10, 20, 40, 60, rotation=angle)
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

    def test_free_placement_adds_only_its_transformed_outline(self):
        target = Placement(4, 17, 15, 20, rotation=.3, artwork_box=(5, 18, 8, 24))
        sketch = object()
        with patch.object(adapter, '_insert_curves') as insert, patch.object(adapter, '_add_outline') as outline:
            adapter.import_svg(sketch, None, target, None)
            insert.assert_called_once_with(sketch, None, target)
            outline.assert_called_once_with(sketch, target.outline)

    def test_one_dimensional_artwork_adds_one_construction_line(self):
        core = SimpleNamespace(Point3D=SimpleNamespace(create=lambda x, y, z: (x, y, z)))
        modules = {'adsk': SimpleNamespace(core=core), 'adsk.core': core}
        for box in ((2, 1, 2, 5), (1, 2, 5, 2), (1, 2, 5, 2 + 1e-10)):
            with self.subTest(box=box), patch.dict(sys.modules, modules):
                target = Placement(0, 0, 10, 10, rotation=.3, artwork_box=box)
                sketch = Mock()
                adapter._add_outline(sketch, target.outline)
                add = sketch.sketchCurves.sketchLines.addByTwoPoints
                start, end = target.outline[0], target.outline[2]
                add.assert_called_once_with((start[0]/10, start[1]/10, 0),
                                            (end[0]/10, end[1]/10, 0))
                self.assertIs(add.return_value.isConstruction, True)

    def test_existing_sketch_is_reused_and_invalid_reference_rejected(self):
        valid = SimpleNamespace(isValid=True)
        self.assertIs(adapter.sketch_for_target(None, valid, None), valid)
        with self.assertRaisesRegex(ValueError, 'no longer available'):
            adapter.sketch_for_target(None, SimpleNamespace(isValid=False), None)

    def test_artwork_measurement_is_isolated_and_always_removes_scratch_sketch(self):
        drawing = SimpleNamespace(width_mm=100, height_mm=90)
        sketch = Mock()
        scratch = sketch.parentComponent.sketches.addWithoutEdges.return_value
        scratch.sketchCurves = [SimpleNamespace(isConstruction=True, geometry='helper'),
                                SimpleNamespace(isConstruction=False, geometry='path')]
        manager = Mock()
        box = SimpleNamespace(minPoint=SimpleNamespace(x=1, y=2), maxPoint=SimpleNamespace(x=3, y=4))
        manager.createWireFromCurves.return_value = SimpleNamespace(preciseBoundingBox=box), []
        fusion = SimpleNamespace(TemporaryBRepManager=SimpleNamespace(get=lambda: manager))
        modules = {'adsk': SimpleNamespace(fusion=fusion), 'adsk.fusion': fusion}
        with patch.dict(sys.modules, modules), patch.object(adapter, '_insert_curves') as insert:
            self.assertEqual(adapter.measure_artwork(sketch, drawing), (10, 20, 30, 40))
            insert.assert_called_once_with(scratch, drawing, Placement(0, 0, 100, 90))
            manager.createWireFromCurves.assert_called_once_with(['path'], True)
            insert.side_effect = ValueError('bad SVG')
            with self.assertRaisesRegex(ValueError, 'bad SVG'):
                adapter.measure_artwork(sketch, drawing)
        self.assertEqual(scratch.deleteMe.call_count, 2)
