"""Opacity-level evidence is optional, local to the original mask ring, and bounded."""
import math
import unittest
from unittest.mock import patch

from InsertTo import image_trace
from InsertTo.trace_primitives import Ellipse, recognize


def rasterize(width, height, ink):
    offsets = (.125, .375, .625, .875)
    data = bytearray()
    for y in range(height):
        for x in range(width):
            cover = sum(ink(x + dx, y + dy) for dx in offsets for dy in offsets)
            # Hidden RGB deliberately varies independently of coverage.
            data.extend((x % 256, (x + 3*y) % 256, y % 256, round(255 * cover / 16)))
    return image_trace.Raster(width, height, bytes(data), True)


def oval(x, y, cx, cy, a, b):
    return ((x - cx) / a) ** 2 + ((y - cy) / b) ** 2 <= 1


def fit(analysis, scale=1, cutoff=0):
    baseline = image_trace.trace(analysis, scale, scale, .65 * scale, cutoff * scale**2)
    result = recognize(analysis, baseline, scale, scale, .65 * scale, False, False, True)
    return baseline, result


class AlphaFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ellipse = rasterize(120, 80, lambda x, y: oval(x, y, 60, 40, 40, 18))
        cls.sheet = rasterize(132, 90, lambda x, y: (oval(x, y, 71, 51, 41, 22)
                              and not oval(x, y, 71, 51, 30, 13)) or oval(x, y, 14, 14, 7, 4))

    def test_rotated_alpha_capsule_has_two_measured_sides_and_two_tangent_arcs(self):
        for degrees in (15, 37):
            angle = math.radians(degrees)
            unit = complex(math.cos(angle), math.sin(angle))

            def inside(x, y):
                p = (complex(x, y) - complex(92.3, 70.2)) * unit.conjugate()
                return max(0, abs(p.real) - 36) ** 2 + p.imag ** 2 <= 23 ** 2

            analysis = image_trace.analyze(rasterize(184, 140, inside), 'alpha')
            baseline = image_trace.trace(analysis, 1, 1, .65, 0)
            result = recognize(analysis, baseline, 1, 1, .65, False, True, False)
            self.assertEqual(result.type_counts, (2, 2, 0, 0), degrees)
            curves = result.paths[0]
            for i, curve in enumerate(curves):
                self.assertEqual(curve.end, curves[(i + 1) % len(curves)].start)
            direction = complex(*curves[0].end) - complex(*curves[0].start)
            self.assertAlmostEqual(abs(direction), 72, delta=.55)
            self.assertLess(abs((direction / abs(direction) / unit).imag), .015)

    def test_curved_sides_are_not_converted_to_two_straights(self):
        def inside(x, y):
            p = (complex(x, y) - complex(92, 70)) * complex(.8, -.6)
            along = abs(p.real)
            if along <= 36:
                return abs(p.imag) <= 23 - 1.5 * math.cos(math.pi * along / 72) ** 2
            return (along - 36) ** 2 + p.imag ** 2 <= 23 ** 2

        analysis = image_trace.analyze(rasterize(184, 140, inside), 'alpha')
        baseline = image_trace.trace(analysis, 1, 1, .65, 0)
        result = recognize(analysis, baseline, 1, 1, .65, False, True, False)
        self.assertNotEqual(result.type_counts, (2, 2, 0, 0))

    def test_isoline_uses_measured_alpha_values_and_is_cached_across_scales(self):
        analysis = image_trace.analyze(self.ellipse, 'alpha')
        ring = analysis.components[0][0]
        with patch.object(image_trace, '_alpha_outline', wraps=image_trace._alpha_outline) as interpolate:
            raw = image_trace.trace(analysis, 1, 1, .65, 0)
            off = recognize(analysis, raw, 1, 1, .65, False, False, False)
            self.assertIs(raw, off)
            interpolate.assert_not_called()
            for scale in (1, .5, 2):
                previous, result = fit(analysis, scale)
                self.assertEqual(result.type_counts, (0, 0, 0, 1))
                self.assertEqual(previous.rings, result.rings)
            interpolate.assert_called_once()
        reference = analysis.ellipse_reference(ring)
        self.assertIsNot(reference, ring)
        self.assertIs(reference, analysis.ellipse_reference(ring))
        # Verify the scalar threshold on every surviving interpolated sample.
        width, data = self.ellipse.width, self.ellipse.rgba
        for x, y in reference:
            if x % 1 == .5:
                col, row = int(x), math.floor(y - .5)
                samples = [data[4*((row + k)*width + col) + 3] for k in (0, 1)]
                t = y - row - .5
            else:
                col, row = math.floor(x - .5), int(y)
                samples = [data[4*(row*width + col + k) + 3] for k in (0, 1)]
                t = x - col - .5
            self.assertAlmostEqual((1-t)*samples[0] + t*samples[1], 127.5, places=8)

    def test_hard_constant_translucent_and_local_noise_do_not_redefine_a_ring(self):
        for opacity, noise in ((255, False), (175, False), (255, True)):
            data = bytearray(self.ellipse.rgba)
            for i in range(3, len(data), 4):
                x = (i // 4) % self.ellipse.width
                value = data[i]
                if not noise or x > 26:
                    data[i] = opacity if value >= 128 else 0
            image = image_trace.Raster(self.ellipse.width, self.ellipse.height, bytes(data), True)
            analysis = image_trace.analyze(image, 'alpha')
            ring = analysis.components[0][0]
            self.assertIs(analysis.ellipse_reference(ring), ring)
            previous, result = fit(analysis)
            self.assertIs(previous, result)

    def test_mask_filter_seed_and_nested_hole_keep_their_own_references(self):
        analysis = image_trace.analyze(self.sheet, 'alpha')
        baseline, result = fit(analysis, cutoff=100)
        self.assertEqual(result.type_counts, (0, 0, 0, 2))
        self.assertEqual(result.rings, baseline.rings)
        for path in result.paths:
            self.assertIsInstance(path[0], Ellipse)
            self.assertAlmostEqual(path[0].center[0], 71, delta=.2)
            self.assertAlmostEqual(path[0].center[1], 51, delta=.2)

        picked = image_trace.analyze(self.sheet, 'alpha_object', 128, False, (71, 32))
        self.assertEqual([len(g) for g in picked.components], [2])
        self.assertEqual(fit(picked)[1].type_counts, (0, 0, 0, 2))
        self.assertEqual(image_trace.analyze(self.sheet, 'alpha_object', 128, False, (71, 51)).components, ())
        inverse = image_trace.analyze(self.ellipse, 'alpha', 128, True)
        outer, hole = inverse.components[0]
        self.assertIs(inverse.ellipse_reference(outer), outer)
        self.assertIsNot(inverse.ellipse_reference(hole), hole)

    def test_coverage_moves_the_level_and_preserves_binary_mask_selection(self):
        output = []
        for threshold in (48, 128, 200):
            analysis = image_trace.analyze(self.ellipse, 'alpha', threshold)
            previous, result = fit(analysis)
            self.assertEqual(result.type_counts, (0, 0, 0, 1))
            self.assertEqual(result.rings, previous.rings)
            shape = result.paths[0][0]
            output.append(math.dist(shape.center, shape.major))
        self.assertGreater(output[0], output[1])
        self.assertGreater(output[1], output[2])

    def test_diagonal_saddle_and_canvas_clipping_decline_subpixel_fit(self):
        source = self.ellipse
        width = source.width
        cells = {(i % width, i // width) for i, a in enumerate(source.rgba[3::4]) if a >= 128}
        touch = next((x, y) for x in range(2, width - 2) for y in range(2, source.height - 2)
                     if (x, y) not in cells and
                     all((x+dx,y+dy) not in cells for dx,dy in ((1,0),(-1,0),(0,1),(0,-1))) and
                     any((x+dx,y+dy) in cells for dx,dy in ((1,1),(-1,1),(-1,-1),(1,-1))))
        data = bytearray(source.rgba)
        data[4*(touch[1]*width + touch[0]) + 3] = 255
        joined = image_trace.analyze(image_trace.Raster(width, source.height, bytes(data), True), 'alpha')
        largest = max((g[0] for g in joined.components), key=len)
        self.assertIs(joined.ellipse_reference(largest), largest)
        clipped = rasterize(96, 72, lambda x, y: oval(x, y, 33, 36, 40, 18))
        cropped = image_trace.analyze(clipped, 'alpha')
        ring = cropped.components[0][0]
        self.assertIs(cropped.ellipse_reference(ring), ring)

    def test_narrow_rim_keeps_both_binary_profiles_when_clearance_is_uncertain(self):
        raster = rasterize(112, 80, lambda x, y: oval(x, y, 56, 40, 40, 18)
                           and not oval(x, y, 56, 40, 38.3, 16.3))
        analysis = image_trace.analyze(raster, 'alpha')
        self.assertEqual([len(g) for g in analysis.components], [2])
        for ring in analysis.components[0]:
            self.assertIsNot(analysis.ellipse_reference(ring), ring)
        previous, result = fit(analysis)
        self.assertIs(previous, result)
