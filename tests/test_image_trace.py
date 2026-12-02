"""Black-box checks of the bundled decoder and physical-unit tracing controls."""

import unittest
from pathlib import Path

from InsertTo import image_trace


FIXTURES = Path(__file__).with_name('fixtures')


def signed_area(points):
    neighbors = list(zip(points, points[1:] + points[:1]))
    return sum(x * v - y * u for (x, y), (u, v) in neighbors) / 2


def contains(points, x, y):
    inside = False
    for (px, py), (qx, qy) in zip(points, points[1:] + points[:1]):
        if (py > y) != (qy > y) and x < px + (y - py) * (qx - px) / (qy - py):
            inside = not inside
    return inside


def traced_ink(result, x, y):
    return sum(contains(points, x, y) for points in result.rings) % 2 == 1


class ImageTraceTests(unittest.TestCase):
    def test_white_logo_uses_alpha_preserving_square_corners_and_hole(self):
        image = image_trace.load_image(str(FIXTURES / 'transparent-logo.png'))
        self.assertEqual((image.width, image.height), (40, 36))
        self.assertTrue(image.has_alpha)
        analysis = image_trace.analyze(image, 'alpha', 128, False)
        result = image_trace.trace(analysis, .5, .5, .05, 0)
        self.assertEqual(len(result.rings), 2)
        self.assertEqual(result.curve_count, 8)
        outer, hole = sorted(result.rings, key=lambda p: -abs(signed_area(p)))
        self.assertLess(signed_area(outer) * signed_area(hole), 0)
        self.assertEqual(set(outer), {(5, 4), (35, 4), (35, 30), (5, 30)})
        self.assertEqual(set(hole), {(12, 10), (27, 10), (27, 22), (12, 22)})

    def test_grainy_jpeg_speck_filter_uses_final_square_mm(self):
        image = image_trace.load_image(str(FIXTURES / 'noisy-print.jpg'))
        self.assertEqual((image.width, image.height), (64, 48))
        analysis = image_trace.analyze(image, 'luminance', 128, False)
        small = image_trace.trace(analysis, .5, .25, .01, 0)
        cleaned = image_trace.trace(analysis, .5, .25, .01, .5)
        enlarged = image_trace.trace(analysis, 2, 1, .01, .5)
        self.assertEqual(len(small.rings), 4)
        self.assertEqual(len(cleaned.rings), 1)
        self.assertEqual(len(enlarged.rings), 4)
        self.assertTrue(traced_ink(cleaned, 25.5, 20.5))
        self.assertFalse(traced_ink(cleaned, 3.5, 4.5))

    def test_inverting_jpeg_threshold_reverses_ink_inside_image(self):
        image = image_trace.load_image(str(FIXTURES / 'noisy-print.jpg'))
        analysis = image_trace.analyze(image, 'luminance', 128, True)
        result = image_trace.trace(analysis, 1, 1, .01, 0)
        self.assertFalse(traced_ink(result, 25.5, 20.5))
        self.assertTrue(traced_ink(result, .5, .5))

    def test_tolerance_is_applied_after_sizing_and_can_be_reversed(self):
        side = 60
        pixels = bytearray()
        for y in range(side):
            for x in range(side):
                inside = (x - 30) ** 2 + (y - 30) ** 2 <= 23 ** 2
                pixels.extend((20, 20, 20, 255 if inside else 0))
        image = image_trace.Raster(side, side, bytes(pixels), True)
        analysis = image_trace.analyze(image, 'alpha', 128, False)
        fine = image_trace.trace(analysis, .25, .25, .025, 0)
        smooth = image_trace.trace(analysis, .25, .25, .5, 0)
        restored = image_trace.trace(analysis, 5, 5, .5, 0)
        self.assertGreater(fine.curve_count, smooth.curve_count)
        self.assertEqual(len(smooth.rings), 1)
        self.assertTrue(traced_ink(smooth, 30, 30))
        self.assertEqual(fine.rings, restored.rings)

    def test_threshold_selects_translucent_pixels_or_dark_pixels(self):
        image = image_trace.Raster(3, 1, bytes((240, 240, 240, 20,
                                                20, 20, 20, 140,
                                                75, 75, 75, 240)), True)
        for mode, threshold, invert, expected in (
                ('alpha', 100, False, [False, True, True]),
                ('alpha', 200, False, [False, False, True]),
                # Brightness sees the partly transparent pixels against white.
                ('luminance', 100, False, [False, False, True]),
                ('luminance', 150, False, [False, True, True])):
            with self.subTest(mode=mode, threshold=threshold):
                analysis = image_trace.analyze(image, mode, threshold, invert)
                result = image_trace.trace(analysis, 1, 1, .01, 0)
                self.assertEqual([traced_ink(result, x + .5, .5) for x in range(3)], expected)

    def test_spot_filter_keeps_hole_of_a_retained_logo(self):
        image = image_trace.load_image(str(FIXTURES / 'transparent-logo.png'))
        analysis = image_trace.analyze(image, 'alpha', 128, False)
        result = image_trace.trace(analysis, 1, 1, .05, 200)
        # Its 180 mm² hole belongs to the surrounding 600 mm² printed component.
        self.assertEqual(len(result.rings), 2)
        self.assertTrue(traced_ink(result, 8, 8))
        self.assertFalse(traced_ink(result, 20, 17))

    def test_photo_silhouette_separates_similar_brightness_and_fills_texture(self):
        # The subject is off-center, with a thin protrusion, an enclosed light
        # patch and a detached spot of the same color elsewhere in the scene.
        def pixel(x, y):
            subject = 6 <= x < 20 and 10 <= y < 22 or x == 12 and 4 <= y < 12
            texture = 9 <= x < 16 and 14 <= y < 18
            spot = 30 <= x < 34 and 8 <= y < 12
            if subject and not texture or spot:
                return bytes((128, 104, 85, 255))
            gray = 110 + (x + y) % 8
            return bytes((gray, gray, gray, 255))

        raster = image_trace.Raster(40, 30, b''.join(pixel(x, y) for y in range(30)
                                                     for x in range(40)), False)
        result = image_trace.trace(image_trace.analyze(raster, 'silhouette'), 1, 1, 0, 0)
        self.assertEqual(len(result.rings), 1)
        for point in ((7, 11), (12.5, 5), (11, 16)):
            self.assertTrue(traced_ink(result, *point))
        for point in ((2, 2), (31, 10), (13.5, 5)):
            self.assertFalse(traced_ink(result, *point))

    def test_photo_sensitivity_includes_more_of_subject(self):
        def pixel(x, y):
            gray = 116 if 3 <= x <= 8 and 3 <= y <= 8 else 144
            if 5 <= x <= 6 and 5 <= y <= 6:
                gray = 48
            return bytes((gray, gray, gray, 255))

        raster = image_trace.Raster(12, 12, b''.join(pixel(x, y) for y in range(12)
                                                     for x in range(12)), False)
        outcomes = [image_trace.trace(image_trace.analyze(raster, 'silhouette', cutoff),
                                      1, 1, 0, 0) for cutoff in (0, 255)]
        self.assertFalse(traced_ink(outcomes[0], 4.5, 4.5))
        self.assertTrue(traced_ink(outcomes[1], 4.5, 4.5))
        self.assertTrue(all(traced_ink(result, 5.5, 5.5) for result in outcomes))

    def test_uniform_photo_produces_no_subject(self):
        raster = image_trace.Raster(12, 9, bytes((50, 50, 50, 255)) * 108, False)
        self.assertEqual(image_trace.analyze(raster, 'silhouette').components, ())

    def test_wide_photo_outline_maps_to_original_pixel_coordinates(self):
        row = bytes((255, 255, 255, 255)) * 2048
        center = row[:4 * 160] + bytes((20, 20, 20, 255)) * 800 + row[4 * 960:]
        raster = image_trace.Raster(2048, 24, row * 8 + center * 8 + row * 8, False)
        result = image_trace.trace(image_trace.analyze(raster, 'silhouette'), 1, 1, 0, 0)
        self.assertEqual(set(result.rings[0]), {(160, 8), (960, 8), (960, 16), (160, 16)})

    def test_silhouette_detail_can_smooth_longer_pixel_steps(self):
        # Both adjoining runs exceed one pixel on each step. These artwork
        # corners stay locked for logos but can be simplified on a photo.
        pixels = bytearray()
        for y in range(40):
            for x in range(40):
                inside = 4 <= x < 36 and 4 <= y < 5 + 2 * (x // 2)
                gray = 20 if inside else 240
                pixels.extend((gray, gray, gray, 255))
        raster = image_trace.Raster(40, 40, bytes(pixels), False)
        analysis = image_trace.analyze(raster, 'silhouette')
        fine = image_trace.trace(analysis, 1, 1, .25, 0)
        smooth = image_trace.trace(analysis, 1, 1, 2.5, 0)
        self.assertEqual(len(fine.rings), 1)
        self.assertEqual(len(smooth.rings), 1)
        self.assertGreater(fine.curve_count, smooth.curve_count)
        self.assertEqual(fine, image_trace.trace(analysis, 1, 1, .25, 0))

    def test_picked_tree_uses_local_contrast_and_connected_branch(self):
        # The lower sky matches the picked trunk's brightness. A simple
        # whole-image color threshold would spill into it and the second tree.
        width, height = 120, 90
        pixels = bytearray()
        for y in range(height):
            for x in range(width):
                background = 206 - y // 2
                tree = 61 <= x <= 63 or (y < 36 and abs(x - (44 + y // 2)) <= 1)
                other_tree = 15 <= x <= 18
                gray = background - 24 if tree or other_tree else background
                pixels.extend((gray, gray, gray, 255))
        raster = image_trace.Raster(width, height, bytes(pixels), False)
        result = image_trace.trace(image_trace.analyze(raster, 'silhouette', seed=(62, 36)),
                                   1, 1, 0, 0)
        self.assertTrue(traced_ink(result, 62.5, 65.5))
        self.assertTrue(traced_ink(result, 49.5, 10.5))
        self.assertFalse(traced_ink(result, 16.5, 36.5))
        self.assertFalse(traced_ink(result, 70.5, 84.5))
        other = image_trace.trace(image_trace.analyze(raster, 'silhouette', seed=(16, 36)),
                                  1, 1, 0, 0)
        self.assertTrue(traced_ink(other, 16.5, 36.5))
        self.assertFalse(traced_ink(other, 62.5, 36.5))

    def test_picked_region_keeps_openings_and_respects_selection_range(self):
        pixels = bytearray()
        for y in range(32):
            for x in range(40):
                ring = 5 <= x <= 24 and 4 <= y <= 25 and not (10 <= x < 20 and 10 <= y < 20)
                extension = 25 <= x < 30 and 4 <= y <= 25
                gray = 110 if ring else 129 if extension else 220
                pixels.extend((gray, gray, gray, 255))
        raster = image_trace.Raster(40, 32, bytes(pixels), False)
        for level, includes_extension in ((0, False), (170, True)):
            result = image_trace.trace(
                image_trace.analyze(raster, 'silhouette', level, seed=(8, 8)), 1, 1, 0, 0)
            self.assertTrue(traced_ink(result, 8.5, 8.5))
            self.assertFalse(traced_ink(result, 15.5, 14.5))
            self.assertEqual(traced_ink(result, 27.5, 15.5), includes_extension)

    def test_outside_pick_rejected_and_uniform_image_has_no_distinct_region(self):
        raster = image_trace.Raster(6, 4, bytes((90, 90, 90, 255)) * 24, False)
        for seed in ((-1, 2), (6, 3), (0, 4), (float('nan'), 1)):
            with self.assertRaisesRegex(ValueError, 'inside the image'):
                image_trace.analyze(raster, 'silhouette', seed=seed)
        result = image_trace.analyze(raster, 'silhouette', seed=(2.75, 1.5))
        self.assertEqual(result.components, ())

    def test_artwork_mode_uses_transparency_or_dominant_border_brightness(self):
        for background, expected in ((245, 'dark'), (25, 'light')):
            data = bytearray((background, background, background, 255)) * 100
            for i in range(10):
                data[4 * i:4 * i + 4] = bytes((255 - background,) * 3 + (255,))
            raster = image_trace.Raster(10, 10, bytes(data), False)
            self.assertEqual(image_trace.artwork_mode(raster), expected)
        self.assertEqual(image_trace.artwork_mode(
            image_trace.Raster(1, 1, bytes((0, 0, 0, 0)), True)), 'alpha')

    def test_artwork_sheet_defaults_retain_separate_gradient_marks_and_diagonal_hatching(self):
        width, height = 88, 52
        for inverse in (False, True):
            with self.subTest(inverse=inverse):
                pixels = bytearray()
                for y in range(height):
                    for x in range(width):
                        # A large ring, three diagonals, and small detached
                        # lettering on paper with simulated compression noise.
                        box = 8 <= x < 36 and 8 <= y < 36
                        hole = 14 <= x < 30 and 14 <= y < 30
                        stripe = 48 <= x < 78 and 10 <= y < 30 and (x + y) % 8 < 3
                        caption = 8 <= x < 36 and 40 <= y < 43 and x % 6 < 3
                        ink = (box and not hole) or stripe or caption
                        gold = (155 + x % 55, 142 + x % 51, 104 + x % 44)
                        gray = 34 + (5 * x + 7 * y) % 5
                        rgb = gold if ink else (gray,) * 3
                        pixels.extend((*[255 - v if inverse else v for v in rgb], 255))
                raster = image_trace.Raster(width, height, bytes(pixels), False)
                defaults = image_trace.artwork_defaults(raster)
                self.assertTrue(defaults.is_artwork)
                self.assertEqual(defaults.mode, 'dark' if inverse else 'light')
                cutoff = image_trace.ink_cutoff(defaults.threshold, 50, defaults.mode == 'light')
                self.assertEqual(cutoff, defaults.threshold)
                analysis = image_trace.analyze(raster, 'ink', cutoff, defaults.mode == 'light')
                result = image_trace.trace(analysis, 1, 1, .65, 0)
                for x, y, expected in ((2, 2, False), (10, 12, True), (20, 20, False),
                                       (50, 15, True), (53, 15, False), (13, 41, True),
                                       (16, 41, False)):
                    self.assertEqual(traced_ink(result, x + .5, y + .5), expected)
                self.assertFalse(any((0, 0) in ring for ring in result.rings))

    def test_photo_with_varied_border_uses_photo_default(self):
        width, height = 60, 36
        pixels = bytearray()
        for y in range(height):
            for x in range(width):
                pixels.extend((70 + x, 60 + y, 150 - y, 255))
        self.assertFalse(image_trace.is_artwork(image_trace.Raster(width, height, bytes(pixels), False)))

    def test_ink_slider_monotonic_in_each_polarity(self):
        for base in (33, 99, 185):
            dark = [image_trace.ink_cutoff(base, step, False) for step in range(101)]
            light = [image_trace.ink_cutoff(base, step, True) for step in range(101)]
            self.assertEqual(dark, sorted(dark))
            self.assertEqual(light, list(reversed(dark)))
            self.assertEqual((dark[0], dark[50], dark[-1]), (0, base, 255))

    def test_subpixel_ink_uses_the_antialiased_edge_values(self):
        # The threshold crossing between columns 2 and 3 is near 3.25.
        row = b''.join(bytes((v, v, v, 255)) for v in (30, 30, 50, 150, 210, 210, 30))
        blank = bytes((30, 30, 30, 255)) * 7
        raster = image_trace.Raster(7, 7, blank + row * 5 + blank, False)
        result = image_trace.trace(image_trace.analyze(raster, 'ink', 125, True), 1, 1, 0, 0)
        self.assertEqual(len(result.rings), 1)
        self.assertTrue(any(abs(x - 3.255) < 1e-8 for x, _ in result.rings[0]))
        self.assertTrue(traced_ink(result, 3.4, 3))
        self.assertFalse(traced_ink(result, 3.1, 3))

    def test_single_ink_object_retains_cuts_and_matches_subpixel_whole_sheet_edges(self):
        # The edge of the large L-shaped cut is antialiased as in a compressed
        # logo. A smaller disconnected mark sits inside the enclosing outline.
        pixels = bytearray()
        for y in range(32):
            for x in range(56):
                on_sheet = 3 <= x <= 29 and 3 <= y <= 28
                slit = 8 <= x <= 10 and 8 <= y <= 23 or 8 <= x <= 23 and 21 <= y <= 23
                aperture = 16 <= x <= 23 and 8 <= y <= 15
                island = 19 <= x <= 20 and 11 <= y <= 12
                separate = 37 <= x <= 47 and 9 <= y <= 22
                ink = on_sheet and not (slit or aperture) or island or separate
                level = 170 if ink else 34
                if x == 3 and 3 <= y <= 28:
                    level = 94
                pixels.extend((level, level, level, 255))
        raster = image_trace.Raster(56, 32, bytes(pixels), False)
        all_ink = image_trace.analyze(raster, 'ink', 85, True)
        automatic = image_trace.analyze(raster, 'ink_object', 85, True)
        self.assertIn(automatic.components[0], all_ink.components)
        self.assertEqual(len(automatic.components), 1)
        self.assertEqual(len(automatic.components[0]), 3)
        self.assertEqual(automatic, image_trace.analyze(raster, 'ink_object', 85, True, (5, 5)))
        result = image_trace.trace(automatic, 1, 1, .625, 0)
        self.assertFalse(traced_ink(result, 9.5, 17.5))
        self.assertFalse(traced_ink(result, 16.5, 22.5))
        self.assertTrue(traced_ink(result, 12.5, 16.5))
        self.assertFalse(traced_ink(result, 19.5, 11.5))
        for seed in ((1.5, 1.5), (9.5, 17.5)):
            self.assertEqual(image_trace.analyze(raster, 'ink_object', 85, True, seed).components, ())
        for seed in ((19, 11), (40, 12)):
            picked = image_trace.analyze(raster, 'ink_object', 85, True, seed)
            self.assertEqual(len(picked.components), 1)
            self.assertIn(picked.components[0], all_ink.components)
            self.assertNotEqual(picked, automatic)

    def test_single_ink_object_respects_coverage_and_never_treats_uniform_page_as_object(self):
        row = b''.join(bytes((v, v, v, 255)) for v in (30, 30, 80, 145, 210, 210, 30))
        blank = bytes((30, 30, 30, 255)) * 7
        raster = image_trace.Raster(7, 7, blank + row * 5 + blank, False)
        for cutoff, includes_edge in ((70, True), (110, False)):
            selected = image_trace.analyze(raster, 'ink_object', cutoff, True, (4, 3))
            self.assertEqual(traced_ink(image_trace.trace(selected, 1, 1, 0, 0),
                                        2.5, 3.5), includes_edge)
        self.assertEqual(image_trace.analyze(raster, 'ink_object', 0, True).components, ())
        with self.assertRaisesRegex(ValueError, 'inside the image'):
            image_trace.analyze(raster, 'ink_object', 100, True, (-1, 3))

    def test_picked_transparent_logo_matches_sheet_and_ignores_hole_and_transparent_rgb(self):
        def pixel(x, y):
            ring = (2 <= x < 13 and 2 <= y < 13) and not (4 <= x < 11 and 5 <= y < 10)
            other = 16 <= x < 20 and 6 <= y < 11
            return bytes((255, 255, 255, 255 if ring or other else 0))
        raster = image_trace.Raster(22, 16, b''.join(pixel(x, y) for y in range(16)
                                                     for x in range(22)), True)
        sheet = image_trace.analyze(raster, 'alpha')
        ring = image_trace.analyze(raster, 'alpha_object', 128, False, (3, 5))
        self.assertIn(ring.components[0], sheet.components)
        self.assertEqual(len(ring.components[0]), 2)
        self.assertEqual(image_trace.analyze(raster, 'alpha_object'), ring)
        other = image_trace.analyze(raster, 'alpha_object', 128, False, (17, 7))
        self.assertIn(other.components[0], sheet.components)
        self.assertNotEqual(other, ring)
        for pick in ((5, 6), (0, 0)):
            self.assertEqual(image_trace.analyze(raster, 'alpha_object', 128, False, pick).components, ())
