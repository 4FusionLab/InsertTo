"""Circular alpha features on complete and partially recognised closed paths."""
import math
import unittest

from InsertTo.image_trace import Raster, analyze, trace
from InsertTo.trace_primitives import Arc, Circle, Line, recognize


def rasterize(width, height, ink):
    offsets = [(i + .5) / 8 for i in range(8)]
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            coverage = sum(ink(x + u, y + v) for u in offsets for v in offsets)
            pixels.extend((53, 105, 17, round(255 * coverage / 64)))
    return Raster(width, height, bytes(pixels), True)


def fit(raster, circles, arcs):
    analysis = analyze(raster, 'alpha')
    result = trace(analysis, 1, 1, .65, 0)
    return result, recognize(analysis, result, 1, 1, .65, circles, arcs, False)


class AlphaCurveTests(unittest.TestCase):
    def test_ring_and_hole_are_independent_circles_and_never_arcs_when_disabled(self):
        image = rasterize(90, 85, lambda x, y: 13**2 <= (x - 44.3)**2 + (y - 43.2)**2 <= 28**2)
        raw, result = fit(image, True, False)
        self.assertEqual(result.type_counts, (0, 0, 2, 0))
        self.assertEqual(result.rings, raw.rings)
        for radius, path in zip((28, 13), result.paths):
            circle, = path
            self.assertIsInstance(circle, Circle)
            self.assertAlmostEqual(circle.radius, radius, delta=.25)
            self.assertAlmostEqual(circle.center[0], 44.3, delta=.2)
            self.assertAlmostEqual(circle.center[1], 43.2, delta=.2)
        legacy, disabled = fit(image, False, True)
        self.assertIs(legacy, disabled)

    def test_diagonal_chord_and_major_arc_close_on_the_same_two_nodes(self):
        rotation = complex(math.cos(math.radians(37)), -math.sin(math.radians(37)))
        def clipped(x, y):
            p = (complex(x, y) - (72.3 + 67.2j)) * rotation
            return abs(p) <= 55 and p.real <= 41
        raw, result = fit(rasterize(150, 140, clipped), False, True)
        self.assertEqual(result.type_counts, (1, 1, 0, 0))
        self.assertEqual(result.rings, raw.rings)
        arc, = (p for p in result.paths[0] if isinstance(p, Arc))
        line, = (p for p in result.paths[0] if isinstance(p, Line))
        self.assertEqual(line.start, arc.end)
        self.assertEqual(line.end, arc.start)
        self.assertLess(((complex(*arc.mid) - (72.3 + 67.2j)) * rotation).real, -53)

    def test_local_arc_reuses_all_surviving_step_segments_and_both_shared_nodes(self):
        def step(x, y):
            u, v = x - 70.3, y - 48.2
            return ((u >= 0 and u*u + v*v <= 32**2) or
                    (-50 <= u <= 0 and abs(v) <= 32 and not (u < -27 and v < -8)))
        image = rasterize(112, 90, step)
        raw, result = fit(image, False, True)
        self.assertEqual(result.type_counts, (5, 1, 0, 0))
        ring, = raw.rings
        original = set(zip(ring, ring[1:] + ring[:1]))
        path, = result.paths
        for primitive, following in zip(path, path[1:] + path[:1]):
            self.assertEqual(primitive.end, following.start)
            if isinstance(primitive, Line):
                self.assertIn((primitive.start, primitive.end), original)
            else:
                self.assertIn(primitive.start, ring)
                self.assertIn(primitive.end, ring)
        disabled, off = fit(image, True, False)
        self.assertIs(disabled, off)

    def test_digital_step_is_kept_as_a_unit_if_unmodified_sides_exceed_the_alpha_tolerance(self):
        rotation = complex(math.cos(math.radians(37)), -math.sin(math.radians(37)))
        def step(x, y):
            p = (complex(x, y) - (72.3 + 59.2j)) * rotation
            u, v = p.real, p.imag
            return ((u >= 0 and u*u + v*v <= 32**2) or
                    (-50 <= u <= 0 and abs(v) <= 32 and not (u < -27 and v < -8)))
        baseline, result = fit(rasterize(140, 124, step), True, True)
        self.assertIs(result, baseline)
