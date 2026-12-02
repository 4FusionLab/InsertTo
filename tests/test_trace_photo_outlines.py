"""Accuracy and clearance for simplification of photographed silhouettes."""

from dataclasses import replace
import math
import unittest

from InsertTo import image_trace


def distance(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0., min(1., ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


class PhotoOutlineTests(unittest.TestCase):
    def test_pixel_steps_follow_source_with_physical_error_and_fewer_turns(self):
        # A long sloping edge crosses rounded sample pixels of different widths.
        steps = [(0, 0)]
        for i in range(41):
            x, y = steps[-1]
            steps.extend(((x + (2 if i % 5 == 0 else 1), y),
                          (x + (2 if i % 5 == 0 else 1), y + (2 if i % 6 == 0 else 1))))
        ring = tuple(steps + [(0, steps[-1][1])])
        analysis = image_trace.Analysis(((ring,),), preserve_corners=False, photo=True)
        for sx, sy, tolerance in ((1, 1, 1.09), (.3, .45, .41)):
            with self.subTest(sx=sx, sy=sy):
                result, = image_trace.trace(analysis, sx, sy, tolerance, 0).rings
                legacy, = image_trace.trace(replace(analysis, photo=False), sx, sy, tolerance, 0).rings
                self.assertLess(len(result), len(legacy))
                self.assertTrue(set(result).issubset(ring))
                self.assertEqual((max(x for x, y in result), max(y for x, y in result)), steps[-1])
                for a, b in zip(result, result[1:] + result[:1]):
                    i, j = ring.index(a), ring.index(b)
                    chain = ring[i:j + 1] if i < j else ring[i:] + ring[:j + 1]
                    pa, pb = (a[0] * sx, a[1] * sy), (b[0] * sx, b[1] * sy)
                    self.assertLessEqual(max(distance((x * sx, y * sy), pa, pb) for x, y in chain),
                                         tolerance + 1e-10)
        self.assertEqual(image_trace.trace(analysis, 1, 1, 0, 0).rings, (ring,))

    def test_shortcut_cannot_cross_a_hole_inside_a_narrow_protrusion(self):
        outer = ((0, 0), (60, 0), (60, 40), (36, 40), (36, 44),
                 (26, 44), (26, 40), (8, 40), (8, 48), (0, 48))
        hole = ((28, 41), (28, 43), (34, 43), (34, 41))
        analysis = image_trace.Analysis(((outer, hole),), preserve_corners=False, photo=True)
        result, retained_hole = image_trace.trace(analysis, 1., 1., 8., 0).rings
        self.assertEqual(retained_hole, hole)
        self.assertTrue(all(image_trace._contains(result, x, y) for x, y in hole))
        self.assertGreater(image_trace._area(result), 0)
