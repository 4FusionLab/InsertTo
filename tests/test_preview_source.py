"""Parity of the direct primitive preview with the SVG page coordinate system."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from InsertTo import preview_source, svg_geometry


class PreviewSourceTests(unittest.TestCase):
    def setUp(self):
        sdk = Mock()
        sdk.core.Point3D.create.side_effect = lambda *xyz: xyz
        sdk.core.Vector3D.create.side_effect = lambda *xyz: xyz
        for factory in ('Line3D.create', 'Circle3D.createByCenter', 'Ellipse3D.create',
                        'NurbsCurve3D.createNonRational'):
            getattr(getattr(sdk.core, factory.split('.')[0]), factory.split('.')[1]).side_effect = (
                lambda *args: args)
        self.enterContext(patch.dict(sys.modules, {'adsk': sdk, 'adsk.core': sdk.core}))
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.svg = Path(directory) / 'drawing.svg'

    def curves(self, content, attributes='width="50mm" height="30mm" viewBox="0 0 50 30"'):
        self.svg.write_text(f'<svg xmlns="{svg_geometry.SVG}" {attributes}>{content}</svg>')
        return preview_source.simple_curves(svg_geometry.read_svg(self.svg))

    def assertPoint(self, actual, expected):
        for a, b in zip(actual, expected, strict=True):
            self.assertAlmostEqual(a, b)

    def test_scales_and_flips_svg_coordinates_once_including_letterbox_and_viewbox_origin(self):
        curves = self.curves('<g id="drawing"><line x1="20" y1="30" x2="60" y2="50"/></g>',
                             'width="80mm" height="60mm" viewBox="20 30 40 20"')
        self.assertEqual(len(curves), 1)
        self.assertPoint(curves[0][0], (0, 5, 0))
        self.assertPoint(curves[0][1], (8, 1, 0))

    def test_polygons_close_and_polylines_stay_open(self):
        curves = self.curves('<rect x="1" y="1" width="10" height="20"/>'
                             '<polygon points="0,0 10,0 10,10 0,0"/>'
                             '<polyline points="0 0, 10 0, 10 10"/>')
        self.assertEqual(len(curves), 4 + 3 + 2)
        self.assertPoint(curves[0][0], curves[3][1])
        self.assertPoint(curves[4][0], curves[6][1])
        self.assertPoint(curves[-1][1], (1, 2, 0))

    def test_circle_radius_and_vertical_ellipse_major_axis_are_in_sketch_cm(self):
        circle, ellipse = self.curves('<circle cx="10" cy="12" r="5"/>'
                                      '<ellipse cx="22" cy="18" rx="3" ry="7"/>')
        self.assertPoint(circle[0], (1, 1.8, 0))
        self.assertAlmostEqual(circle[-1], 0.5)
        self.assertPoint(ellipse[0], (2.2, 1.2, 0))
        self.assertEqual(ellipse[2], (0, 1, 0))
        self.assertAlmostEqual(ellipse[-2], 0.7)
        self.assertAlmostEqual(ellipse[-1], 0.3)

    def test_path_implicit_lines_relative_smooth_controls_and_multiple_subpaths(self):
        curves = self.curves('<path d="m2 3 2 0 h4 v3 c1-1 2-1 3 0 s2 1 3 0 '
                             'q1-2 2 0 t2 0 z M30 20 T35 20"/>')
        self.assertEqual(len(curves), 9)
        for i, end in enumerate(((.4, 2.7, 0), (.8, 2.7, 0), (.8, 2.4, 0))):
            self.assertPoint(curves[i][-1], end)
        cubic, smooth, quadratic, reflected = curves[3:7]
        self.assertEqual(cubic[1:], (3, [0.] * 4 + [1.] * 4, False))
        self.assertEqual(quadratic[1:], (2, [0.] * 3 + [1.] * 3, False))
        self.assertPoint(smooth[0][1], (1.2, 2.3, 0))
        self.assertPoint(reflected[0][1], (1.7, 2.2, 0))
        self.assertPoint(curves[7][-1], (.2, 2.7, 0))
        self.assertPoint(curves[8][0][1], (3, 1, 0))

    def test_malformed_and_unsupported_paths_fall_back_to_native_import(self):
        for data in ('L1 1', 'M0 1 C2', 'M0 0,', 'M0 0,,1 1', 'M0 0 R1 1', 'M0 0 L1e999 2'):
            with self.subTest(data=data):
                self.assertIsNone(self.curves(f'<path d="{data}"/>'))

    def test_defer_whole_file_when_native_svg_semantics_are_needed(self):
        for element in (
            '<g transform="translate(2)"><line x2="8"/></g>', '<g style="display:none"/>',
            '<path d="M0 0A2 2 0 0 1 1 1"/>', '<use href="#other"/>', '<rect rx="1"/>',
            '<line x2="2cm"/>', '<line x2="20%"/>', '<polygon points="1,2,3"/>',
            '<line/>', '<line x2="0.000000001"/>', '<line x2="1" stroke="none"/>', '<o:line xmlns:o="urn:other" x2="1"/>',
            '<circle cx="0" cy="0" r="5"/>', '<svg><rect width="1" height="1"/></svg>',
        ):
            with self.subTest(element=element):
                self.assertIsNone(self.curves('<rect width="1" height="1"/>' + element))
        for attr in ('style="opacity:0"', 'overflow="hidden"', 'preserveAspectRatio="none"'):
            with self.subTest(attr=attr):
                self.assertIsNone(self.curves('<line x2="1"/>', 'viewBox="0 0 5 5" ' + attr))
