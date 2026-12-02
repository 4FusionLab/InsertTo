"""Full, oriented ellipses and independent recognition controls."""
import itertools
import math
import unittest

from InsertTo.image_trace import Analysis, TraceResult
from InsertTo.trace_ellipses import fit_ellipse
from InsertTo.trace_primitives import Circle, Ellipse, recognize


def oval(center, a, b, angle=0., count=144):
    axis = complex(math.cos(angle), math.sin(angle))
    points = []
    for i in range(count):
        t = i * math.tau / count
        p = center + axis * complex(a * math.cos(t), b * math.sin(t))
        points.append((p.real, p.imag))
    return tuple(points)


def recognize_rings(rings, circles=False, arcs=False, ellipses=True, sx=1., sy=1.):
    analysis = Analysis(tuple((r,) for r in rings))
    result = TraceResult(rings)
    return recognize(analysis, result, sx, sy, .65 * min(sx, sy), circles, arcs, ellipses)


class TraceEllipseTests(unittest.TestCase):
    def test_rotated_axes_and_centres_are_independent_of_boundary_winding(self):
        spin = .63
        center = complex(82, 91)
        ring = oval(center, 43, 16, spin)
        for contour in (ring, tuple(reversed(ring))):
            out = recognize_rings((contour,))
            self.assertEqual(out.type_counts, (0, 0, 0, 1))
            shape = out.paths[0][0]
            self.assertIsInstance(shape, Ellipse)
            origin = complex(*shape.center)
            axis = complex(*shape.major) - origin
            normal = complex(*shape.minor) - origin
            self.assertLess(abs(origin - center), 1e-8)
            self.assertAlmostEqual(abs(axis), 43, delta=.02)
            self.assertAlmostEqual(abs(normal), 16, delta=.02)
            self.assertAlmostEqual((axis.conjugate() * normal).real, 0, places=9)
            self.assertAlmostEqual(abs((axis / abs(axis) * complex(math.cos(spin), -math.sin(spin))).imag), 0)

    def test_each_of_the_eight_combinations_preserves_exclusivity(self):
        disk = oval(-50 + 0j, 15, 15)
        elongated = oval(50 + 0j, 20, 12, .48)
        for circles, arcs, ellipses in itertools.product((False, True), repeat=3):
            out = recognize_rings((disk, elongated), circles, arcs, ellipses)
            expected = (0 if circles else len(disk)) + (0 if ellipses else len(elongated))
            self.assertEqual(out.type_counts, (expected, 0, int(circles), int(ellipses)))
            self.assertEqual(out.rings, (disk, elongated))

    def test_physical_stretch_changes_primitive_and_keeps_axes_perpendicular(self):
        disk = oval(10 + 20j, 16, 16)
        stretched = recognize_rings((disk,), True, True, True, sx=2)
        self.assertEqual(stretched.type_counts, (0, 0, 0, 1))
        physical_circle = recognize_rings((oval(0j, 12, 24),), True, True, True, sx=2)
        self.assertIsInstance(physical_circle.paths[0][0], Circle)
        rotated = recognize_rings((oval(0j, 24, 12, .7),), sx=2).paths[0][0]
        u = complex(2*(rotated.major[0] - rotated.center[0]), rotated.major[1] - rotated.center[1])
        v = complex(2*(rotated.minor[0] - rotated.center[0]), rotated.minor[1] - rotated.center[1])
        self.assertAlmostEqual((u.conjugate() * v).real, 0, places=8)

    def test_inscribed_polygons_and_unresolved_axis_difference_stay_linear(self):
        for count in (12, 16, 20):
            corners = oval(0j, 9, 6, .35, count)
            # Subdivision must not hide a genuine angular feature.
            ring = tuple((x + (u - x)*j/6, y + (v - y)*j/6)
                         for (x,y),(u,v) in zip(corners, corners[1:] + corners[:1]) for j in range(6))
            self.assertFalse(recognize_rings((ring,)).paths)
        almost_round = oval(0j, 40, 39.8, .44)
        self.assertFalse(recognize_rings((almost_round,)).paths)

    def test_tight_clearance_preserves_an_unrelated_hole(self):
        outer = oval(0j, 28, 12, .15)
        hole = tuple(reversed(oval(0j, 27.93, 11.93, .15)))
        remote = oval(70 + 0j, 12, 6)
        analysis = Analysis(((outer, hole), (remote,)))
        raw = TraceResult((outer, hole, remote))
        out = recognize(analysis, raw, 1, 1, .65, False, False, True)
        self.assertEqual(out.type_counts, (len(outer) + len(hole), 0, 0, 1))
        self.assertIsInstance(out.paths[2][0], Ellipse)

    def test_certificate_covers_edge_interiors_in_both_directions(self):
        points = tuple(complex(*p) for p in oval(17 + 3j, 42, 13, .57, 128))
        fitted = fit_ellipse(points, 1, .65)
        self.assertIsNotNone(fitted)
        def distance_to_segment(p, a, b):
            d = b - a
            projection = min(1., max(0., ((p - a)*d.conjugate()).real / abs(d)**2))
            return abs(p - (a + projection*d))
        local = [fitted.local(p) for p in points]
        edges = list(zip(local, local[1:] + local[:1]))
        for i in range(768):
            point = fitted.at(math.tau * i / 768)
            self.assertLessEqual(min(distance_to_segment(point, a, b) for a,b in edges), fitted.error_bound + 1e-9)
        for a,b in edges:
            for j in range(9):
                point = a + (b - a)*j/8
                self.assertLessEqual(fitted.projection(point)[1], fitted.error_bound + 1e-9)
