"""Small raster circles and similarly sized logo details must remain distinct."""

import math
import unittest

from InsertTo import image_trace, trace_primitives


def perforated_artwork(rx, ry):
    # A subpixel hole through a light patch. Linear edge coverage yields actual
    # threshold crossings a pixel apart, as on antialiased artwork.
    rgba = bytearray()
    for y in range(32):
        for x in range(32):
            norm = math.hypot((x + .5 - 15) / rx, (y + .5 - 15) / ry)
            coverage = min(1., max(0., (norm - 1) * min(rx, ry) + .5))
            value = round(30 + 180 * coverage)
            rgba.extend((value, value, value, 255))
    raster = image_trace.Raster(32, 32, bytes(rgba), False)
    analysis = image_trace.analyze(raster, 'ink', 120, True)
    outlines = image_trace.trace(analysis, 1, 1, .65, 0)
    return trace_primitives.recognize(analysis, outlines, 1, 1, .65, True, False)


class SmallLogoCirclesTests(unittest.TestCase):
    def test_round_hole_has_curvature_even_at_one_pixel_spacing(self):
        result = perforated_artwork(5.25, 5.25)
        self.assertEqual(len(result.rings), 2)
        circle, = result.paths[1]
        self.assertIsInstance(circle, trace_primitives.Circle)
        self.assertLess(math.dist(circle.center, (15, 15)), .1)
        self.assertAlmostEqual(circle.radius, 5.25, delta=.15)

    def test_oval_counter_of_similar_size_stays_a_polyline(self):
        result = perforated_artwork(5.25, 6.05)
        self.assertEqual(result.type_counts[2], 0)

    def test_small_regular_polygons_preserve_their_short_sides(self):
        for sides in (18, 24, 28):
            with self.subTest(sides=sides):
                vertices = tuple(5.5 * complex(math.cos(i * math.tau / sides),
                                               math.sin(i * math.tau / sides))
                                 for i in range(sides))
                points = tuple(a + (b - a) * j / 3 for a, b in
                               zip(vertices, vertices[1:] + vertices[:1]) for j in range(3))
                band = trace_primitives._circle(points, trace_primitives._bounds(points), 1, .65)
                self.assertIsNone(band)
