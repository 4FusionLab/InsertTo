import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from InsertTo import frame_link as links
from InsertTo import svg_geometry as geo


class LinkUpdates(unittest.TestCase):
    def setUp(self):
        self.app = Mock()
        self.app.activeDocument.creationId = 'test'
        self.listeners = links._Listeners(self.app)
        self.attr = Mock()
        self.attr.name = 'a'
        self.design = Mock()
        self.design.findAttributes.return_value = [self.attr]
        self.target = geo.Placement(4, 5, 6, 7)
        self.change = ({'count': 1}, self.target)

    def test_intermediate_undo_is_not_reapplied_before_frame_changes_again(self):
        with patch.object(links, '_changed', return_value=self.change) as changed:
            with patch.object(links, '_owned_curves', return_value=['owned']):
                self.listeners.history_changed = True
                self.assertEqual(list(self.listeners.changes(self.design)), [])
                self.listeners.history_changed = False
                self.assertEqual(list(self.listeners.changes(self.design)), [])
                changed.return_value = ({'count': 1}, geo.Placement(4, 5, 8, 7))
                self.assertEqual(len(list(self.listeners.changes(self.design))), 1)

    def test_deleted_curve_skips_only_its_own_link(self):
        second = Mock()
        second.name = 'b'
        self.design.findAttributes.return_value = [self.attr, second]
        with patch.object(links, '_changed', return_value=self.change):
            with patch.object(links, '_owned_curves', side_effect=[[], ['spline']]):
                updated = list(self.listeners.changes(self.design))
        self.assertEqual([item[0].name for item in updated], ['b'])

    def test_check_is_coalesced_even_if_fusion_returns_false_after_queueing(self):
        self.app.fireCustomEvent.return_value = False
        for _ in range(3):
            self.listeners.schedule()
        self.app.fireCustomEvent.assert_called_once_with(links._CHECK)

    def test_refresh_updates_existing_curve_and_persists_geometry_pose(self):
        self.attr.value = '{}'
        old = [0, 0, 6, 7, 0]
        record = {'pose': old, 'count': 1}
        curve = Mock()
        with patch.object(links, '_matrix', return_value=object()):
            links._refresh(self.attr, record, self.target, [curve])
        self.assertEqual(curve.replaceGeometry.call_count, 1)
        self.assertEqual(json.loads(self.attr.value)['pose'], [4, 5, 6, 7, 0])

    def test_reference_resolution_avoids_curves_on_another_sketch(self):
        sketch = object()
        other = SimpleNamespace(parentSketch=object())
        self.design.findEntityByToken.return_value = [other]
        with self.assertRaisesRegex(ValueError, 'missing'):
            links._resolve_frame(self.design, sketch, {'curves': ['edge-id'], 'profile': None})

    def test_partial_refresh_restores_only_curves_successfully_replaced(self):
        first, second = Mock(), Mock()
        second.replaceGeometry.return_value = False
        record = {'pose': [0, 0, 4, 5, 0]}
        self.attr.value = json.dumps(record)
        with patch.object(links, '_matrix', return_value=object()):
            with self.assertRaisesRegex(ValueError, 'could not update'):
                links._refresh(self.attr, record, self.target, [first, second])
        first.replaceGeometry.assert_called_with(first.geometry)
        self.assertEqual(first.replaceGeometry.call_count, 2)
        self.assertEqual(json.loads(self.attr.value), record)
