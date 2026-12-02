"""Finite arcs protect nearby geometry without blocking the unused half of a circle."""

import math
import unittest

from InsertTo.trace_primitives import _ArcBand


class FiniteArcClearanceTests(unittest.TestCase):
    def test_minor_and_major_arcs_have_complementary_interior_intersections(self):
        quarter = _ArcBand(0j, 0j, 10, 10+0j, 10j, math.pi / 2)
        remainder = _ArcBand(0j, 0j, 10, 10+0j, 10j, -3 * math.pi / 2)
        outside = [(-12+1j, -8+1j)]
        inside = [(6+6j, 9+9j)]
        self.assertTrue(quarter.clear(outside, .1))
        self.assertFalse(remainder.clear(outside, .1))
        self.assertFalse(quarter.clear(inside, .1))
        self.assertTrue(remainder.clear(inside, .1))

    def test_clearance_includes_the_ends_and_tangents_in_both_directions(self):
        for start, end, sweep in [(10+0j, 10j, math.pi / 2), (10j, 10+0j, -math.pi / 2)]:
            arc = _ArcBand(0j, 0j, 10, start, end, sweep)
            self.assertFalse(arc.clear([(9-.05j, 11-.05j)], .1))
            self.assertTrue(arc.clear([(9-.2j, 11-.2j)], .1))
            normal = complex(2**-.5, 2**-.5)
            a, b = normal*(10.08-2j), normal*(10.08+2j)
            self.assertFalse(arc.clear([(a, b)], .1))
            self.assertTrue(arc.clear([(a, b)], .05))

    def test_adjacent_arcs_allow_one_join_and_reject_a_second_crossing(self):
        first = _ArcBand(0j, 0j, 5, 3+4j, -5+0j, -math.pi-math.atan2(4,3))
        center = 6+0j
        outgoing = _ArcBand(center, center, 5, 3+4j, 11+0j, -math.atan2(4,-3))
        crossing = _ArcBand(center, center, 5, 3+4j, 11+0j, math.tau-math.atan2(4,-3))
        self.assertTrue(first.clear_of_arc(outgoing, .1))
        self.assertFalse(first.clear_of_arc(crossing, .1))
