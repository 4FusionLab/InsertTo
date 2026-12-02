"""Dimensional edits on the source bounds and their behavior on a changing frame."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from InsertTo.dimensions import SizeControls


class SizeTests(unittest.TestCase):
    def setUp(self):
        sdk, self.inputs = Mock(), Mock()
        sdk.core.ValueInput.createByReal.side_effect = float

        def field(id_, _, units, initial):
            return SimpleNamespace(id=id_, value=initial, units=units,
                                   isValidExpression=True, isEnabled=True)

        def button(id_, _, checkbox, folder, initial):
            return SimpleNamespace(id=id_, value=initial, isEnabled=True, resourceFolder=folder)

        self.inputs.addValueInput.side_effect = field
        self.inputs.addBoolValueInput.side_effect = button
        with patch.dict(sys.modules, {'adsk': sdk, 'adsk.core': sdk.core}):
            self.size = SizeControls(self.inputs, 'in')

    def test_native_units_and_untouched_stretch(self):
        s = self.size
        self.assertEqual((s.width.units, s.height.units), ('in', 'in'))
        self.assertTrue(s.link.value)
        self.assertEqual(s.update(80, 60, 2.), (1., 1.))
        self.assertEqual((s.width.value, s.height.value), (8, 6))  # Internal Fusion cm.
        self.assertFalse(s.changed(s.width.id))  # Ignore notifications from a prior sync.
        self.assertEqual(s.update(95, 55, 2.), (1., 1.))

    def test_manual_width_locks_original_aspect_and_follows_frame(self):
        s = self.size
        s.update(80, 60, 2.)
        s.width.value = 10
        self.assertTrue(s.changed(s.width.id))
        self.assertEqual(s.update(80, 60, 2.), (1.25, 50/60))
        self.assertEqual(s.height.value, 5)
        self.assertEqual(s.update(120, 75, 2.), (1.25, 1.))
        self.assertEqual((s.width.value, s.height.value), (15, 7.5))

    def test_unlinked_edits_use_both_factors_and_relink_uses_last_edited_height(self):
        s = self.size
        s.update(80, 60, 2.)
        s.link.value = False
        self.assertTrue(s.changed(s.link.id))
        self.assertTrue(s.link.resourceFolder.endswith('aspect-unlinked'))
        s.width.value = 10
        s.changed(s.width.id)
        self.assertEqual(s.update(80, 60, 2.), (1.25, 1.))
        s.height.value = 3
        s.changed(s.height.id)
        self.assertEqual(s.update(80, 60, 2.), (1.25, .5))
        s.update(120, 90, 2.)
        self.assertEqual((s.width.value, s.height.value), (15, 4.5))
        s.link.value = True
        s.changed(s.link.id)
        self.assertTrue(s.link.resourceFolder.endswith('aspect-linked'))
        self.assertEqual(s.update(120, 90, 2.), (.75, .5))
        self.assertEqual((s.width.value, s.height.value), (9., 4.5))

    def test_zero_axis_is_read_only_and_nonzero_dimension_can_resize(self):
        s = self.size
        self.assertEqual(s.update(0, 40, None), (1., 1.))
        self.assertEqual(s.width.value, 0)
        self.assertFalse(s.width.isEnabled)
        self.assertFalse(s.link.isEnabled)
        s.height.value = 2.
        self.assertTrue(s.changed(s.height.id))
        self.assertEqual(s.update(0, 40, None), (.5, .5))
        self.assertTrue(s.height.isEnabled)

    def test_row_reset_preserves_the_unlinked_height_and_global_reset_restores_both(self):
        s = self.size
        s.link.value = False
        s.changed(s.link.id)
        s.update(80, 60, 2.)
        s.width.value, s.height.value = 12, 4
        s.changed(s.width.id)
        s.changed(s.height.id)
        self.assertTrue(s.changed('resetSvgWidth'))
        self.assertEqual(s.update(80, 60, 2.), (1., 2/3))
        self.assertEqual((s.width.value, s.height.value), (8, 4))
        s.reset()
        self.assertEqual(s.update(80, 60, 2.), (1., 1.))
        self.assertEqual((s.width.value, s.height.value), (8, 6))

    def test_linked_dimension_reset_restores_the_stretch_baseline(self):
        s = self.size
        s.update(80, 60, 2.)
        s.width.value = 10
        s.changed(s.width.id)
        self.assertEqual(s.update(80, 60, 2.), (1.25, 5/6))
        self.assertTrue(s.changed('resetSvgHeight'))
        self.assertEqual(s.update(80, 60, 2.), (1., 1.))

    def test_programmatic_length_writes_do_not_trigger_manual_aspect_edits(self):
        s = self.size
        events = []

        class NotifyingField(SimpleNamespace):
            def __setattr__(self, name, value):
                super().__setattr__(name, value)
                if name == 'value':
                    events.append(s.changed(self.id))

        s.width = NotifyingField(**vars(s.width))
        s.height = NotifyingField(**vars(s.height))
        s._fields = s.width, s.height
        self.assertEqual(s.update(80, 60, 2.), (1., 1.))
        self.assertEqual(events, [False, False])
        self.assertEqual(s.update(90, 50, 2.), (1., 1.))

    def test_invalid_length_is_preserved_and_does_not_change_factors(self):
        s = self.size
        s.update(80, 60, 2.)
        s.height.isValidExpression = False
        s.changed(s.height.id)
        with self.assertRaisesRegex(ValueError, 'positive length'):
            s.update(80, 60, 2.)
        s.height.isValidExpression = True
        s.height.value = 0
        s.changed(s.height.id)
        with self.assertRaisesRegex(ValueError, 'positive length'):
            s.update(80, 60, 2.)
        self.assertEqual(s.height.value, 0)
        s.height.value = 6.
        s.changed(s.height.id)
        self.assertEqual(s.update(80, 60, 2.), (1., 1.))
