"""Circular subpaths on composite artwork, with physical clearance and flat edges."""

import math
import unittest

from InsertTo.image_trace import Analysis, trace
from InsertTo.trace_primitives import Arc, Line, _arc, recognize


def fit(raw, tolerance=.65):
    analysis = Analysis(((tuple(raw),),), preserve_corners=False)
    result = trace(analysis, 1, 1, tolerance, 0)
    return recognize(analysis, result, 1, 1, tolerance, True, True)


def samples(center, radius, start, end, steps):
    return [center + radius * complex(math.cos(start + (end - start) * i / steps),
                                      math.sin(start + (end - start) * i / steps))
            for i in range(steps + 1)]


def as_xy(points):
    return [(v.real, v.imag) for v in points]


class LocalLogoArcTests(unittest.TestCase):
    def test_curved_band_with_short_ends_keeps_both_concentric_arcs(self):
        outer = samples(0j, 35, .3, 5, 120)
        inner = samples(0j, 31, 5, .3, 110)
        ring = tuple(as_xy(outer + inner))
        solid = fit(ring)
        self.assertEqual(solid.type_counts, (2, 2, 0, 0))

        frame = ((-80, -80), (80, -80), (80, 80), (-80, 80))
        hole = tuple(reversed(ring))
        analysis = Analysis(((frame, hole),), preserve_corners=False)
        baseline = trace(analysis, 1, 1, .65, 0)
        negative = recognize(analysis, baseline, 1, 1, .65, True, True)
        self.assertEqual(negative.type_counts, (6, 2, 0, 0))
        for path in (solid.paths[0], negative.paths[1]):
            for first, following in zip(path, path[1:] + path[:1]):
                self.assertEqual(first.end, following.start)
            for primitive in path:
                if isinstance(primitive, Line):
                    self.assertAlmostEqual(math.dist(primitive.start, primitive.end), 4, delta=.01)

    def test_lobe_blending_into_a_free_tail_keeps_a_major_arc(self):
        radius, end_angle = 32, math.tau + .75
        lobe = samples(0j, radius, math.pi, end_angle, 100)
        end = lobe[-1]
        tangent = complex(-math.sin(end_angle), math.cos(end_angle))
        tip = complex(-radius, 49)
        control = end + 32 * tangent
        tail = [(1 - t) ** 2 * end + 2 * (1 - t) * t * control + t * t * tip
                for t in (i / 80 for i in range(1, 81))]
        result = fit(as_xy(lobe + tail))
        self.assertEqual(result.type_counts[1:], (1, 0, 0))
        self.assertGreater(result.type_counts[0], 1)
        arc, = (c for c in result.paths[0] if isinstance(c, Arc))
        self.assertIn(arc.start, as_xy(lobe + tail))
        self.assertIn(arc.end, as_xy(lobe + tail))
        self.assertLess(arc.mid[1], -20)

    def test_flat_shelf_at_end_of_letter_cannot_be_absorbed(self):
        # A 4 px flat can appear circular at a .65 px global error budget.
        # The right side really curves and must pass on its own evidence.
        flank = samples(0j, 8, -.6, math.pi / 2, 40)
        shelf = [complex(-x, 8 + .016 * math.sin(x)) for x in range(1, 5)]
        self.assertIsNotNone(_arc(tuple(flank), 1, .65))
        self.assertIsNone(_arc(tuple(flank + shelf), 1, .65))

    def test_finite_arc_clearance_only_applies_to_the_covered_sweep(self):
        fit_arc = _arc(tuple(samples(0j, 20, 0, math.pi / 2, 80)), 1, .65)
        self.assertIsNotNone(fit_arc)
        band = fit_arc[0]
        self.assertTrue(band.clear(((-21 + 0j, -19 + 0j),), .5))
        self.assertFalse(band.clear(((19 + 0j, 21 + 0j),), .5))
        self.assertFalse(band.clear(((0 + 19.8j, .1 + 20.2j),), .5))
        normal = complex(1, 1) / math.sqrt(2)
        self.assertFalse(band.clear(((normal * 19, normal * 21),), .05))
