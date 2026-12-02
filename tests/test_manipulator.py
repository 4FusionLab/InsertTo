"""The numeric controls and the canvas handles describe one placement."""

from types import SimpleNamespace
import unittest

from test_dialog import load_dialog


class TransformTests(unittest.TestCase):
    def setUp(self):
        cls = load_dialog().TransformControls
        self.t = cls.__new__(cls)
        self.t._properties = ('xTranslation', 'yTranslation', 'zRotation', 'xYPlaneScaleFactor')
        self.t._last_values = (0., 0., 0., 1.)
        self.t.group = SimpleNamespace(isVisible=True)
        self.t.fields = [SimpleNamespace(id=name, value=v, isValidExpression=True)
                         for name, v in zip(('x', 'y', 'angle', 'factor'), self.t._last_values)]
        self.t.triad = SimpleNamespace(**dict(zip(self.t._properties, self.t._last_values)))
        self.t._updating = False

    def test_drag_updates_fields_once_and_converts_distances_to_mm(self):
        self.t.triad.xTranslation = 1.75
        self.t.triad.yTranslation = -.4
        self.t.triad.xYPlaneScaleFactor = 1.5
        self.assertTrue(self.t.read_drag())
        self.assertEqual(self.t.values(), (17.5, -4., 0., 1.5))
        self.assertFalse(self.t.read_drag())

    def test_numeric_edit_moves_handle_and_preserves_input_until_another_drag(self):
        self.t.fields[2].value = .3
        self.assertTrue(self.t.changed('angle'))
        self.assertEqual(self.t.triad.zRotation, .3)
        self.assertFalse(self.t.read_drag())
        self.t.fields[3].value = 0
        self.assertFalse(self.t.changed('factor'))
        with self.assertRaisesRegex(ValueError, 'positive scale'):
            self.t.values()
