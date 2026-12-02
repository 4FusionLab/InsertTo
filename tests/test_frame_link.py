import json
import sys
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


class BulkSketchEdits(unittest.TestCase):
    def setUp(self):
        self.sketch = Mock()
        self.sketch.isComputeDeferred = False
        self.timeline = SimpleNamespace(count=8, markerPosition=6)
        self.sketch.parentComponent.parentDesign.timeline = self.timeline
        self.sketch.timelineObject.index = 2

        def roll(before):
            self.assertFalse(before)
            self.timeline.markerPosition = 3
            return True

        self.sketch.timelineObject.rollTo.side_effect = roll

    def test_many_cached_curves_share_a_single_solve_and_retain_original_geometry(self):
        geometry = Mock(objectType='adsk::core::NurbsCurve3D')
        drawing = SimpleNamespace(width_mm=20, height_mm=30)

        def add(curve):
            self.assertIs(curve, geometry.copy.return_value)
            self.assertEqual(self.timeline.markerPosition, 3)
            self.assertTrue(self.sketch.isComputeDeferred)
            return Mock(entityToken=f'curve-{splines.addByNurbsCurve.call_count}')

        splines = self.sketch.sketchCurves.sketchFixedSplines
        splines.addByNurbsCurve.side_effect = add
        with patch.object(links, '_matrix'), patch.object(links, '_frame_reference', return_value={}), \
                patch.object(links.fusion_import, 'source_curves') as read:
            links.insert(self.sketch, drawing, geo.Placement(1, 2, 20, 30), [], 'fit', 'center',
                         source_curves=[geometry] * 411)
        self.assertEqual(splines.addByNurbsCurve.call_count, 411)
        geometry.transformBy.assert_not_called()
        read.assert_not_called()
        self.sketch.timelineObject.rollTo.assert_called_once_with(False)
        self.assertFalse(self.sketch.isComputeDeferred)
        self.assertEqual(self.timeline.markerPosition, 6)
        index_call, record_call = self.sketch.attributes.add.call_args_list
        self.assertEqual(index_call.args[:2], (links._CURVE_INDEX, record_call.args[1]))
        self.assertEqual(len(json.loads(index_call.args[2])), 411)
        record = json.loads(record_call.args[2])
        self.assertTrue(record['curveIndex'])
        self.assertEqual(record['count'], 411)
        self.assertNotIn('source_curves', record['options'])

    def test_resized_frame_reapplies_stored_axis_factors_and_loads_legacy_links(self):
        drawing = SimpleNamespace(width_mm=20, height_mm=30)
        frame = (0, 0, 80, 60)
        settings = dict(mode='stretch', anchor='top-right', width_factor=.5, height_factor=1.5, scale=2)
        target = geo.placement(drawing, frame, **settings)
        spline = Mock(entityToken='new')
        self.sketch.sketchCurves.sketchFixedSplines.addByNurbsCurve.return_value = spline
        with patch.object(links, '_matrix'), patch.object(links, '_frame_reference', return_value={}):
            links.insert(self.sketch, drawing, target, [], source_curves=[Mock()], **settings)
        attr = SimpleNamespace(parent=self.sketch, value=self.sketch.attributes.add.call_args.args[2])
        with patch.object(links, '_resolve_frame', return_value=(0, 0, 100, 90)):
            record, resized = links._changed(Mock(), attr)
            self.assertEqual((resized.width_mm, resized.height_mm), (100, 270))
            self.assertEqual(resized.pivot, (100, 90))
            del record['options']['width_factor'], record['options']['height_factor']
            attr.value = json.dumps(record)
            _, legacy = links._changed(Mock(), attr)
            self.assertEqual((legacy.width_mm, legacy.height_mm), (200, 180))

    def test_bulk_edit_restores_marker_on_failure(self):
        with self.assertRaisesRegex(ValueError, 'invalid curve'):
            with links._batch_edit(self.sketch):
                self.assertTrue(self.sketch.isComputeDeferred)
                self.assertEqual(self.timeline.markerPosition, 3)
                raise ValueError('invalid curve')
        self.assertFalse(self.sketch.isComputeDeferred)
        self.assertEqual(self.timeline.markerPosition, 6)

    def test_grouped_sketch_uses_normal_solve_and_preserves_marker(self):
        self.sketch.timelineObject.index = -1
        with links._batch_edit(self.sketch):
            self.assertFalse(self.sketch.isComputeDeferred)
        self.sketch.timelineObject.rollTo.assert_not_called()

    def test_roll_disallowed_by_edit_context_keeps_standard_insert_available(self):
        self.sketch.timelineObject.rollTo.side_effect = RuntimeError('Cannot roll while editing')
        with links._batch_edit(self.sketch):
            self.assertFalse(self.sketch.isComputeDeferred)
            self.assertEqual(self.timeline.markerPosition, 6)

    def test_last_sketch_and_direct_design_need_no_timeline_roll(self):
        for timeline in (SimpleNamespace(count=3, markerPosition=3), None):
            self.sketch.parentComponent.parentDesign.timeline = timeline
            with links._batch_edit(self.sketch):
                self.assertTrue(self.sketch.isComputeDeferred)
            self.assertFalse(self.sketch.isComputeDeferred)
        self.sketch.timelineObject.rollTo.assert_not_called()

    def test_nested_bulk_edit_keeps_callers_deferred_state(self):
        self.sketch.isComputeDeferred = True
        with links._batch_edit(self.sketch):
            self.assertTrue(self.sketch.isComputeDeferred)
        self.assertTrue(self.sketch.isComputeDeferred)
        self.sketch.timelineObject.rollTo.assert_not_called()

    def test_large_index_falls_back_to_tags_without_changing_original_format(self):
        drawing = SimpleNamespace(width_mm=20, height_mm=30)
        curve = Mock(entityToken='token-too-long')
        self.sketch.sketchCurves.sketchFixedSplines.addByNurbsCurve.return_value = curve
        with patch.object(links, '_matrix'), patch.object(links, '_frame_reference', return_value={}), \
                patch.object(links, '_MAX_INDEX_CHARS', 2):
            links.insert(self.sketch, drawing, geo.Placement(0, 0, 20, 30), [], 'fit', 'center',
                         source_curves=[Mock()])
        record = self.sketch.attributes.add.call_args
        self.sketch.attributes.add.assert_called_once()
        self.assertNotIn('curveIndex', json.loads(record.args[2]))
        curve.attributes.add.assert_called_once_with(links._CURVES, record.args[1], '1')

    def test_failed_record_removes_index_and_curve(self):
        curve = Mock(entityToken='new')
        index = Mock(isValid=True)
        self.sketch.attributes.add.side_effect = [index, None]
        self.sketch.sketchCurves.sketchFixedSplines.addByNurbsCurve.return_value = curve
        with patch.object(links, '_matrix'), patch.object(links, '_frame_reference', return_value={}), \
                self.assertRaisesRegex(ValueError, 'save the frame link'):
            links.insert(self.sketch, SimpleNamespace(width_mm=20, height_mm=30),
                         geo.Placement(0, 0, 20, 30), [], 'fit', 'center', source_curves=[Mock()])
        index.deleteMe.assert_called_once()
        curve.deleteMe.assert_called_once()
        self.assertFalse(self.sketch.isComputeDeferred)


