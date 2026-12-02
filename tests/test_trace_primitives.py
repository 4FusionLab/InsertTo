"""Independent recognition controls and geometry checks in final sketch units."""
import math
import unittest

from InsertTo.image_trace import Analysis, TraceResult
from InsertTo.trace_primitives import Arc, Circle, Line, recognize


def oval(cx, cy, rx, ry, count=128):
    return tuple((cx + rx * math.cos(i * math.tau / count),
                  cy + ry * math.sin(i * math.tau / count)) for i in range(count))


def fit(rings, scales=(1., 1.), tolerance=.65, circles=True, arcs=True):
    analysis = Analysis(tuple((ring,) for ring in rings))
    return recognize(analysis, TraceResult(rings), *scales, tolerance, circles, arcs)


def rounded_slot():
    right = [(40 + 15 * math.cos(i * math.pi / 48), 15 * math.sin(i * math.pi / 48))
             for i in range(-24, 25)]
    left = [(15 * math.cos(i * math.pi / 48), 15 * math.sin(i * math.pi / 48))
            for i in range(24, 73)]
    return tuple(right + left)


class TracePrimitiveTests(unittest.TestCase):
    def test_checkboxes_do_not_emulate_each_other(self):
        disk = oval(2, 4, 18, 18)
        for circles in (False, True):
            for arcs in (False, True):
                result = fit((disk,), circles=circles, arcs=arcs)
                self.assertEqual(result.type_counts, (0, 0, 1, 0) if circles else (128, 0, 0, 0))
                self.assertEqual(result.rings, (disk,))
                if circles:
                    circle, = result.paths[0]
                    self.assertIsInstance(circle, Circle)
                    self.assertAlmostEqual(circle.center[0], 2)
                    self.assertAlmostEqual(circle.center[1], 4)
                    self.assertAlmostEqual(circle.radius, 18, delta=.01)
        baseline = TraceResult((disk,))
        self.assertIs(recognize(Analysis(((disk,),)), baseline, 1, 1, .65, False, False), baseline)

    def test_tangent_slot_preserves_geometry_and_winding_after_rotation(self):
        angle = math.radians(37)
        rotate = complex(math.cos(angle), math.sin(angle))
        slot = tuple((w.real, w.imag) for x, y in rounded_slot()
                     for w in [complex(x, y) * rotate + complex(12, -9)])
        for ring in (slot, tuple(reversed(slot))):
            self.assertEqual(fit((ring,), arcs=False).type_counts, (len(ring), 0, 0, 0))
            result = fit((ring,), circles=False)
            self.assertEqual(result.type_counts, (2, 2, 0, 0))
            lines = [obj for obj in result.paths[0] if isinstance(obj, Line)]
            for line in lines:
                self.assertAlmostEqual(math.dist(line.start, line.end), 40, delta=.01)
            curves = result.paths[0]
            for i, current in enumerate(curves):
                following = curves[(i + 1) % 4]
                self.assertEqual(current.end, following.start)
                if isinstance(current, Arc):
                    center = (complex(*current.start) + complex(*current.end)) / 2
                    self.assertAlmostEqual(abs(complex(*current.mid) - center), 15, delta=.01)
                    radius = complex(*current.end) - center
                    side = complex(*following.end) - complex(*following.start)
                    self.assertAlmostEqual((radius.conjugate() * side).real, 0, delta=1e-8)
            old_area = sum(x * v - y * u for (x, y), (u, v) in zip(ring, ring[1:] + ring[:1]))
            ends = tuple(c.start for c in curves)
            new_area = sum(x * v - y * u for (x, y), (u, v) in zip(ends, ends[1:] + ends[:1]))
            self.assertGreater(old_area * new_area, 0)

    def test_four_quarter_arcs_keep_their_straight_sides(self):
        points = []
        for cx, cy, start in ((80, 10, -90), (80, 50, 0), (10, 50, 90), (10, 10, 180)):
            for step in range(25):
                angle = math.radians(start + 90 * step / 24)
                points.append((cx + 10 * math.cos(angle), cy + 10 * math.sin(angle)))
        result = fit((tuple(points),))
        self.assertEqual(result.type_counts, (4, 4, 0, 0))
        path, = result.paths
        for current, following in zip(path, path[1:] + path[:1]):
            self.assertEqual(current.end, following.start)

    def test_major_arc_on_both_windings_keeps_flat_and_true_side(self):
        # The chord truncates the right side. The selected arc passes far left
        # of its centre, regardless of the starting vertex and winding.
        ring = tuple((70 * math.cos(.6 + (math.tau - 1.2) * i / 90),
                      70 * math.sin(.6 + (math.tau - 1.2) * i / 90)) for i in range(91))
        for test_ring in (ring[17:] + ring[:17], tuple(reversed(ring))):
            result = fit((test_ring,))
            self.assertEqual(result.type_counts, (1, 1, 0, 0))
            arc, = (c for c in result.paths[0] if isinstance(c, Arc))
            self.assertAlmostEqual(arc.mid[0], -70)
            self.assertAlmostEqual(arc.mid[1], 0)
            self.assertAlmostEqual(arc.start[0], arc.end[0])

    def test_nearby_hole_blocks_fit_but_filtered_islands_do_not_change_alignment(self):
        outer = oval(0, 0, 40, 40)
        hole = tuple(reversed(oval(0, 0, 39.5, 39.5)))
        remote = oval(120, 0, 15, 15)
        result = fit((outer, hole, remote))
        self.assertEqual(result.type_counts, (256, 0, 1, 0))
        self.assertIsInstance(result.paths[2][0], Circle)

        gone = ((-80, -80), (-79, -80), (-80, -79))
        keep = Analysis(((gone,), (outer, hole), (remote,)))
        result = recognize(keep, TraceResult((remote,)), 1, 1, .65, True, True)
        self.assertEqual(result.type_counts, (0, 0, 1, 0))
        self.assertAlmostEqual(result.paths[0][0].center[0], 120)

    def test_polygon_and_rotated_near_ellipse_within_loose_tolerance_stay_lines(self):
        tiny_polygon = oval(0, 0, 20, 20, 20)
        dense_polygon = tuple((x + t * (u - x) / 5, y + t * (v - y) / 5)
                              for (x, y), (u, v) in zip(tiny_polygon, tiny_polygon[1:] + tiny_polygon[:1])
                              for t in range(5))
        spin = complex(math.cos(.64), math.sin(.64))
        near_oval = tuple((w.real, w.imag) for x, y in oval(0, 0, 80, 80.8)
                          for w in [complex(x, y) * spin])
        for ring in (tiny_polygon, dense_polygon, near_oval):
            self.assertEqual(fit((ring,), tolerance=3).type_counts, (len(ring), 0, 0, 0))

    def test_fitting_in_physical_space_only(self):
        circle = oval(0, 0, 20, 20)
        self.assertEqual(fit((circle,), scales=(2, 1)).type_counts, (128, 0, 0, 0))
        ellipse = oval(0, 0, 20, 40)
        upright = fit((ellipse,), scales=(2, 1))
        self.assertEqual(upright.type_counts, (0, 0, 1, 0))
        self.assertAlmostEqual(upright.paths[0][0].radius, 40, delta=.02)
        self.assertEqual((upright.sx, upright.sy), (2, 1))
