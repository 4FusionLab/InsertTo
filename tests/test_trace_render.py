"""Check the filled Fusion preview represents the same nested outline topology."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from InsertTo import svg_geometry, trace_render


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
