"""Check the filled Fusion preview represents the same nested outline topology."""

import math
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from InsertTo import svg_geometry, trace_render
from InsertTo.image_trace import TraceResult
from InsertTo.trace_primitives import Arc, Circle, Ellipse, Line


def cross(a, b, point):
    return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])


def covered(triangles, point):
    for a, b, c in triangles:
        signs = (cross(a, b, point), cross(b, c, point), cross(c, a, point))
        if min(signs) >= 0 or max(signs) <= 0:
            return True
    return False


class FilledPreviewTests(unittest.TestCase):
    def test_fill_respects_hole_island_and_disconnected_sloping_edges(self):
        outer = ((0, 0), (20, 0), (20, 20), (0, 20))
        hole = ((3, 3), (3, 17), (17, 17), (17, 3))
        island = ((6, 6), (14, 6), (8, 12))
        diamond = ((26, 4), (30, 8), (26, 12), (22, 8))
        points, indices = trace_render._fill_mesh((outer, hole, island, diamond))
        self.assertEqual(len(indices) % 3, 0)
        triangles = [tuple(points[i] for i in indices[j:j + 3])
                     for j in range(0, len(indices), 3)]
        self.assertAlmostEqual(sum(abs(cross(a, b, c)) / 2 for a, b, c in triangles),
                               400 - 196 + 24 + 32)
        for point, expected in (((1, 2), True), ((4, 5), False), ((9, 8), True),
                                ((15, 15), False), ((24, 8), True), ((22, 4), False)):
            with self.subTest(point=point):
                self.assertEqual(covered(triangles, point), expected)

    def test_circular_hole_keeps_its_winding_in_the_preview(self):
        hole = ((-1, 0), (0, 1), (1, 0), (0, -1))
        result = TraceResult((hole,), ((Circle((0, 0), 1),),), tolerance_mm=.1)
        ring, = trace_render._preview_rings(result)
        area = sum(x * v - y * u for (x, y), (u, v) in zip(ring, ring[1:] + ring[:1]))
        self.assertLess(area, 0)

    def test_insert_reuses_sketch_points_to_close_each_loop(self):
        points = SimpleNamespace(create=lambda x, y, z: (x, y, z))
        core = SimpleNamespace(Point3D=points)
        sdk = {'adsk': SimpleNamespace(core=core), 'adsk.core': core}
        sketch = Mock()
        rings = (((0, 0), (8, 0), (8, 6), (0, 6)),
                 ((1, 1), (1, 3), (3, 3), (3, 1)))
        made = []

        def line(a, b):
            value = SimpleNamespace(startSketchPoint=object(), endSketchPoint=object())
            made.append((a, b, value))
            return value

        sketch.sketchCurves.sketchLines.addByTwoPoints.side_effect = line
        target = svg_geometry.Placement(10, 20, 40, 60)
        raster = SimpleNamespace(width=8, height=6)
        with patch.dict(sys.modules, sdk):
            trace_render.insert_curves(sketch, target, raster, SimpleNamespace(rings=rings))
        self.assertEqual(len(made), 8)
        self.assertEqual(made[0][:2], ((1., 8., 0), (5., 8., 0)))
        self.assertEqual(made[4][:2], ((1.5, 7., 0), (1.5, 5., 0)))
        for start in (0, 4):
            for i in range(start + 1, start + 4):
                self.assertIs(made[i][0], made[i-1][2].endSketchPoint)
            self.assertIs(made[start + 3][1], made[start][2].startSketchPoint)

    def test_arc_line_loops_share_native_endpoints_for_both_windings(self):
        points = SimpleNamespace(create=lambda x, y, z: (x, y, z))
        core = SimpleNamespace(Point3D=points)
        sdk = {'adsk': SimpleNamespace(core=core), 'adsk.core': core}
        for mid, clockwise in (((4, 2), False), ((4, -2), True)):
            with self.subTest(mid=mid):
                a, b = (0, 0), (8, 0)
                sketch = Mock()
                curves = sketch.sketchCurves
                result = TraceResult((), ((Arc(a, mid, b), Line(b, a)),))
                target = svg_geometry.Placement(10, -5, 40, 30, rotation=.3)
                raster = SimpleNamespace(width=8, height=6)
                with patch.dict(sys.modules, sdk):
                    trace_render.insert_curves(sketch, target, raster, result)
                create_arc = curves.sketchArcs.addByThreePoints
                expected = [(*trace_render._placed_xy(*p, target, raster), 0) for p in (a, mid, b)]
                self.assertEqual(create_arc.call_args.args, tuple(expected))
                arc = create_arc.return_value
                end = arc.startSketchPoint if clockwise else arc.endSketchPoint
                start = arc.endSketchPoint if clockwise else arc.startSketchPoint
                curves.sketchLines.addByTwoPoints.assert_called_once_with(end, start)

    def test_circle_insertion_uses_physical_radius_in_centimetres(self):
        core = SimpleNamespace(Point3D=SimpleNamespace(create=lambda x, y, z: (x, y, z)))
        sdk = {'adsk': SimpleNamespace(core=core), 'adsk.core': core}
        sketch = Mock()
        result = TraceResult((), ((Circle((4, 2), 5),),), sx=2, sy=3)
        with patch.dict(sys.modules, sdk):
            trace_render.insert_curves(sketch, svg_geometry.Placement(0, 0, 16, 18),
                                       SimpleNamespace(width=8, height=6), result)
        args = sketch.sketchCurves.sketchCircles.addByCenterRadius.call_args.args
        self.assertAlmostEqual(args[0][0], .8)
        self.assertAlmostEqual(args[0][1], 1.2)
        self.assertEqual(args[1], .5)
        sketch.sketchCurves.sketchLines.addByTwoPoints.assert_not_called()

    def test_ellipse_insertion_maps_center_and_both_axis_ends_to_the_rotated_sketch(self):
        ellipse = Ellipse((9, 10), (15, 26), (7, 22))
        result = TraceResult((), ((ellipse,),), sx=2, sy=.5, tolerance_mm=.2)
        sketch = Mock()
        core = SimpleNamespace(Point3D=SimpleNamespace(create=lambda x, y, z: (x, y, z)))
        sdk = {'adsk': SimpleNamespace(core=core), 'adsk.core': core}
        target = svg_geometry.Placement(2, -3, 40, 10, rotation=math.pi / 2)
        with patch.dict(sys.modules, sdk):
            trace_render.insert_curves(sketch, target, SimpleNamespace(width=20, height=20), result)
        create = sketch.sketchCurves.sketchEllipses.add
        create.assert_called_once()
        expected = ((-.2, 2., 0), (.6, 3.2, 0), (.4, 1.6, 0))
        for actual, point in zip(create.call_args.args, expected):
            self.assertLess(math.dist(actual, point), 1e-12)

    def test_failed_native_ellipse_aborts_the_insertion(self):
        curves = Mock()
        curves.sketchEllipses.add.return_value = None
        ellipse = Ellipse((1, 2), (6, 2), (1, 4))
        with self.assertRaisesRegex(ValueError, 'traced ellipse'):
            list(trace_render._insert_path(curves, (ellipse,), lambda p: p))
        curves.sketchLines.addByTwoPoints.assert_not_called()

    def test_rotated_ellipse_preview_obeys_physical_chord_error_after_stretch(self):
        ellipse = Ellipse((9, 10), (15, 26), (7, 22))
        result = TraceResult((), ((ellipse,),), sx=2, sy=.5, tolerance_mm=.2)
        ring, = trace_render._preview_rings(result)
        # In physical space the semi-axes are (12,8) and (-4,6) mm.
        step = math.tau / len(ring)
        def physical(angle):
            return (18 + 12 * math.cos(angle) - 4 * math.sin(angle),
                    5 + 8 * math.cos(angle) + 6 * math.sin(angle))

        for i, (start, end) in enumerate(zip(ring, ring[1:] + ring[:1])):
            a = (start[0] * result.sx, start[1] * result.sy)
            b = (end[0] * result.sx, end[1] * result.sy)
            self.assertLess(math.dist(a, physical(i * step)), 1e-12)
            chord_mid = tuple((x + y) / 2 for x, y in zip(a, b))
            self.assertLessEqual(math.dist(chord_mid, physical((i + .5) * step)),
                                 result.tolerance_mm / 4)

    def test_concentric_ellipses_keep_hole_and_restore_source_windings(self):
        outer = ((0, 0), (12, 0), (12, 8), (0, 8))
        hole = ((3, 3), (3, 5), (9, 5), (9, 3))
        # The fitted minor axes have opposite signs to the source loop order.
        paths = ((Ellipse((6, 4), (12, 4), (6, 0)),),
                 (Ellipse((6, 4), (9, 4), (6, 5)),))
        result = TraceResult((outer, hole), paths, sx=1, sy=1, tolerance_mm=.1)
        rings = trace_render._preview_rings(result)
        self.assertGreater(trace_render._area(rings[0]), 0)
        self.assertLess(trace_render._area(rings[1]), 0)
        points, indices = trace_render._fill_mesh(rings)
        triangles = [tuple(points[i] for i in indices[j:j + 3]) for j in range(0, len(indices), 3)]
        self.assertFalse(covered(triangles, (6.2, 4.1)))
        self.assertTrue(covered(triangles, (6.2, 6.1)))
        self.assertFalse(covered(triangles, (6.2, 9.1)))

    def test_chord_budget_applies_in_final_mm_for_stretched_placement(self):
        # A quarter of a circle in physical coordinates passes through a
        # non-axis-aligned middle point. Its complement exercises major arcs.
        sx, sy, radius = 4., 1., 8.
        a, b = (2, 0), (0, 8)
        paths = ((Arc(a, (-2, 0), b), Line(b, a)), (Circle((5, 5), radius),))
        result = TraceResult((), paths, sx, sy, .2)
        major, circle = trace_render._preview_rings(result)
        self.assertEqual((major[0], major[-1]), (a, b))
        self.assertTrue(any(y < -7.9 for _, y in major))
        for ring, center in ((major, (0, 0)), (circle, (5, 5))):
            points = [((x - center[0]) * sx, (y - center[1]) * sy) for x, y in ring]
            for x, y in points:
                self.assertAlmostEqual(math.hypot(x, y), radius)
            pairs = zip(points, points[1:] + (points[:1] if ring is circle else []))
            for (ax, ay), (bx, by) in pairs:
                error = radius - math.hypot((ax + bx) / 2, (ay + by) / 2)
                self.assertLessEqual(error, result.tolerance_mm / 4)

    def test_view_changes_keep_one_raster_and_one_primitive_tessellation(self):
        core, fusion = Mock(), Mock()
        sdk = {'adsk': SimpleNamespace(core=core, fusion=fusion),
               'adsk.core': core, 'adsk.fusion': fusion}
        sketch = Mock()
        group = sketch.parentComponent.parentDesign.rootComponent.customGraphicsGroups.add.return_value
        source, outline = Mock(), Mock()
        group.addGroup.side_effect = [source, outline]
        renderer = trace_render.Preview(SimpleNamespace(width=1, height=1, has_alpha=False,
                                                       rgba=bytes([0, 0, 0, 255])))
        result = TraceResult((), ((Circle((0, 0), 4),),), 1, 1, .2)
        with patch.dict(sys.modules, sdk), patch.object(trace_render, '_matrix'), \
                patch.object(trace_render, '_preview_rings', wraps=trace_render._preview_rings) as sample:
            for mode in ('overlay', 'source', 'filled', 'overlay'):
                renderer.draw(sketch, object(), result, mode)
                self.assertEqual(source.isVisible, mode != 'filled')
                self.assertEqual(outline.isVisible, mode != 'source')
            sample.assert_called_once_with(result)
        source.addMesh.assert_called_once()
        outline.addLines.assert_called_once()
        group.addMesh.assert_called_once()
        self.assertFalse(group.addMesh.return_value.isVisible)

    def test_cancel_removes_live_graphics_group_exactly_once(self):
        renderer = trace_render.Preview(object())
        group = Mock(isValid=True)
        renderer._group = group
        renderer.close()
        renderer.close()
        group.deleteMe.assert_called_once_with()

    def test_tiles_keep_every_sample_in_deer_sized_photo_and_share_seams(self):
        width, height = 1159, 3
        rgba = bytes(v for y in range(height) for x in range(width)
                     for v in (x % 256, y, 128, 255))
        tiles = list(trace_render._source_tiles(SimpleNamespace(
            width=width, height=height, rgba=rgba, has_alpha=False)))
        for xyz, indices, colors in tiles:
            self.assertLess(max(indices), len(xyz) // 3)
            for i in range(len(colors) // 4):
                x = min(width-1, int(xyz[i*3]))
                y = min(height-1, int(-xyz[i*3+1]))
                self.assertEqual(colors[i*4:i*4+4], bytes((x % 256, y, 128, 255)))
        self.assertEqual(tiles[0][0][128*3:129*3], tiles[1][0][:3])
        self.assertEqual(tiles[0][2][128*4:129*4], tiles[1][2][:4])

    def test_extremely_wide_source_has_bounded_preview_and_reaches_last_pixel(self):
        raster = SimpleNamespace(width=30000, height=2, has_alpha=False,
                                 rgba=bytes([40, 100, 180, 255]) * 60000)
        tiles = list(trace_render._source_tiles(raster))
        self.assertLessEqual(len(tiles), 17)
        self.assertEqual(max(max(xyz[::3]) for xyz, _, _ in tiles), 30000)

    def test_overlay_preserves_source_and_never_joins_separate_rings(self):
        raster = SimpleNamespace(width=2, height=2, rgba=bytes([0, 0, 0, 255] * 4),
                                 has_alpha=False)
        renderer = trace_render.Preview(raster)
        core, fusion = Mock(), Mock()
        sdk = {'adsk': SimpleNamespace(core=core, fusion=fusion),
               'adsk.core': core, 'adsk.fusion': fusion}
        sketch = Mock()
        groups = sketch.parentComponent.parentDesign.rootComponent.customGraphicsGroups
        group = groups.add.return_value
        source, outline, replacement = Mock(), Mock(), Mock()
        group.addGroup.side_effect = [source, outline, replacement]
        rings = (((0, 0), (1, 0), (1, 1)), ((4, 4), (5, 4), (5, 5)))
        with patch.dict(sys.modules, sdk), patch.object(trace_render, '_matrix'), \
                patch.object(trace_render, '_coordinates') as coords:
            renderer.draw(sketch, object(), SimpleNamespace(rings=rings), 'overlay')
            coords.assert_called_once_with([p for ring in rings for p in (*ring, ring[0])])
            for call in outline.addLines.call_args_list:
                self.assertEqual(call.args[1:], ([], True, [4, 4]))
            renderer.draw(sketch, object(), SimpleNamespace(rings=()), 'overlay')
            renderer.draw(sketch, object(), SimpleNamespace(rings=rings[:1]), 'overlay')
        groups.add.assert_called_once()
        source.addMesh.assert_called_once()
        outline.deleteMe.assert_called_once()
        self.assertEqual(replacement.addLines.call_count, 1)

    def test_cancel_during_insertion_restores_compute_and_hides_progress(self):
        sdk = Mock()
        sketch = Mock(isComputeDeferred=False)
        sketch.parentComponent.parentDesign.timeline = None
        progress = sdk.core.Application.get.return_value.userInterface.createProgressDialog.return_value
        progress.wasCancelled = True
        ring = tuple((i, i % 2) for i in range(250))
        with patch.dict(sys.modules, {'adsk': sdk, 'adsk.core': sdk.core}):
            with self.assertRaisesRegex(ValueError, 'cancelled'):
                trace_render.insert_curves(sketch, svg_geometry.Placement(0, 0, 10, 10),
                                           SimpleNamespace(width=250, height=2),
                                           SimpleNamespace(rings=(ring,)))
        self.assertEqual(sketch.sketchCurves.sketchLines.addByTwoPoints.call_count, 50)
        self.assertFalse(sketch.isComputeDeferred)
        progress.hide.assert_called_once()
