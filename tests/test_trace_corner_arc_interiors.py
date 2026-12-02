"""Circular interiors behind threshold-distorted end joins of a C-shaped ribbon."""
import math
import unittest

from InsertTo.image_trace import Analysis, TraceResult, trace
from InsertTo.trace_primitives import Arc, Line, recognize


def ribbon():
    # The first and last three degrees drift at the threshold. In between, the
    # exterior and interior both have constant radius and substantial coverage.
    sweep = math.radians(270)
    ring = []
    for radius, direction in ((40, 1), (24, -1)):
        indices = range(161) if direction == 1 else reversed(range(161))
        for index in indices:
            fraction = index / 160
            angle = (fraction - .5) * sweep
            to_join = min(fraction, 1 - fraction) * sweep
            drift = direction * 1.3 * max(0., 1 - to_join / .05)
            ring.append(((radius + drift) * math.cos(angle), (radius + drift) * math.sin(angle)))
    return tuple(ring)


class CornerArcInteriorTests(unittest.TestCase):
    def test_interiors_stop_before_the_corner_and_retain_original_nodes_and_lines(self):
        raw = ribbon()
        analysis = Analysis(((raw,),), preserve_corners=False)
        old = trace(analysis, 1, 1, .65, 0)
        for reverse in (False, True):
            contour = tuple(reversed(raw)) if reverse else raw
            ring = tuple(reversed(old.rings[0])) if reverse else old.rings[0]
            evidence = Analysis(((contour,),), preserve_corners=False)
            baseline = TraceResult((ring,))
            out = recognize(evidence, baseline, 1, 1, .65, circles=False, arcs=True)
            self.assertEqual(out.type_counts, (6, 2, 0, 0))
            original_edges = set(zip(ring, ring[1:] + ring[:1]))
            path, = out.paths
            for curve, following in zip(path, path[1:] + path[:1]):
                self.assertEqual(curve.end, following.start)
                if isinstance(curve, Line):
                    self.assertIn((curve.start, curve.end), original_edges)
                else:
                    self.assertIn(curve.start, ring)
                    self.assertIn(curve.end, ring)
            self.assertIs(recognize(evidence, baseline, 1, 1, .65, False, False), baseline)

    def test_variable_curvature_between_real_corners_is_not_a_circular_run(self):
        analysis = Analysis(((ribbon(),),), preserve_corners=False)
        # Stretching the underlying analytic arcs creates visibly changing
        # curvature. Stable pixel-space radii would report a false positive.
        baseline = trace(analysis, 1.08, 1, .65, 0)
        out = recognize(analysis, baseline, 1.08, 1, .65, False, True)
        self.assertIs(out, baseline)

    def test_secondary_fit_obeys_clearance_to_other_islands(self):
        neighbour = ((40.25, -1), (43, -1), (43, 1), (40.25, 1))
        analysis = Analysis(((ribbon(),), (neighbour,)), preserve_corners=False)
        baseline = trace(analysis, 1, 1, .65, 0)
        out = recognize(analysis, baseline, 1, 1, .65, False, True)
        curves = [p for p in out.paths[0] if isinstance(p, Arc)]
        self.assertEqual(len(curves), 1)
        self.assertAlmostEqual(math.hypot(*curves[0].mid), 24, delta=.2)
        self.assertEqual(tuple(p.start for p in out.paths[1]), neighbour)
