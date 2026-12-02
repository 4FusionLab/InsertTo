"""Native translation, angle and custom canvas grips share one sketch placement."""

import math
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_dialog import load_dialog


class Coordinates:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def asArray(self):
        return self.x, self.y, self.z

    def distanceTo(self, other):
        return math.dist(self.asArray(), other.asArray())

    def vectorTo(self, other):
        return Coordinates(other.x - self.x, other.y - self.y, other.z - self.z)

    def crossProduct(self, other):
        return Coordinates(self.y * other.z - self.z * other.y, self.z * other.x - self.x * other.z,
                           self.x * other.y - self.y * other.x)


class TransformTests(unittest.TestCase):
    def setUp(self):
        self.module = load_dialog()
        sdk = self.module.adsk.core
        self.enterContext(patch.object(sdk.Point3D, 'create', side_effect=Coordinates))
        self.enterContext(patch.object(sdk.Vector3D, 'create', side_effect=Coordinates))
        self.inputs = Mock()
        self.command_inputs = self.inputs.addGroupCommandInput.return_value.children
        self.command_inputs.addDistanceValueCommandInput.side_effect = lambda id_, *_: Mock(
            id=id_, value=0., isValidExpression=True)
        self.command_inputs.addAngleValueCommandInput.return_value = Mock(
            id='rotateSVG', value=0., isValidExpression=True)
        self.command_inputs.addValueInput.return_value = Mock(id='scaleSVG', value=1., isValidExpression=True)
        self.t = self.module.TransformControls(self.inputs, 'mm')
        self.sketch = Mock()
        self.sketch.assemblyContext = None
        self.design = self.sketch.parentComponent.parentDesign
        self.design.activeOccurrence = None
        # The local sketch X,Y axes point along model Y,Z at an offset origin.
        self.sketch.sketchToModelSpace.side_effect = lambda p: Coordinates(5, 6 + p.x, 7 + p.y)
        self.t.position(self.sketch, (10, 20))

    def test_before_first_preview_no_native_handles_exist(self):
        inputs = Mock()
        controls = self.module.TransformControls(inputs, 'mm')
        controls.hide()
        controls.check_angle_origin()
        self.assertEqual(controls.values(), (0., 0., 0., 1.))
        children = inputs.addGroupCommandInput.return_value.children
        children.addDistanceValueCommandInput.assert_not_called()
        children.addAngleValueCommandInput.assert_not_called()

    def test_hide_disables_native_handles_and_reshow_restores_them(self):
        fields = self.t.fields[:3]
        self.t.hide()
        self.assertTrue(all(not f.isEnabled and not f.isVisible for f in fields))
        self.t.position(self.sketch, (10, 20))
        self.assertTrue(all(f.isEnabled and f.isVisible for f in fields))
        self.assertEqual(self.t.fields[:3], fields)

    def test_positions_use_root_basis_at_nonzero_sketch_pivot(self):
        x, y, angle, _ = self.t.fields
        self.assertIs(self.t.root, self.design.rootComponent)
        self.assertEqual(self.t.plane_basis, ((5, 6, 7), (0, 1, 0), (0, 0, 1), (1, 0, 0)))
        self.assertEqual(x.setManipulator.call_args.args[0].asArray(), (5, 7, 9))
        self.assertEqual(y.setManipulator.call_args.args[0].asArray(), (5, 7, 9))
        self.assertEqual(angle.setManipulator.call_args.args[0].asArray(), (5, 7, 9))
        self.assertEqual(angle.setManipulator.call_args.args[1].asArray(), (0, 1, 0))
        self.assertEqual(angle.setManipulator.call_args.args[2].asArray(), (0, 0, 1))
        self.assertTrue(all(f.isVisible and f.isEnabled for f in (x, y, angle)))

    def test_fusion_resets_first_angle_glyph_to_global_origin(self):
        angle = self.t.fields[2]
        angle.manipulatorOrigin = Coordinates(0, 0, 0)
        angle.setManipulator.reset_mock()
        self.t.check_angle_origin()
        expected = angle.setManipulator.call_args.args[0]
        self.assertEqual(expected.asArray(), (5, 7, 9))
        angle.manipulatorOrigin = expected
        self.t.check_angle_origin()
        self.t.check_angle_origin()
        angle.setManipulator.assert_called_once()

    def test_translating_one_axis_updates_other_handles_and_preserves_input_expression(self):
        x, y, angle, _ = self.t.fields
        x.value = 1.5
        self.assertTrue(self.t.changed('offsetX'))
        self.assertEqual(self.t.values(), (15., 0., 0., 1.))
        x.setManipulator.assert_called_once()  # No reset during its own drag.
        self.assertEqual(y.setManipulator.call_args.args[0].asArray(), (5, 8.5, 9))
        self.assertEqual(angle.setManipulator.call_args.args[0].asArray(), (5, 8.5, 9))
        y.value = -.4
        self.assertTrue(self.t.read_drag())
        self.assertEqual(x.setManipulator.call_args.args[0].asArray(), (5, 7, 8.6))
        self.assertEqual(angle.setManipulator.call_args.args[0].asArray(), (5, 8.5, 8.6))
        self.assertFalse(self.t.read_drag())
        angle.value = math.radians(210)
        self.assertTrue(self.t.changed('rotateSVG'))
        self.assertEqual(self.t.values(), (15., -4., angle.value, 1.))

    def test_scale_field_after_move_preserves_translated_rotation_center(self):
        x, y, angle, scale = self.t.fields
        x.value, y.value, angle.value = 1.5, -.4, .2
        self.assertTrue(self.t.read_drag())
        angle = self.t.fields[2]
        angle.setManipulator.reset_mock()
        scale.value = 2.
        self.assertTrue(self.t.changed('scaleSVG'))
        angle.setManipulator.assert_not_called()
        self.assertEqual(self.t.values(), (15., -4., .2, 2.))
        self.assertFalse(self.t.read_drag())
        scale.value = 0.
        self.assertFalse(self.t.read_drag())
        with self.assertRaisesRegex(ValueError, 'positive scale'):
            self.t.values()

    def test_same_plane_reuses_controls_and_occurrence_basis_survives_scratch_sketch(self):
        x = self.t.fields[0]
        self.t.position(self.sketch, (10, 20))
        x.setManipulator.assert_called_once()
        self.t.hide()
        self.assertFalse(self.t.read_drag())
        self.design.activeOccurrence = SimpleNamespace(component=self.sketch.parentComponent)
        proxy = self.sketch.createForAssemblyContext.return_value
        proxy.sketchToModelSpace.side_effect = lambda p: Coordinates(8 + p.x, 12 + p.y, 14)
        self.t.position(self.sketch, (20, 10))
        self.assertEqual(self.t.plane_basis[0], (8, 12, 14))
        self.assertEqual(x.setManipulator.call_args.args[0].asArray(), (10, 13, 14))
        self.assertEqual(self.command_inputs.addDistanceValueCommandInput.call_count, 2)
        self.command_inputs.addAngleValueCommandInput.assert_called_once()

    def test_invalid_expression_is_not_propagated_to_handles(self):
        self.t.fields[0].isValidExpression = False
        self.assertFalse(self.t.changed('offsetX'))
        with self.assertRaisesRegex(ValueError, 'valid Transform'):
            self.t.values()


