"""Hit-tested sketch-plane translation and anchored scaling on different camera projections."""

import math
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from InsertTo.canvas_grips import CanvasGrips
from InsertTo.svg_geometry import placement


def xyz(x, y, z):
    return SimpleNamespace(x=x, y=y, z=z, asArray=lambda: (x, y, z))


class CameraViewport:
    """A fixed camera at z=10 cm, looking down -Z; viewToModel samples the z=0 plane."""
    def __init__(self, mode, perspective):
        self.camera = SimpleNamespace(eye=xyz(0, 0, 10), target=xyz(0, 0, 0), cameraType=mode)
        self.perspective = perspective

    def modelToViewSpace(self, p):
        magnification = 500 / (10 - p.z) if self.perspective else 50
        return SimpleNamespace(x=100 + p.x * magnification, y=100 - p.y * magnification)

    def viewToModelSpace(self, pixel):
        return xyz((pixel.x - 100) / 50, (100 - pixel.y) / 50, 0)


class GripTests(unittest.TestCase):
    def setUp(self):
        sdk = Mock()
        sdk.core.Point3D.create.side_effect = xyz
        sdk.core.MouseButtons.LeftMouseButton = 1
        sdk.core.CameraTypes = SimpleNamespace(OrthographicCameraType=0, PerspectiveCameraType=1)
        self.enterContext(patch.dict(sys.modules, {'adsk': sdk, 'adsk.core': sdk.core,
                                                   'adsk.fusion': sdk.fusion}))
        self.root = Mock()
        self.page = SimpleNamespace(width_mm=20., height_mm=10.)
        c, s = math.cos(.6), math.sin(.6)
        self.basis = ((.2, -.3, 2.), (1., 0., 0.), (0., c, s), (0., -s, c))

    def event(self, viewport, sketch_xy_mm, button=1):
        # Independent projection of a point on the inclined plane, in world cm.
        x, y = sketch_xy_mm
        point = xyz(.2 + x / 10, -.3 + math.cos(.6) * y / 10, 2 + math.sin(.6) * y / 10)
        return SimpleNamespace(button=button, viewportPosition=viewport.modelToViewSpace(point))

    def test_move_by_plane_intersection_from_offset_press(self):
        for mode, perspective in [(0, False), (1, True), (2, False), (2, True)]:
            with self.subTest(camera=(mode, perspective)):
                view = CameraViewport(mode, perspective)
                grips = CanvasGrips(view)
                target = placement(self.page, None, x_mm=5, y_mm=-2, rotation=.3, scale=1.5)
                grips.show(self.root, self.basis, target)
                clicked = self.event(view, (5.5, -2.4))
                self.assertTrue(grips.dragBegin(clicked, (5, -2, .3, 1.5)))
                new = grips.drag(self.event(view, (20.5, 3.6)))
                for a, b in zip(new, (20, 4, .3, 1.5), strict=True):
                    self.assertAlmostEqual(a, b)
                grips.end()
                self.assertIsNone(grips.drag(clicked))

    def test_scale_from_rotated_corner_preserves_translation_angle_and_click_offset(self):
        view = CameraViewport(1, True)
        grips = CanvasGrips(view)
        target = placement(self.page, None, x_mm=-3, y_mm=7, rotation=math.pi/2, scale=2.)
        grips.show(self.root, self.basis, target)
        # Rotating the scaled top-right radius (20,10) by 90° gives (-10,20).
        click = self.event(view, (-13.4, 27.1))
        self.assertTrue(grips.dragBegin(click, (-3, 7, math.pi/2, 2.)))
        self.assertAlmostEqual(grips.drag(click)[3], 2.)
        # Parallel displacement adds half a radius; perpendicular component is ignored.
        dx, dy, angle, scale = grips.drag(self.event(view, (-13.4-5+2, 27.1+10+1)))
        self.assertEqual((dx, dy, angle), (-3, 7, math.pi/2))
        self.assertAlmostEqual(scale, 3.)

    def test_misses_nonleft_clicks_edge_on_view_and_clear(self):
        view = CameraViewport(0, False)
        grips = CanvasGrips(view)
        target = placement(self.page, None)
        grips.show(self.root, self.basis, target)
        group = self.root.customGraphicsGroups.add.return_value
        self.assertEqual(group.addPointSet.call_count, 3)
        grips.show(self.root, self.basis, target)
        self.assertEqual(self.root.customGraphicsGroups.add.call_count, 1)
        start = (0, 0, 0, 1)
        self.assertFalse(grips.dragBegin(self.event(view, (25,25)), start))
        self.assertFalse(grips.dragBegin(self.event(view, (0,0), button=2), start))
        edge_on = ((0,0,0), (0,1,0), (0,0,1), (1,0,0))
        grips.show(self.root, edge_on, target)
        self.assertFalse(grips.dragBegin(SimpleNamespace(viewportPosition=view.modelToViewSpace(
            xyz(0,0,0)), button=1), start))
        grips.clear()
        self.assertIsNone(grips.drag(self.event(view, (0,0))))
        self.assertEqual(group.deleteMe.call_count, 2)

    def test_rotation_keeps_the_pivot_and_tracks_past_half_a_turn(self):
        view = CameraViewport(0, False)
        grips = CanvasGrips(view)
        target = placement(self.page, None, x_mm=9, y_mm=5, free_pivot=(13, 7))
        grips.show(self.root, self.basis, target)
        px, py = target.pivot
        handle = grips._handles[2]
        self.assertTrue(grips.dragBegin(self.event(view, handle), (9, 5, 0, 1)))
        x, y = handle[0] - px, handle[1] - py
        for i in range(1, 4):
            angle = i * math.pi / 2
            c, s = math.cos(angle), math.sin(angle)
            point = (px + c*x - s*y, py + s*x + c*y)
            dx, dy, rotation, scale = grips.drag(self.event(view, point))
            self.assertEqual((dx, dy, scale), (9, 5, 1))
            self.assertAlmostEqual(rotation, angle)
