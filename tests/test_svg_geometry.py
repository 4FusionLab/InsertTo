"""Physical sizes, SVG viewport mapping and sketch frame alignment."""

import io
import math
import re
import unittest
import xml.etree.ElementTree as ET

from InsertTo.svg_geometry import MM_PER_PX, SVG, normalized_svg, placement, read_svg


def document(attributes, content=''):
    source = f'<svg xmlns="{SVG}" {attributes}>{content}</svg>'
    return read_svg(io.BytesIO(source.encode('utf-8')))


class GeometryTests(unittest.TestCase):
    def test_physical_units_and_css_pixels(self):
        for value in ('25.4mm', '2.54cm', '101.6Q', '1in', '72pt', '6pc', '96px', '96'):
            with self.subTest(value=value):
                doc = document(f'width="{value}" height="50mm"')
                self.assertAlmostEqual(doc.width_mm, 25.4)
                self.assertEqual(doc.height_mm, 50)
                self.assertEqual(doc.viewport_transform, (1, 1, 0, 0))

    def test_style_and_missing_dimension(self):
        doc = document('width="1" style="width: 50mm" viewBox="5 -5 100 50"')
        self.assertEqual((doc.width_mm, doc.height_mm), (50, 25))
        doc = document('height="100%" width="100%" viewBox="-20 15 96 48"')
        self.assertAlmostEqual(doc.width_mm, 25.4)
        self.assertAlmostEqual(doc.height_mm, 12.7)

    def test_off_center_viewport_alignment(self):
        doc = document('width="200" height="100" viewBox="-10 20 50 50"')
        self.assertEqual(doc.viewport_transform, (2, 2, 70, -40))
        doc = document('width="200" height="100" viewBox="-10 20 50 50" preserveAspectRatio="none"')
        self.assertEqual(doc.viewport_transform, (4, 2, 40, -40))

    def test_fit_and_stretch(self):
        doc = document('width="50mm" height="20mm"')
        fit = placement(doc, (-10, -5, 90, 75), 'fit')
        self.assertEqual((fit.left_mm, fit.bottom_mm, fit.width_mm, fit.height_mm), (-10, 15, 100, 40))
        stretch = placement(doc, (-10, -5, 90, 75), 'stretch')
        self.assertEqual((stretch.left_mm, stretch.bottom_mm, stretch.width_mm, stretch.height_mm), (-10, -5, 100, 80))

    def test_all_nine_anchors_including_oversize_svg(self):
        doc = document('width="50mm" height="20mm"')
        for row, y in (('top', 20), ('center', 25), ('bottom', 30)):
            for column, x in (('left', 10), ('center', -10), ('right', -30)):
                anchor = 'center' if row == column == 'center' else f'{row}-{column}'
                with self.subTest(anchor=anchor):
                    rect = placement(doc, (10, 30, 20, 40), 'original', anchor)
                    self.assertEqual((rect.width_mm, rect.height_mm), (50, 20))
                    self.assertEqual((rect.left_mm, rect.bottom_mm), (x, y))

    def test_normalization_preserves_margins_and_transforms_during_stretch(self):
        doc = document('width="200px" height="100px" viewBox="-10 20 50 50"',
                       '<g transform="translate(5 8)"><rect x="10%" width="1in" height="2"/></g>')
        target = placement(doc, (17, -34, 17 + 100 * MM_PER_PX, -34 + 200 * MM_PER_PX), 'stretch')
        root = ET.fromstring(normalized_svg(doc, target))
        self.assertEqual(root.get('viewBox'), '0 0 100 200')
        self.assertEqual(root[0].get('transform'), 'matrix(1 0 0 4 35 -80)')
        self.assertEqual(root[0][0][0].get('transform'), 'translate(5 8)')
        rect = root.find(f'.//{{{SVG}}}rect')
        self.assertEqual((rect.get('x'), rect.get('width')), ('5', '96'))
        self.assertEqual(doc.root[0][0].get('x'), '10%')

    def test_rotated_canvas_encloses_all_corners_and_preserves_orientation(self):
        doc = document('width="120" height="80" viewBox="5 -9 120 80"')
        target = placement(doc, (0, 0, 90, 50), 'original')
        for degrees in (30, 90, 155, -65, -130):
            with self.subTest(degrees=degrees):
                angle = math.radians(degrees)
                root = ET.fromstring(normalized_svg(doc, target, rotation=angle))
                a, b, c, d, e, f = map(float, root[0].get('transform')[7:-1].split())
                points = [(a*x+c*y+e, b*x+d*y+f)
                          for x in (5, 125) for y in (-9, 71)]
                xs, ys = zip(*points)
                self.assertAlmostEqual(min(xs), 0)
                self.assertAlmostEqual(min(ys), 0)
                self.assertAlmostEqual(max(xs), float(root.get('width')))
                self.assertAlmostEqual(max(ys), float(root.get('height')))
                # Top edge of the source viewport points up for a positive angle.
                self.assertAlmostEqual(xs[2] - xs[0], 120 * math.cos(angle))
                self.assertAlmostEqual(ys[2] - ys[0], -120 * math.sin(angle))

    def test_stretched_circle_uses_ellipse_and_path_arc_uses_beziers(self):
        doc = document('width="100" height="100"', '<circle cx="50" cy="50" r="50"/>'
                       '<path d="M0 50 A50 50 0 0 1 100 50 A50 50 0 0 1 0 50Z"/>')
        target = placement(doc, (0, 0, 80, 40), 'stretch')
        xml = ET.fromstring(normalized_svg(doc, target))
        ellipse = xml.find(f'.//{{{SVG}}}ellipse')
        self.assertEqual((ellipse.get('rx'), ellipse.get('ry')), ('50', '50'))
        path = xml.find(f'.//{{{SVG}}}path').get('d')
        self.assertNotIn('A', path)
        segments = re.findall(r'C([^CZ]+)', path)
        self.assertEqual(len(segments), 16)
        current = (0, 50)
        samples = []
        for segment in segments:
            x1, y1, x2, y2, x3, y3 = map(float, segment.split())
            for k in range(11):
                t = k / 10
                u = 1 - t
                x = u**3*current[0] + 3*u*u*t*x1 + 3*u*t*t*x2 + t**3*x3
                y = u**3*current[1] + 3*u*u*t*y1 + 3*u*t*t*y2 + t**3*y3
                self.assertAlmostEqual(math.hypot(x - 50, y - 50), 50, delta=5e-6)
                samples.append((x, y))
            current = (x3, y3)
        xs, ys = zip(*samples)
        self.assertEqual((min(xs), max(xs), min(ys), max(ys)), (0, 100, 0, 100))
        original = ET.fromstring(normalized_svg(doc, placement(doc, (0, 0, 80, 40), 'original')))
        self.assertIsNotNone(original.find(f'.//{{{SVG}}}circle'))
        self.assertIn('A', original.find(f'.//{{{SVG}}}path').get('d'))

    def test_relative_compact_arcs_smooth_shorthand_and_degenerate_radii(self):
        doc = document('width="10" height="10"', '<path d="m1,2 2,1h1v2a4,6 30 019-1'
                       's2,1 3,3z M0 0A0 1 0 0 1 1 1 3 2 0 0 1 1 1"/>')
        xml = ET.fromstring(normalized_svg(doc, placement(doc, (0, 0, 50, 20), 'stretch')))
        path = xml.find(f'.//{{{SVG}}}path').get('d')
        self.assertTrue(path.startswith('m1 2 l2 1 h1 v2 C'))
        self.assertIn('13 4 c0 0 2 1 3 3 Z', path)
        self.assertTrue(path.endswith('M0 0 L1 1'))

    def test_rejects_invalid_size_and_frame(self):
        for attrs in ('width="0mm"', 'height="-1px"', 'viewBox="0 0 -1 4"',
                      'viewBox="1,2,3"', 'width="1e309"', 'width="1rem"'):
            with self.subTest(attrs=attrs), self.assertRaises(ValueError):
                document(attrs)
        with self.assertRaises(ValueError):
            placement(document('width="25mm"'), (3, 5, 3, 10))