class TriadTests(unittest.TestCase):
    def setUp(self):
        module = load_dialog()
        sdk = module.adsk.core
        self.enterContext(patch.object(sdk.Point3D, 'create', side_effect=Coordinates))
        self.enterContext(patch.object(sdk.Vector3D, 'create', side_effect=Coordinates))
        self.enterContext(patch.object(sdk.Matrix3D, 'create', side_effect=self.matrix))
        self.enterContext(patch.object(sdk, 'TriadChanges', SimpleNamespace(TriadChangeXYScale=14)))
        self.t = module.TriadControls(Mock())
        self.t.create_fields()
        self.t.triad.id = 'placementTransform'
        self.t.triad.isValidExpressions = True
        self.t.triad.lastChangeMade = 0
        self.sketch = Mock(assemblyContext=None)
        self.sketch.parentComponent.parentDesign.activeOccurrence = None
        self.sketch.sketchToModelSpace.side_effect = lambda point: Coordinates(5, 6 + point.x, 7 + point.y)

    @staticmethod
    def matrix():
        matrix = Mock()

        def set_basis(*basis):
            matrix.getAsCoordinateSystem.return_value = basis
            return True

        matrix.setWithCoordinateSystem.side_effect = set_basis
        return matrix

    def test_native_control_is_hidden_until_queued_position_is_applied(self):
        triad = self.t.triad
        triad.hideAll.assert_called_once_with()
        self.assertTrue(triad.isXYPlaneTranslationVisible)
        self.assertTrue(triad.isXYPlaneScalingVisible)
        self.assertFalse(triad.isVisible)
        self.assertFalse(triad.isEnabled)
        self.assertTrue(self.t.position(self.sketch, (10, 20)))
        self.assertFalse(triad.isVisible)
        self.assertTrue(self.t.apply_position())
        origin, vx, vy, _ = triad.transform.getAsCoordinateSystem()
        self.assertEqual(origin.asArray(), (5, 7, 9))
        self.assertEqual(vx.asArray(), (0, 1, 0))
        self.assertEqual(vy.asArray(), (0, 0, 1))
        self.assertTrue(triad.isVisible)
        self.assertEqual(self.t.values(), (0, 0, 0, 1))
        self.t.hide()
        self.assertFalse(triad.isVisible)

    def test_native_matrix_motion_preserves_scale_and_can_reanchor(self):
        triad = self.t.triad
        self.t.position(self.sketch, (10, 20))
        self.t.apply_position()
        triad.xYPlaneScaleFactor = 1.5
        triad.lastChangeMade = 14
        self.assertTrue(self.t.changed(triad.id))
        self.assertEqual(self.t.values(), (0, 0, 0, 1.5))

        triad.lastChangeMade = 4
        triad.xYPlaneScaleFactor = 1.
        pose = triad.transform
        pose.setWithCoordinateSystem(Coordinates(5, 8.5, 8.6), Coordinates(0, 0, 1),
                                     Coordinates(0, -1, 0), Coordinates(1, 0, 0))
        self.assertTrue(self.t.changed(triad.id))
        x, y, angle, scale = self.t.values()
        self.assertAlmostEqual(x, 15)
        self.assertAlmostEqual(y, -4)
        self.assertAlmostEqual(angle, math.pi / 2)
        self.assertEqual(scale, 1.5)
        self.assertFalse(self.t.read_drag())

        self.assertTrue(self.t.position(self.sketch, (20, 30)))
        self.assertTrue(self.t.apply_position())
        self.assertEqual(triad.transform.getAsCoordinateSystem()[0].asArray(), (5, 9.5, 9.6))
        self.assertEqual(self.t.values()[3], 1.5)

    def test_new_anchor_discards_the_old_native_pose_before_repositioning(self):
        triad = self.t.triad
        self.t.position(self.sketch, (10, 20))
        self.t.apply_position()
        triad.transform.setWithCoordinateSystem(Coordinates(5, 9, 10), Coordinates(0, 1, 0),
                                               Coordinates(0, 0, 1), Coordinates(1, 0, 0))
        self.assertTrue(self.t.read_drag())
        triad.lastChangeMade = 14
        triad.xYPlaneScaleFactor = 1.5
        self.assertTrue(self.t.read_drag())
        self.t.start_at_anchor()
        self.assertEqual(self.t.values(), (0, 0, 0, 1))
        self.t.position(self.sketch, (40, 60))
        self.t.apply_position()
        self.assertEqual(triad.transform.getAsCoordinateSystem()[0].asArray(), (5, 10, 13))
        self.assertEqual(triad.xYPlaneScaleFactorExpression, '1')

    def test_hidden_scale_handle_does_not_read_an_old_native_scale_event(self):
        triad = self.t.triad
        self.t.position(self.sketch, (10, 20))
        self.t.apply_position()
        self.t.show_scale(False)
        triad.lastChangeMade = 14
        triad.xYPlaneScaleFactor = 3
        self.assertFalse(self.t.read_drag())
        self.assertFalse(triad.isXYPlaneScalingVisible)
        self.t.show_scale(True)
        self.assertTrue(triad.isXYPlaneScalingVisible)
        self.assertEqual(triad.xYPlaneScaleFactorExpression, '1.0')
