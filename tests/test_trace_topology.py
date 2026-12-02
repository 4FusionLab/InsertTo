"""Topology checks against independent pixel and connected-component oracles."""

from itertools import product
import unittest

from InsertTo import image_trace


def raster(rows, mode):
    pixels = bytearray()
    for row in rows:
        for cell in row:
            ink = cell == '#'
            gray = 0 if ink else 255
            alpha = 0 if mode == 'alpha' and not ink else 255
            pixels.extend((gray, gray, gray, alpha))
    return image_trace.Raster(len(rows[0]), len(rows), bytes(pixels), mode == 'alpha')


def islands(rows):
    remaining = {(x, y) for y, row in enumerate(rows) for x, cell in enumerate(row) if cell == '#'}
    count = 0
    while remaining:
        count += 1
        pending = [remaining.pop()]
        while pending:
            x, y = pending.pop()
            neighbors = remaining.intersection(((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)))
            pending.extend(neighbors)
            remaining.difference_update(neighbors)
    return count


def area(ring):
    return sum(x * v - y * u for (x, y), (u, v) in zip(ring, ring[1:] + ring[:1])) / 2


def painted(rings, x, y):
    crossings = 0
    for ring in rings:
        for (u, v), (s, t) in zip(ring, ring[1:] + ring[:1]):
            if (v > y) != (t > y) and u + (y - v) * (s - u) / (t - v) > x:
                crossings += 1
    return crossings % 2 == 1


class TraceTopologyTests(unittest.TestCase):
    def assert_pixels(self, rings, rows):
        actual = tuple(''.join('#' if painted(rings, x + .5, y + .5) else '.'
                               for x in range(len(row))) for y, row in enumerate(rows))
        self.assertEqual(actual, rows)

    def test_all_three_by_three_masks_restore_every_pixel_and_separate_diagonal_islands(self):
        for cells in product('.#', repeat=9):
            rows = tuple(''.join(cells[i:i + 3]) for i in (0, 3, 6))
            for mode in ('alpha', 'ink'):
                with self.subTest(rows=rows, mode=mode):
                    analysis = image_trace.analyze(raster(rows, mode), mode)
                    self.assertEqual(len(analysis.components), islands(rows))
                    result = image_trace.trace(analysis, 1, 1, 0, 0)
                    self.assert_pixels(result.rings, rows)
                    for outer, *holes in analysis.components:
                        self.assertGreater(area(outer), 0)
                        self.assertTrue(all(area(hole) < 0 for hole in holes))
                    for ring in result.rings:
                        self.assertGreaterEqual(len(ring), 3)
                        self.assertEqual(len(set(ring)), len(ring))
                    if mode == 'alpha':
                        self.assertEqual(sum(area(ring) for ring in result.rings), cells.count('#'))

    def test_four_nested_islands_keep_their_own_holes_and_area_cutoff(self):
        rows = tuple(''.join('#' if min(x, y, 12 - x, 12 - y) % 2 == 0 else '.'
                             for x in range(13)) for y in range(13))
        for mode in ('alpha', 'ink'):
            with self.subTest(mode=mode):
                analysis = image_trace.analyze(raster(rows, mode), mode)
                self.assertEqual(sorted(len(group) for group in analysis.components), [1, 2, 2, 2])
                result = image_trace.trace(analysis, 1, 1, 0, 0)
                self.assert_pixels(result.rings, rows)
                # The two inner ink islands have areas below 20; their holes belong to them.
                filtered = image_trace.trace(analysis, 1, 1, 0, 20)
                self.assertEqual(len(filtered.rings), 4)
                self.assertEqual([painted(filtered.rings, x + .5, 6.5) for x in range(7)],
                                 [True, False, True, False, False, False, False])

    def test_one_pixel_slot_stays_open_along_its_length_after_simplification(self):
        rows = ('##.##',) * 4 + ('#####',) * 2
        for mode in ('alpha', 'ink'):
            with self.subTest(mode=mode):
                analysis = image_trace.analyze(raster(rows, mode), mode)
                # A non-square placement must preserve an opening along the shorter axis.
                result = image_trace.trace(analysis, 1, 2, .65, 0)
                self.assertEqual(len(result.rings), 1)
                for y in range(4):
                    self.assertTrue(painted(result.rings, 1.5, y + .5))
                    self.assertFalse(painted(result.rings, 2.5, y + .5))
                    self.assertTrue(painted(result.rings, 3.5, y + .5))
                self.assertTrue(painted(result.rings, 2.5, 4.5))
