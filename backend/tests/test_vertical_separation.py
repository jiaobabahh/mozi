import copy
import math
import unittest
from algorithms.vertical_separation import study
from algorithms.trajectory_conflicts import digest,to_enu
from algorithms.preflight_speed import canonical
from experiments.vertical_fixtures import fixture,seal,seal_source,TRUTH
from experiments.run_speed_adjustment import pair_audit


class VerticalTests(unittest.TestCase):
    def run_case(self,name='clear'):
        p,c,cfg=fixture(name);return study(p,cfg,c)

    def test_original_same_height_crosses_twice(self):
        r=self.run_case();self.assertEqual(len(r['baseline']['analysis']['events']),2)
        self.assertEqual([round(e['minimum']['time'],3) for e in r['baseline']['analysis']['events']],[51,101])

    def test_clearance_includes_complete_climb_and_descent(self):
        r=self.run_case();self.assertEqual(r['trajectory_status'],'TRAJECTORY_ACCEPTABLE')
        self.assertEqual(r['candidate']['analysis']['events'],[]);self.assertEqual(r['candidate']['analysis']['unknown'],[])
        timeline=r['candidate']['timelines']['A'];cost=r['costs'][0]
        self.assertEqual(cost['height_conversion_count'],4)
        self.assertAlmostEqual(cost['vertical_distance_m'],TRUTH['clear']['vertical_distance_m'],places=6)
        for field,target in [('delivered_at','delivered_at'),('station_arrival','return_at'),('ready_at','ready_at')]:
            self.assertAlmostEqual(timeline['milestones'][field]['candidate_time'],TRUTH['clear'][target],places=6)
        self.assertEqual(r['candidate']['height_certificates']['A']['status'],'PASS')

    def test_vertical_separation_matters_at_same_horizontal_witness(self):
        r=self.run_case();w=r['candidate']['horizontal_minimum_witness']
        self.assertLess(w['horizontal_m'],10);self.assertGreater(w['vertical_m'],5)
        self.assertAlmostEqual(w['horizontal_m'],TRUTH['clear']['near_cross_horizontal_ideal_m'],delta=.002)

    def test_no_instantaneous_position_jump_and_declared_vertical_rates(self):
        r=self.run_case();timeline=r['candidate']['timelines']['A']
        for a,b in zip(timeline['points'],timeline['points'][1:]):self.assertLess(a['time'],b['time'])
        phases=timeline['phase_segments']
        for a,b in zip(phases,phases[1:]):
            self.assertEqual(a['end'],b['start']);self.assertEqual(a['end_position'],b['start_position'])
        for edge in phases:
            if edge['kind'] in ('CLIMB','DESCENT'):
                self.assertEqual(edge['start_position'][:2],edge['end_position'][:2])
                self.assertAlmostEqual(abs(edge['end_position'][2]-edge['start_position'][2])/(edge['end']-edge['start']),10,places=7)

    def test_late_climb_rejected_at_real_transition(self):
        r=self.run_case('late_climb');self.assertEqual(r['trajectory_status'],'TRAJECTORY_REJECTED')
        climb=next(e for e in r['candidate']['timelines']['A']['phase_segments'] if e['kind']=='CLIMB')
        self.assertEqual(climb['start'],51);self.assertGreater(climb['end'],51)
        self.assertTrue(any(e['start']<=51<=e['end'] for e in r['candidate']['analysis']['events']))

    def test_new_third_party_conflict_not_missed(self):
        r=self.run_case('third_party');self.assertEqual(r['trajectory_status'],'TRAJECTORY_REJECTED')
        self.assertIn(['A','C'],r['comparison']['new_event_pairs'])

    def test_third_party_can_intercept_during_climb(self):
        r=self.run_case('climb_intercept');self.assertEqual(r['trajectory_status'],'TRAJECTORY_REJECTED')
        climb=next(e for e in r['candidate']['timelines']['A']['phase_segments'] if e['kind']=='CLIMB')
        events=[e for e in r['candidate']['analysis']['events'] if list(e['pair'])==['A','C']]
        self.assertTrue(events);self.assertTrue(any(e['start']<climb['end'] and e['end']>climb['start'] for e in events))
        self.assertFalse(any(list(e['pair'])==['A','C'] for e in r['baseline']['analysis']['events']))

    def test_inadequate_layer_still_near(self):
        r=self.run_case('insufficient');self.assertEqual(r['trajectory_status'],'TRAJECTORY_REJECTED')
        w=r['candidate']['horizontal_minimum_witness'];self.assertLess(w['horizontal_m'],10);self.assertLess(w['vertical_m'],5)

    def test_bounds_and_missing_height(self):
        r=self.run_case('out_of_bounds');self.assertEqual(r['trajectory_status'],'TRAJECTORY_REJECTED')
        self.assertEqual(r['reasons'][0]['code'],'HEIGHT_OUT_OF_RANGE');self.assertIsNone(r['candidate'])
        self.assertEqual(self.run_case('missing_height')['trajectory_status'],'UNVERIFIED')

    def test_continuous_bounds_need_more_than_endpoint_check(self):
        r=self.run_case('uncertified_bounds');self.assertEqual(r['trajectory_status'],'UNVERIFIED')
        cert=r['candidate']['height_certificates']['A'];self.assertEqual(cert['status'],'UNVERIFIED')
        self.assertTrue(cert['uncertified_edges'])
        self.assertTrue(all(n['position'][2]<=140 for n in r['candidate']['timelines']['A']['points']))

    def test_deadline_failure_does_not_become_executed_delivery(self):
        r=self.run_case('deadline');self.assertEqual(r['trajectory_status'],'TRAJECTORY_ACCEPTABLE')
        self.assertEqual(r['assessment_status'],'REJECTED');self.assertEqual(r['costs'][0]['deadline_status'],'FAIL')
        self.assertFalse(r['full_fixed_plan_execution']);self.assertEqual(r['execution_status'],'UNVERIFIED')

    def test_successor_not_shifted_or_invented(self):
        r=self.run_case('dependency');self.assertEqual(r['assessment_status'],'REJECTED')
        dep=r['costs'][0]['dependent_tasks'][0];self.assertEqual(dep['fixed_start_at'],116);self.assertEqual(dep['status'],'FAIL')
        self.assertGreater(r['candidate']['analysis']['stats']['unknown_pair_seconds'],0)

    def test_energy_missing_is_null_not_zero_or_complete(self):
        r=self.run_case('energy_unknown');self.assertEqual(r['trajectory_status'],'TRAJECTORY_ACCEPTABLE')
        for cost in r['costs']:
            self.assertIsNone(cost['energy_change_percentage_points']);self.assertIsNone(cost['wh'])
            self.assertEqual(cost['energy_status'],'UNVERIFIED')
        self.assertEqual(r['assessment_status'],'UNVERIFIED');self.assertEqual(r['execution_status'],'UNVERIFIED')

    def test_missing_vertical_parameters_have_no_fallback(self):
        for name in ('missing_vertical_speed','zero_vertical_speed','missing_bounds'):
            r=self.run_case(name);self.assertEqual(r['trajectory_status'],'UNVERIFIED',name)
            self.assertIsNone(r['candidate']);self.assertIsNotNone(r['baseline'])

    def test_gap_break_speed_and_height_jumps_are_not_interpolated(self):
        for name in ('gap','break','speed_change','height_jump'):
            r=self.run_case(name);self.assertNotEqual(r['trajectory_status'],'TRAJECTORY_ACCEPTABLE',name)
            self.assertIsNone(r['candidate'])

    def test_horizontal_route_and_every_original_node_retained(self):
        p,c,cfg=fixture();r=study(p,cfg,c)
        for m in p['missions']:
            mapping=r['candidate']['timelines'][m['drone_id']]['node_mapping']
            self.assertEqual([n['id'] for n in m['nodes']],[n['node_id'] for n in mapping])
            self.assertEqual([n['position'][:2] for n in m['nodes']],[n['candidate_position'][:2] for n in mapping])

    def test_service_and_projected_resource_durations_unchanged(self):
        r=self.run_case();marks=r['candidate']['timelines']['A']['milestones']
        for end,start in [('pickup_complete','pickup_start'),('delivered_at','dropoff_arrival')]:
            self.assertAlmostEqual(marks[end]['candidate_time']-marks[start]['candidate_time'],30)
        land=r['costs'][0]['projected_resource_windows'][1]
        self.assertNotEqual(land['original'],land['candidate']);self.assertEqual(land['capacity_status'],'UNVERIFIED')

    def test_no_original_conflict_needs_no_layer_claim(self):
        r=self.run_case('already_safe');self.assertFalse(r['intervention_required'])
        self.assertEqual(r['baseline']['analysis']['events'],[])

    def test_readonly_determinism_fingerprints_and_reordering(self):
        p,c,cfg=fixture();before=copy.deepcopy((p,c));m={};a=study(p,cfg,c,measurements=m)
        self.assertEqual(a,study(p,cfg,c));self.assertEqual((p,c),before)
        p['missions'].reverse();self.assertEqual(a,study(p,cfg,c))
        self.assertGreater(m['candidate_detection_seconds'],0)

    def test_wrong_fingerprint_and_assignment_refused(self):
        r=self.run_case('bad_fingerprint');self.assertEqual(r['trajectory_status'],'UNVERIFIED')
        p,c,cfg=fixture();c['plans_by_task']['T-A']['drone_id']='B';seal(c)
        self.assertEqual(study(p,cfg,c)['reasons'][0]['code'],'ASSIGNMENT_MISMATCH')

    def test_anchor_outside_motion_rejected(self):
        p,c,cfg=fixture();c['plans_by_task']['T-A']['flight_sections'][0]['climb_anchor_id']=p['missions'][0]['milestones']['pickup_start'];seal(c)
        self.assertEqual(study(p,cfg,c)['reasons'][0]['code'],'ANCHOR_UNVERIFIED')

    def test_horizon_no_truncation(self):
        r=self.run_case('window');self.assertEqual(r['trajectory_status'],'TRAJECTORY_REJECTED')
        self.assertEqual(r['reasons'][0]['code'],'WINDOW_EXCEEDED')

    def test_budget_no_wider_execution_and_no_huge_sampling(self):
        p,c,cfg=fixture()
        with self.assertRaises(ValueError):study(p,cfg,c,wall_seconds=120)
        r=study(p,cfg,c,wall_seconds=1e-10);self.assertEqual(r['trajectory_status'],'UNVERIFIED')
        c['vertical_model']['sample_seconds']=1e-6;seal(c);r=study(p,cfg,c)
        self.assertEqual(r['reasons'][0]['code'],'POINT_BUDGET')

    def test_twenty_continuous_tracks_all_190_pairs(self):
        p,c,cfg=fixture('twenty');r=study(p,cfg,c);self.assertEqual(r['trajectory_status'],'TRAJECTORY_ACCEPTABLE')
        for name in ('baseline','candidate'):
            a=r[name];audit=pair_audit(a['tracks'],a['analysis'],cfg,start=0,end=200)
            self.assertEqual(audit['status'],'PASS');self.assertEqual(audit['pair_count'],190)
            self.assertEqual(audit['totals']['known_pair_seconds'],38000)
        self.assertFalse(r['full_fixed_plan_execution'])


if __name__=='__main__':unittest.main()
