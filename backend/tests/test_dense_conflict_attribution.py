"""Independent small interval/geometry truth for the read-only attribution tool.

These tests never decode the large archived result and never run a simulation.
Expected durations come from hand-drawn interval intersections, not the tool.
"""
import copy
import math
import unittest
import json
from pathlib import Path
import tempfile

from algorithms.trajectory_conflicts import Config
from experiments.verify_dense_attribution import verify_minimum_evidence,archived_position

from experiments.dense_conflict_attribution import (
    analytic_crossing_minimum,
    audit_event_intervals,
    bin_events,
    compare_events,
    interval_seconds,
    merge_intervals,
    iter_named_objects,
)


def event(identity, pair, start, end):
    return {'id': identity, 'pair': pair, 'start': start, 'end': end}


class DenseAttributionTests(unittest.TestCase):
    def test_closed_union_merges_overlap_and_exact_contact(self):
        self.assertEqual(merge_intervals([(3, 4), (0, 2), (1, 3)]), [(0, 4)])

    def test_positive_gap_is_not_silently_merged_by_tolerance(self):
        intervals = [(0, 1), (1 + 1e-10, 2)]
        self.assertEqual(merge_intervals(intervals), intervals)

    def test_nested_duplicate_intervals_do_not_double_duration(self):
        intervals = [(0, 4), (1, 3), (0, 4), (4, 6)]
        self.assertEqual(merge_intervals(intervals), [(0, 6)])
        self.assertEqual(interval_seconds(intervals), 6)

    def test_point_interval_has_zero_measure_but_remains_observation(self):
        self.assertEqual(merge_intervals([(2, 2)]), [(2, 2)])
        self.assertEqual(interval_seconds([(2, 2)]), 0)

    def test_empty_interval_inputs(self):
        self.assertEqual(merge_intervals([]), [])
        self.assertEqual(interval_seconds([]), 0)

    def test_invalid_interval_values_are_not_safe_zero(self):
        for intervals in ([(-1, 1)], [(2, 1)], [(0, math.nan)], [(0, math.inf)], [(False, 1)]):
            with self.subTest(intervals=intervals):
                with self.assertRaises(ValueError):
                    merge_intervals(intervals)

    def test_union_does_not_mutate_input_order(self):
        intervals = [[4, 6], [0, 3], [2, 5]]
        original = copy.deepcopy(intervals)
        self.assertEqual(interval_seconds(intervals), 6)
        self.assertEqual(intervals, original)

    def test_shifted_disjoint_event_is_new_and_eliminated_same_pair(self):
        before = [event('old', ['A', 'B'], 0, 2)]
        after = [event('shifted', ('B', 'A'), 3, 5)]
        result = compare_events(before, after)
        self.assertEqual(set(result['new_event_ids']), {'shifted'})
        self.assertEqual(set(result['eliminated_event_ids']), {'old'})
        self.assertEqual(result['retained_pair_seconds'], 0)
        self.assertEqual(result['added_pair_seconds'], 2)
        self.assertEqual(result['removed_pair_seconds'], 2)

    def test_overlap_correspondence_is_not_exact_timestamp_identity(self):
        before = [event('old', ['A', 'B'], 0, 4)]
        after = [event('changed', ['B', 'A'], 2, 6)]
        result = compare_events(before, after)
        self.assertEqual(result['new_event_ids'], [])
        self.assertEqual(result['eliminated_event_ids'], [])
        self.assertEqual(result['retained_pair_seconds'], 2)
        self.assertEqual(result['added_pair_seconds'], 2)
        self.assertEqual(result['removed_pair_seconds'], 2)

    def test_touching_closed_events_correspond_but_share_no_duration(self):
        result = compare_events([event('old', ['A', 'B'], 0, 1)],
                                [event('new', ['A', 'B'], 1, 2)])
        self.assertEqual(result['new_event_ids'], [])
        self.assertEqual(result['eliminated_event_ids'], [])
        self.assertEqual(result['retained_pair_seconds'], 0)
        self.assertEqual(result['added_pair_seconds'], 1)
        self.assertEqual(result['removed_pair_seconds'], 1)

    def test_different_pair_at_same_time_is_not_retained(self):
        result = compare_events([event('ab', ['A', 'B'], 0, 1)],
                                [event('ac', ['A', 'C'], 0, 1)])
        self.assertEqual(set(result['new_event_ids']), {'ac'})
        self.assertEqual(set(result['eliminated_event_ids']), {'ab'})
        self.assertEqual(result['retained_pair_seconds'], 0)

    def test_overlap_mass_is_computed_on_union_not_raw_segments(self):
        before = [event('old1', ['A', 'B'], 0, 4), event('old2', ['A', 'B'], 2, 6)]
        after = [event('new', ['B', 'A'], 3, 9)]
        result = compare_events(before, after)
        self.assertEqual(result['retained_pair_seconds'], 3)
        self.assertEqual(result['added_pair_seconds'], 3)
        self.assertEqual(result['removed_pair_seconds'], 3)

    def test_identical_point_event_is_not_falsely_new(self):
        result = compare_events([event('old', ['A', 'B'], 2, 2)],
                                [event('new-id', ['A', 'B'], 2, 2)])
        self.assertEqual(result['new_event_ids'], [])
        self.assertEqual(result['eliminated_event_ids'], [])
        self.assertEqual(result['retained_pair_seconds'], 0)

    def test_empty_comparison_preserves_missing_event_side(self):
        result = compare_events([], [event('only', ['A', 'B'], 2, 5)])
        self.assertEqual(result['new_event_ids'], ['only'])
        self.assertEqual(result['eliminated_event_ids'], [])
        self.assertEqual(result['added_pair_seconds'], 3)
        self.assertEqual(result['removed_pair_seconds'], 0)

    def test_bin_durations_and_onsets_are_different_statistics(self):
        events = [event('ab', ['A', 'B'], 2, 12),
                  event('ac', ['A', 'C'], 8, 9),
                  event('bc', ['B', 'C'], 10, 18)]
        rows = bin_events(events, 0, 20, 10)
        self.assertEqual(len(rows), 2)
        self.assertEqual([r['event_onsets'] for r in rows], [2, 1])
        self.assertEqual([r['active_events'] for r in rows], [2, 2])
        self.assertEqual([r['pair_seconds'] for r in rows], [9, 10])
        self.assertEqual([r['unique_pairs'] for r in rows], [2, 2])
        self.assertEqual([r['peak_active_pairs'] for r in rows], [2, 2])
        self.assertAlmostEqual(rows[0]['mean_active_pairs'], .9)
        self.assertAlmostEqual(rows[1]['mean_active_pairs'], 1)
        self.assertEqual(sum(r['pair_seconds'] for r in rows), 19)

    def test_half_open_bin_onset_boundary_not_double_counted(self):
        rows = bin_events([event('left', ['A', 'B'], 0, 10),
                           event('right', ['A', 'C'], 10, 20)], 0, 20, 10)
        self.assertEqual([r['event_onsets'] for r in rows], [1, 1])
        self.assertEqual([r['active_events'] for r in rows], [1, 1])
        self.assertEqual([r['pair_seconds'] for r in rows], [10, 10])

    def test_point_at_whole_window_end_is_assigned_final_bin(self):
        rows = bin_events([event('boundary', ['A', 'B'], 20, 20)], 0, 20, 10)
        self.assertEqual([r['event_onsets'] for r in rows], [0, 1])
        self.assertEqual(sum(r['pair_seconds'] for r in rows), 0)

    def test_positive_overlap_is_clipped_at_analysis_end(self):
        rows = bin_events([event('long', ['A', 'B'], 5, 25)], 0, 20, 10)
        self.assertEqual([r['pair_seconds'] for r in rows], [5, 10])
        self.assertEqual(sum(r['event_onsets'] for r in rows), 1)

    def test_partial_final_bin_uses_its_actual_width(self):
        rows = bin_events([event('full', ['A', 'B'], 0, 10)], 0, 10, 3)
        self.assertEqual([(r['start'], r['end']) for r in rows], [(0, 3), (3, 6), (6, 9), (9, 10)])
        self.assertEqual([r['pair_seconds'] for r in rows], [3, 3, 3, 1])
        self.assertEqual([r['mean_active_pairs'] for r in rows], [1, 1, 1, 1])

    def test_invalid_time_bins_rejected(self):
        for start, end, width in ((0, 0, 1), (1, 0, 1), (0, 10, 0), (0, 10, -1), (0, 10, math.nan)):
            with self.subTest(values=(start, end, width)):
                with self.assertRaises(ValueError):
                    bin_events([], start, end, width)

    def test_pair_seconds_remain_conserved_across_multiple_widths(self):
        values = [event('a', ['A', 'B'], .5, 4.5), event('b', ['B', 'C'], 2, 9)]
        for width in (1, 2, 3, 10):
            with self.subTest(width=width):
                rows = bin_events(values, 0, 10, width)
                self.assertAlmostEqual(sum(r['pair_seconds'] for r in rows), 11)
                self.assertEqual(sum(r['event_onsets'] for r in rows), 2)

    def test_exact_duplicate_key_is_reported_even_if_ids_differ(self):
        audit = audit_event_intervals([event('first', ['A', 'B'], 1, 2),
                                       event('second', ['B', 'A'], 1, 2)])
        self.assertTrue(audit['duplicate_keys'])

    def test_overlapping_same_pair_neighbors_are_reported(self):
        audit = audit_event_intervals([event('first', ['A', 'B'], 0, 2),
                                       event('second', ['A', 'B'], 1, 3)])
        self.assertTrue(audit['overlapping_neighbors'])

    def test_tiny_positive_gap_is_reported_not_coalesced(self):
        audit = audit_event_intervals([event('first', ['A', 'B'], 0, 1),
                                       event('second', ['A', 'B'], 1 + 1e-10, 2)], epsilon=1e-8)
        self.assertFalse(audit['overlapping_neighbors'])
        self.assertEqual(len(audit['tiny_positive_gaps']), 1)
        self.assertAlmostEqual(audit['minimum_positive_gap_s'], 1e-10, delta=1e-15)

    def test_separate_pairs_do_not_create_false_neighbor_overlap(self):
        audit = audit_event_intervals([event('ab', ['A', 'B'], 1, 4),
                                       event('cd', ['C', 'D'], 1, 4)])
        self.assertFalse(audit['duplicate_keys'])
        self.assertFalse(audit['overlapping_neighbors'])
        self.assertIsNone(audit['minimum_positive_gap_s'])

    def test_analytic_obtuse_crossing_manual_values(self):
        for angle, expected in ((153, 7.778745), (162, 5.213675), (171, 2.615203)):
            with self.subTest(angle=angle):
                self.assertAlmostEqual(analytic_crossing_minimum(15, .8, angle, 2.5), expected, places=5)

    def test_return_lag_triples_known_straight_track_minima(self):
        for angle, expected in ((153, 23.336235), (162, 15.641025), (171, 7.845610)):
            with self.subTest(angle=angle):
                self.assertAlmostEqual(analytic_crossing_minimum(15, .8, angle, 7.5), expected, places=5)

    def test_analytic_lag_sign_is_symmetric(self):
        self.assertAlmostEqual(analytic_crossing_minimum(10, 1, 90, -2), 10 * math.sqrt(2))

    def test_analytic_singular_parallel_equal_speed_is_unassessable(self):
        self.assertIsNone(analytic_crossing_minimum(10, 1, 0, 2))

    def test_analytic_invalid_input_not_assumed_safe(self):
        for args in ((0, .8, 90, 1), (-1, .8, 90, 1),
                     (10, 0, 90, 1), (10, -.8, 90, 1),
                     (10, .8, math.nan, 1), (10, .8, 90, math.inf)):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    analytic_crossing_minimum(*args)

    def test_readonly_inputs_across_aggregation_utilities(self):
        before = [event('a', ['B', 'A'], 0, 3)]
        after = [event('b', ['A', 'B'], 2, 4)]
        frozen = copy.deepcopy((before, after))
        compare_events(before, after)
        bin_events(before, 0, 5, 1)
        audit_event_intervals(before)
        self.assertEqual((before, after), frozen)

    def test_bounded_reader_extracts_individual_pretty_groups(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'source.json'
            path.write_text(json.dumps({'groups':{'BASELINE':{'label':'escaped } and {'},'SPEED_ONLY':{'value':2}},'tail':{}},indent=2),encoding='utf8')
            self.assertEqual(dict(iter_named_objects(path,4,('BASELINE','SPEED_ONLY'))),
                             {'BASELINE':{'label':'escaped } and {'},'SPEED_ONLY':{'value':2}})

    def test_reader_rejects_unsupported_compact_or_missing_object(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'source.json';path.write_text('{"groups":{"BASELINE":{}}}',encoding='utf8')
            with self.assertRaises(ValueError):list(iter_named_objects(path,4,('BASELINE',)))

    def test_reader_rejects_duplicate_keys_not_last_value_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'source.json';path.write_text('{\n  "groups": {\n    "BASELINE": {\n    },\n    "BASELINE": {\n    }\n  }\n}',encoding='utf8')
            with self.assertRaises(ValueError):list(iter_named_objects(path,4,('BASELINE',)))

    def test_reader_rejects_truncated_value(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'source.json';path.write_text('{\n  "groups": {\n    "BASELINE": {\n',encoding='utf8')
            with self.assertRaises(ValueError):list(iter_named_objects(path,4,('BASELINE',)))

    @staticmethod
    def minimum_fixture():
        def side(height):
            return {'enu_m':[0,0,height],'fraction':.5,'brackets':[
                {'chosen_seq':1,'raw_samples':[{'seq':1,'time':0,'position':[0,0,height]}]},
                {'chosen_seq':2,'raw_samples':[{'seq':2,'time':2,'position':[0,0,height]}]}]}
        return {'time':1,'horizontal_m':0,'vertical_m':5,'distance_3d_m':5,'a':side(100),'b':side(105)}

    def test_minimum_coordinates_reconstructed_from_wgs84_raw_brackets(self):
        result=verify_minimum_evidence(self.minimum_fixture(),Config(0,0,10,5,5,200))
        self.assertEqual(result['max_position_error_m'],0)
        self.assertEqual(result['reconstructed_distances']['distance_3d_m'],5)

    def test_minimum_bracket_time_disagreement_not_ignored(self):
        value=self.minimum_fixture();value['a']['fraction']=.8
        with self.assertRaises(ValueError):verify_minimum_evidence(value,Config(0,0,10,5,5,200))

    def test_missing_minimum_coordinate_not_assumed_safe(self):
        value=self.minimum_fixture();value['a']['brackets'][0]['raw_samples'][0]['position']=None
        with self.assertRaises(ValueError):verify_minimum_evidence(value,Config(0,0,10,5,5,200))

    def test_corrupt_minimum_distance_is_rejected(self):
        value=self.minimum_fixture();value['distance_3d_m']=6
        with self.assertRaises(ValueError):verify_minimum_evidence(value,Config(0,0,10,5,5,200))

    def test_minimum_evidence_verifier_is_readonly(self):
        value=self.minimum_fixture();before=copy.deepcopy(value)
        verify_minimum_evidence(value,Config(0,0,10,5,5,200))
        self.assertEqual(value,before)

    def test_archived_position_uses_raw_indices_and_time_fraction(self):
        rows=[{'time':0,'position':[0,0,100]},{'time':2,'position':[0,0,104]}]
        p=archived_position(rows,1,Config(0,0,10,5,5,200))
        self.assertEqual(p['source_array_indices'],[0,1]);self.assertEqual(p['enu_m'],[0,0,102])

    def test_archived_position_rejects_gap_and_extrapolation(self):
        rows=[{'time':0,'position':[0,0,100]},{'time':6,'position':[0,0,100]}]
        for at in (-1,3,7):
            with self.subTest(at=at):
                with self.assertRaises(ValueError):archived_position(rows,at,Config(0,0,10,5,5,200))

    def test_archived_position_does_not_mutate_rows_or_accept_duplicate_time(self):
        rows=[{'time':0,'position':[0,0,100]},{'time':2,'position':[0,0,100]}];before=copy.deepcopy(rows)
        archived_position(rows,1,Config(0,0,10,5,5,200));self.assertEqual(rows,before)
        rows[1]['time']=0
        with self.assertRaises(ValueError):archived_position(rows,0,Config(0,0,10,5,5,200))


if __name__ == '__main__':
    unittest.main()