class CurveOwnership(unittest.TestCase):
    def setUp(self):
        class Collection(list):
            contains = list.__contains__

            def add(self, item):
                self.append(item)
                return True

        core = SimpleNamespace(ObjectCollection=SimpleNamespace(create=Collection))
        self.enterContext(patch.dict(sys.modules, {'adsk': SimpleNamespace(core=core), 'adsk.core': core}))
        self.design = Mock()
        self.attr = Mock()
        self.attr.name = 'link'
        self.index = self.attr.parent.attributes.itemByName.return_value
        self.index.value = '["old-token","other-token"]'
        self.curves = [Mock(objectType='adsk::fusion::SketchFixedSpline', parentSketch=self.attr.parent,
                            isValid=True) for _ in range(2)]
        self.record = dict(count=2, curveIndex=True)

    def test_resolves_index_and_reads_old_format_without_index(self):
        self.design.findEntityByToken.side_effect = [[c] for c in self.curves]
        self.assertEqual(list(links._owned_curves(self.design, self.attr, self.record)), self.curves)
        self.attr.parent.attributes.itemByName.assert_called_once_with(links._CURVE_INDEX, 'link')
        self.design.findAttributes.assert_not_called()
        self.design.findAttributes.return_value = [SimpleNamespace(parent=c) for c in self.curves]
        self.assertEqual(links._owned_curves(self.design, self.attr, dict(count=2)), self.curves)

    def test_deleted_ambiguous_moved_wrong_type_and_alias_tokens_skip_whole_link(self):
        first = self.curves[0]
        for matches in ([], self.curves, [first], [Mock(isValid=False)],
                        [Mock(isValid=True, objectType='adsk::fusion::SketchLine')],
                        [Mock(isValid=True, objectType=first.objectType, parentSketch=Mock())]):
            with self.subTest(matches=matches):
                self.design.findEntityByToken.side_effect = [[first], matches]
                self.assertEqual(links._owned_curves(self.design, self.attr, self.record), [])
        self.index.value = '["old-token"]'
        self.assertEqual(links._owned_curves(self.design, self.attr, self.record), [])
        self.attr.parent.attributes.itemByName.return_value = None
        self.assertEqual(links._owned_curves(self.design, self.attr, self.record), [])
