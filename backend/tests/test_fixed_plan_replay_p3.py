import copy
import unittest
from unittest.mock import patch

from algorithms.trajectory_conflicts import digest
from backend.fixed_plan_replay_p3 import evaluate_fixed_plan
from experiments.fixed_plan_p3_fixtures import fixture, NAMES
from experiments.fixed_plan_p2_fixtures import bind
from experiments.fixed_plan_pair_audit import audit_pairs


class FixedPlanP3Tests(unittest.TestCase):
    def run_case(self,name='scale20'):
        p,c,r,l,e=fixture(name);v=evaluate_fixed_plan(p,c,r,l)
        self.assertEqual(v['status'],e['status'],(name,v['reasons']))
        if e.get('reason'):self.assertIn(e['reason'],[x['code'] for x in v['reasons']])
        if 'failure_time' in e:self.assertEqual(v['candidate']['simulation_time'],e['failure_time'])
        return v

    def test_all_manual_truth_cases(self):
        for name in NAMES:
            with self.subTest(name=name):
                v=self.run_case(name);_,_,_,_,e=fixture(name)
                if e.get('witness'):
                    self.assertTrue(any(all(w.get(k)==value for k,value in e['witness'].items())
                        for w in v['candidate']['resource_reference']['violations']))

    def test_twenty_single_missions_all_states(self):
        v=self.run_case('single20');r=v['candidate']
        self.assertEqual((v['fleet_size'],v['task_count']),(20,20))
        self.assertEqual(len(r['order_results']),20)
        self.assertEqual(len(r['trajectories']),20)
        self.assertTrue(r['declared_model_constraints_satisfied'])
        for b in r['energy_balance'].values():
            self.assertAlmostEqual(b['final_percent'],49.4);self.assertAlmostEqual(b['distance_m'],400)

    def test_twenty_forty_complete_not_just_first_batch(self):
        p,c,r,l,e=fixture();v=evaluate_fixed_plan(p,c,r,l)['candidate']
        self.assertEqual(len(v['order_results']),40)
        self.assertEqual(len({o['attempt_id'] for o in v['order_results']}),40)
        self.assertTrue(all(o['state']=='DELIVERED' for o in v['order_results']))
        self.assertEqual(len(v['milestones']),40)
        self.assertEqual(sum(event['kind']=='TURNAROUND_COMPLETE' for event in v['events']),40)
        self.assertEqual(sum(event['kind']=='AIRBORNE' for event in v['events']),40)
        for did in p['task_order']:
            self.assertAlmostEqual(v['energy_balance'][did]['final_percent'],48.8)
            self.assertAlmostEqual(v['energy_balance'][did]['distance_m'],800)
            self.assertAlmostEqual(v['energy_balance'][did]['conservation_error_percentage_points'],0,places=9)
            second=next(row for row in v['energy_checks'] if row['task_id']==f'T{did}2' and row['checkpoint']=='TAKEOFF')
            self.assertAlmostEqual(second['battery_percent'],49.4)

    def test_native_two_to_twenty_boundaries(self):
        p,c,r,l,_=fixture('single20',fleet_size=2)
        v=evaluate_fixed_plan(p,c,r,l)
        self.assertEqual(v['status'],'COMPLETE');self.assertEqual(v['task_count'],2)
        for n in (2,6,19):
            p,c,r,l,_=fixture(fleet_size=n);v=evaluate_fixed_plan(p,c,r,l)
            self.assertEqual(v['status'],'COMPLETE')
            self.assertEqual(len(v['candidate']['order_results']),2*n)
        for n in (1,21):
            p,c,r,l,_=fixture(fleet_size=n);v=evaluate_fixed_plan(p,c,r,l)
            self.assertEqual(v['status'],'UNVERIFIED');self.assertEqual(v['reasons'][0]['code'],'MODEL_UNSUPPORTED')

    def test_independent_nested_enumeration_audits_all_190_pairs(self):
        p,c,r,l,_=fixture();v=evaluate_fixed_plan(p,c,r,l)['candidate']
        a=audit_pairs(v,p['detector_config'],end=280)
        self.assertEqual(a['status'],'PASS');self.assertEqual(a['pair_count'],190)
        self.assertEqual(len({tuple(row['pair']) for row in a['pairs']}),190)
        self.assertTrue(all(row['evaluated'] and row['match'] for row in a['pairs']))
        self.assertEqual(a['expected_pair_seconds'],53200)
        self.assertEqual(a['summed_counters']['known_pair_seconds'],53200)
        self.assertEqual(a['summed_counters']['unknown_pair_seconds'],0)
        self.assertEqual(a['summed_counters']['point_evaluations'],v['conflict_analysis']['stats']['point_evaluations'])

    def test_audit_detects_incorrect_aggregate_even_when_zero_conflicts(self):
        p,c,r,l,_=fixture();v=evaluate_fixed_plan(p,c,r,l)['candidate']
        v['conflict_analysis']['stats']['temporal_cells']-=1
        a=audit_pairs(v,p['detector_config'],end=280)
        self.assertEqual(a['status'],'FAIL');self.assertFalse(a['native_counters_match'])

    def test_four_known_conflicts_and_explicit_clearance(self):
        base=self.run_case('crossing_baseline');clear=self.run_case('crossing_clear')
        self.assertEqual(base['comparison']['candidate_event_count'],4)
        self.assertEqual(clear['comparison']['baseline_event_count'],4)
        self.assertEqual(clear['comparison']['candidate_event_count'],0)
        self.assertEqual(clear['comparison']['eliminated_event_count'],4)
        self.assertEqual(clear['comparison']['new_event_count'],0)
        self.assertTrue(clear['comparison']['resource_comparable'])
        self.assertTrue(clear['candidate']['declared_model_constraints_satisfied'])
        self.assertEqual(clear['comparison']['candidate_unknown_pair_seconds'],0)

    def test_two_third_party_events_full_chain_and_distance_evidence(self):
        v=self.run_case('third_new_conflict');cmp=v['comparison']
        self.assertEqual((cmp['baseline_event_count'],cmp['candidate_event_count'],cmp['new_event_count']),(4,2,2))
        events=v['candidate']['conflict_analysis']['events']
        self.assertEqual({tuple(e['pair']) for e in events},{('A','C')})
        for event,offset in zip(events,(0,120)):
            self.assertAlmostEqual(event['start'],42.4+offset,places=3)
            self.assertAlmostEqual(event['end'],61.6+offset,places=3)
            self.assertAlmostEqual(event['minimum']['horizontal_m'],8,places=2)
            self.assertLess(event['minimum']['vertical_m'],5)
            self.assertGreaterEqual(event['minimum']['distance_3d_m'],event['minimum']['horizontal_m'])
            self.assertTrue(event['minimum']['a']['brackets'][0]['raw_samples'])
        self.assertFalse(v['candidate']['declared_model_constraints_satisfied'])

    def test_nineteen_takeoff_slots_reject_twentieth_atomically(self):
        v=self.run_case('takeoff_capacity');r=v['candidate']
        self.assertEqual(r['reasons'][0]['task_id'],'TT1')
        denied=[row for row in r['resource_ledger'] if row['status']=='DENIED']
        self.assertEqual({row['pool_id'] for row in denied},{'T','PAD'})
        self.assertTrue(all(row['occupied_before']==row['occupied_after'] for row in denied))
        self.assertEqual(sum(a['action']=='takeoff' for a in r['executed_reservations']),19)
        self.assertEqual(r['coverage_status'],'PARTIAL');self.assertIsNone(r['conflict_analysis']);self.assertIsNone(v['comparison'])
        self.assertEqual(audit_pairs(r,fixture()[0]['detector_config'],end=280)['status'],'UNVERIFIED')

    def test_waiting_and_charging_are_finite_pools(self):
        w=self.run_case('waiting_capacity')['candidate']
        self.assertEqual(w['reasons'][0]['task_id'],'TT1')
        c=self.run_case('charge_contention')['candidate']
        self.assertEqual(c['reasons'][0]['task_id'],'TB2')
        self.assertAlmostEqual(c['energy_balance']['A']['final_percent'],25.5)
        self.assertAlmostEqual(c['energy_balance']['B']['final_percent'],25.5)
        self.assertEqual(c['constraint_summary']['station_resources'],'FAIL')
        g=self.run_case('shared_ground')['candidate']
        self.assertTrue(any(w.get('pool_id')=='GROUND' for w in g['resource_reference']['violations']))
        self.assertFalse(any(w.get('pool_id') in ('C','W') for w in g['resource_reference']['violations']))

    def test_shared_pad_and_half_open_release(self):
        self.run_case('landing_pad');r=self.run_case('half_open')['candidate']
        ops=[x for x in r['resource_ledger'] if x['time']==112 and x['pool_id']=='PAD']
        self.assertEqual([(x['operation'],x['drone_id'],x['occupied_before'],x['occupied_after']) for x in ops],
            [('RELEASE','A',1,0),('ACQUIRE','B',0,1)])
        self.assertTrue(r['declared_model_constraints_satisfied'])

    def test_all_charging_energy_and_second_task_readiness(self):
        r=self.run_case('charging')['candidate']
        a=r['energy_balance']['A'];self.assertAlmostEqual(a['charged_percentage_points'],74.5)
        self.assertAlmostEqual(a['final_percent'],99.4)
        self.assertAlmostEqual(a['conservation_error_percentage_points'],0,places=9)
        for did,b in r['energy_balance'].items():
            if did!='A':self.assertAlmostEqual(b['final_percent'],48.8);self.assertEqual(b['charged_percentage_points'],0)
        self.assertEqual(r['milestones']['TA1']['ready_at'],487.5)
        self.assertEqual(r['milestones']['TA2']['task_start'],487.5)
        self.assertEqual(r['milestones']['TA2']['delivered_at'],568.5)
        self.assertEqual(len(r['dependency_checks']),40)

    def test_fixed_successor_rejects_and_explicit_new_candidate_same_plan(self):
        bad=self.run_case('too_early');good=self.run_case('explicit_fix')
        self.assertEqual(bad['plan_fingerprint'],good['plan_fingerprint'])
        self.assertEqual(bad['baseline'],good['baseline'])
        self.assertNotEqual(bad['candidate_fingerprint'],good['candidate_fingerprint'])
        self.assertEqual(bad['candidate']['coverage_status'],'NOT_EXECUTED')
        self.assertEqual(good['candidate']['milestones']['TA2']['task_start'],115)

    def test_low_battery_fatal_stop_and_lateness_not_false_failure_order(self):
        low=self.run_case('low_battery');r=low['candidate']
        self.assertEqual(r['simulation_time'],160);self.assertIsNone(low['comparison'])
        self.assertFalse(any(e['task_id']=='TA2' and e['kind']=='AIRBORNE' for e in r['events']))
        late=self.run_case('deadline')
        self.assertEqual(late['comparison']['on_time_before'],40)
        self.assertEqual(late['comparison']['on_time_after'],39)
        self.assertEqual(sum(o['state']=='DELIVERED' for o in late['candidate']['order_results']),40)

    def test_missing_resource_and_invalid_input_no_evidence_invention(self):
        self.run_case('missing_evidence')
        for kind in ('gap','missing','fault','release','attempt','duplicate_time','teleport','third_task','history','multistation'):
            p,c,r,l,_=fixture()
            if kind=='gap':p['tasks'][0]['motion_knots'].pop(1)
            elif kind=='missing':p['tasks'].pop()
            elif kind=='fault':p['faults']=[{'time':100}]
            elif kind=='release':p['orders'][0]['release_at']=15
            elif kind=='attempt':p['tasks'][-1]['attempt_id']=p['tasks'][0]['attempt_id']
            elif kind=='duplicate_time':p['tasks'][0]['motion_knots'][1]['offset_seconds']=0
            elif kind=='teleport':p['tasks'][0]['motion_knots'][1]['position']=[999,999,100]
            elif kind=='third_task':p['task_order']['A'].append('THIRD')
            elif kind=='history':p['source_kind']='REAL_HISTORY'
            else:r['stations'].append({**copy.deepcopy(r['stations'][0]),'id':'OTHER'})
            p,c,r=bind(p,c,r);v=evaluate_fixed_plan(p,c,r,l)
            self.assertEqual(v['status'],'FAILED' if kind=='release' else 'UNVERIFIED')
            if kind=='release':self.assertEqual(v['reasons'][0]['code'],'ORDER_NOT_RELEASED')

    def test_unknown_pair_time_never_becomes_safe(self):
        v=self.run_case('unknown');r=v['candidate']
        self.assertGreater(r['conflict_analysis']['stats']['unknown_pair_seconds'],0)
        self.assertEqual(r['constraint_summary']['proximity'],'UNVERIFIED')
        self.assertFalse(r['declared_model_constraints_satisfied'])

    def test_budget_aborted_not_truncated_success(self):
        self.run_case('aborted')
        p,c,r,l,_=fixture();l['max_events']=50;v=evaluate_fixed_plan(p,c,r,l)
        self.assertEqual(v['status'],'ABORTED');self.assertIsNone(v['comparison'])
        self.assertFalse(v['candidate']['declared_model_constraints_satisfied'])

    def test_detector_return_after_budget_is_aborted_not_complete(self):
        # Deterministic clock probe only: the REAL detector still runs. No
        # scheduling, resource decision or flight geometry is mocked.
        from backend import fixed_plan_replay_p1 as shared
        real_detect=shared.detect;clock=[0.0]
        def elapsed_after_detection(*args,**kwargs):
            value=real_detect(*args,**kwargs);clock[0]=2.0;return value
        p,c,r,l,_=fixture('scale5');l['wall_seconds']=1
        with patch('time.perf_counter',side_effect=lambda:clock[0]),patch.object(shared,'detect',side_effect=elapsed_after_detection):
            v=evaluate_fixed_plan(p,c,r,l)
        self.assertEqual(v['status'],'ABORTED')
        self.assertEqual(v['baseline']['execution_status'],'ABORTED')
        self.assertIn('POST_EXECUTION_WALL_LIMIT',[e['code'] for e in v['baseline']['reasons']])
        self.assertFalse(v['baseline']['declared_model_constraints_satisfied'])

    def test_twenty_manual_occupations_full_reference_and_energy_table(self):
        r=self.run_case()['candidate']
        self.assertEqual(len(r['executed_reservations']),140)
        for did in r['energy_balance']:
            actual=sorted((a['action'],a['start'],a['end']) for a in r['executed_reservations'] if a['drone_id']==did)
            expected=[('waiting',0,42 if did=='A' else 40),('takeoff',42 if did=='A' else 40,43 if did=='A' else 41),
                ('landing',113 if did=='A' else 111,114 if did=='A' else 112),('waiting',114 if did=='A' else 112,160),
                ('takeoff',160,161),('landing',231,232),('waiting',232,280)]
            self.assertEqual(actual,sorted(expected))
        self.assertEqual(r['executed_resource_reference']['status'],'PASS')
        self.assertEqual(r['resource_reference']['status'],'PASS')
        self.assertEqual(len(r['resource_ledger']),440)

    def test_reordering_and_three_repeats_source_immutable(self):
        p,c,r,l,_=fixture();original=copy.deepcopy((p,c,r));metrics={}
        a=evaluate_fixed_plan(p,c,r,l,measurements=metrics)
        b=evaluate_fixed_plan(p,c,r,l);self.assertEqual(a,b)
        for key in ('drones','tasks','orders','assignments'):p[key].reverse()
        p['task_order']=dict(reversed(list(p['task_order'].items())))
        for claims in r['stations'][0]['action_claims'].values():claims.reverse()
        r['stations'][0]['action_relationships'].reverse()
        permuted=copy.deepcopy((p,c,r));d=evaluate_fixed_plan(p,c,r,l)
        self.assertEqual(a,d);self.assertEqual((p,c,r),permuted)
        self.assertNotEqual(p['tasks'],original[0]['tasks'])
        self.assertGreater(metrics['validation_seconds'],0)
        for label in ('baseline','candidate'):
            self.assertGreater(metrics[label]['event_seconds'],0)
            self.assertGreater(metrics[label]['intended_reference_seconds'],0)
            self.assertGreater(metrics[label]['executed_reference_seconds'],0)
            self.assertGreater(metrics[label]['detector_seconds'],0)

    def test_legacy_all_fixture_protocol_results_unchanged(self):
        from experiments.fixed_plan_p0_fixtures import fixture as f0,NAMES as n0
        from experiments.fixed_plan_p1_fixtures import fixture as f1,NAMES as n1
        from experiments.fixed_plan_p2_fixtures import fixture as f2,NAMES as n2
        from backend.fixed_plan_replay_p2 import evaluate_fixed_plan as old
        count=0
        for factory,names in ((f0,n0),(f1,n1),(f2,n2)):
            for name in names:
                p,c,r,_=factory(name);self.assertEqual(evaluate_fixed_plan(p,c,r),old(p,c,r),name);count+=1
        self.assertEqual(count,51)


if __name__=='__main__':unittest.main()
