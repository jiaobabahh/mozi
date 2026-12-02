import copy
import json
from pathlib import Path
import unittest

from algorithms.trajectory_conflicts import digest, Config, Sample, detect
from backend.fixed_plan_replay import evaluate_fixed_plan, LIMITS
from experiments.fixed_plan_p0_fixtures import fixture, bind, NAMES
from experiments.resource_reference import check_resources


class FixedPlanReplayTests(unittest.TestCase):
    def run_case(self, name='delay_two', limits=None):
        p,c,r,e=fixture(name)
        value=evaluate_fixed_plan(p,c,r,limits)
        self.assertEqual(value['status'],e['status'],value['reasons'])
        if e.get('reason'):
            self.assertIn(e['reason'],[row['code'] for row in value['reasons']])
        return value

    def test_all_handwritten_statuses(self):
        for name in NAMES:
            with self.subTest(name=name):
                self.run_case(name)

    def test_baseline_resource_valid_but_proximity_not_mistaken_for_safe(self):
        v=self.run_case('baseline')
        for key in ('baseline','candidate'):
            run=v[key]
            self.assertEqual(run['execution_status'],'COMPLETE')
            self.assertEqual(run['resource_reference']['status'],'PASS')
            self.assertEqual(len(run['conflict_analysis']['events']),2)
            self.assertFalse(run['declared_model_constraints_satisfied'])

    def test_delay_two_independent_arithmetic_and_comparability(self):
        v=self.run_case()
        self.assertEqual(v['baseline']['resource_reference']['status'],'PASS')
        self.assertEqual(v['candidate']['resource_reference']['status'],'PASS')
        self.assertEqual(v['comparison']['baseline_event_count'],2)
        self.assertEqual(v['comparison']['candidate_event_count'],0)
        self.assertEqual(v['comparison']['new_event_count'],0)
        self.assertEqual(v['comparison']['unknown_pair_seconds_change'],0)
        self.assertEqual(v['comparison']['candidate_unknown_pair_seconds'],0)
        self.assertTrue(v['comparison']['resource_comparable'])
        self.assertEqual(v['comparison']['total_wait_seconds'],2)
        self.assertTrue(v['candidate']['declared_model_constraints_satisfied'])
        self.assertFalse(v['full_delivery_runtime_resimulation'])
        m=v['candidate']['milestones']['TA']
        self.assertEqual(m,{'task_start':12,'pickup_complete':42,'takeoff_start':42,
            'first_airborne_motion':43,'dropoff_arrival':63,'delivered_at':93,
            'station_arrival':113,'landing_complete':114,'turnaround_complete':115,'ready_at':115})
        self.assertEqual(v['baseline']['milestones']['TA']['delivered_at'],91)
        self.assertEqual(v['candidate']['milestones']['TB']['delivered_at'],91)

    def test_handwritten_full_activity_table_not_copied_from_input(self):
        p,c,r,_=fixture()
        self.assertEqual(r['reservations'],[])
        v=evaluate_fixed_plan(p,c,r)
        actual=sorted((a['drone_id'],a['action'],a['start'],a['end']) for a in v['candidate']['executed_reservations'])
        # Authored from the explicit 30+1+20+30+20+1+1 arithmetic, not _compile.
        expected=sorted([('A','waiting',0,42),('A','takeoff',42,43),('A','landing',113,114),('A','waiting',114,150),
            ('B','waiting',0,40),('B','takeoff',40,41),('B','landing',111,112),('B','waiting',112,150)])
        self.assertEqual(actual,expected)
        self.assertEqual(v['candidate']['executed_resource_reference']['status'],'PASS')
        all_ids={row['id'] for row in v['candidate']['events']}
        self.assertTrue(all(row['event_id'] in all_ids for row in v['candidate']['resource_ledger']))
        self.assertEqual(v['candidate']['unreleased_resources'],[])

    def test_half_open_release_precedes_acquire(self):
        v=self.run_case('half_open')['candidate']
        rows=[r for r in v['resource_ledger'] if r['pool_id']=='PAD' and r['time']==112]
        self.assertEqual([(r['operation'],r['occupied_before'],r['occupied_after']) for r in rows],
                         [('RELEASE',1,0),('ACQUIRE',0,1)])
        self.assertTrue(all(r['status']=='SUCCESS' for r in rows))

    def test_shared_pad_vs_independent_resources(self):
        bad=self.run_case('pad_competition')['candidate']
        self.assertEqual(bad['simulation_time'],111)
        self.assertEqual(bad['resource_reference']['status'],'FAIL')
        witnesses=bad['resource_reference']['violations']
        self.assertTrue(any(w.get('pool_id')=='PAD' and w['start']==111 and w['end']==112 and w['occupied_units']==2 for w in witnesses))
        self.assertTrue(any(r['pool_id']=='PAD' and r['status']=='DENIED' for r in bad['resource_ledger']))
        self.assertEqual(self.run_case('independent_landing')['candidate']['resource_reference']['status'],'PASS')

    def test_atomic_failed_request_does_not_partially_allocate(self):
        bad=self.run_case('takeoff_capacity')['candidate']
        denied=[r for r in bad['resource_ledger'] if r['status']=='DENIED']
        self.assertEqual(len(denied),2)
        self.assertTrue(all(r['occupied_before']==r['occupied_after'] for r in denied))
        self.assertNotIn('TB:takeoff',[r['id'] for r in bad['executed_reservations']])
        self.assertTrue(bad['unreleased_resources'])  # Abort evidence, never invent cleanup releases.

    def test_invalid_baseline_cannot_claim_air_deconfliction_improvement(self):
        p,c,r,_=fixture('takeoff_capacity')
        c['wait_seconds_by_task']['TA']=2
        v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['baseline']['execution_status'],'FAILED')
        self.assertEqual(v['baseline']['resource_reference']['status'],'FAIL')
        self.assertEqual(v['candidate']['execution_status'],'COMPLETE')
        self.assertEqual(v['candidate']['resource_reference']['status'],'PASS')
        self.assertIsNone(v['comparison'])  # Incomplete baseline has no trustworthy full air trajectory.

    def test_charging_sufficient_is_not_takeoff_capacity(self):
        v=self.run_case('charge_not_takeoff')['candidate']
        self.assertTrue(any(r['action']=='charging' and r['status']=='SUCCESS' for r in v['resource_ledger']))
        self.assertFalse(any(w.get('pool_id')=='C' for w in v['resource_reference']['violations']))
        self.assertTrue(any(w.get('pool_id')=='T' for w in v['resource_reference']['violations']))

    def test_waiting_capacity_includes_service_and_postflight(self):
        v=self.run_case('waiting_capacity')['candidate']
        self.assertEqual(v['simulation_time'],0)
        self.assertTrue(any(w.get('pool_id')=='W' for w in v['resource_reference']['violations']))

    def test_late_delivery_keeps_successful_order_and_full_return(self):
        v=self.run_case('late')
        self.assertEqual(v['comparison']['on_time_before'],2)
        self.assertEqual(v['comparison']['on_time_after'],1)
        self.assertEqual(len(v['candidate']['order_results']),2)
        self.assertEqual(sum(r['late_delivered'] for r in v['candidate']['order_results']),1)
        self.assertTrue(all(r['state']=='DELIVERED' for r in v['candidate']['order_results']))
        self.assertEqual(v['candidate']['simulation_time'],150)
        self.assertEqual(v['candidate']['unreleased_resources'],[])

    def test_battery_existing_model_and_no_wh(self):
        v=self.run_case()['candidate']
        for rows in v['trajectories'].values():
            self.assertAlmostEqual(rows[-1]['battery_percent'],49.4)
            self.assertAlmostEqual(rows[-1]['distance_m'],400)
        energy=[r for r in v['energy_checks'] if 'predicted_return_percent' in r]
        self.assertEqual(len(energy),2)
        for row in energy:
            self.assertAlmostEqual(row['flight_drain_percentage_points'],.6)
            self.assertEqual(row['stationary_drain_percentage_points'],0)
        self.assertEqual(len(v['service_checks']),4)
        self.assertTrue(all(r['seconds']==30 for r in v['service_checks']))

    def test_low_battery_no_automatic_charging_or_deliveries(self):
        v=self.run_case('low_battery')['candidate']
        self.assertEqual(v['simulation_time'],42)
        self.assertFalse(any(e['kind']=='AIRBORNE' and e['drone_id']=='A' for e in v['events']))
        self.assertFalse(any(o['state']=='DELIVERED' for o in v['order_results']))
        self.assertFalse(any(e['kind']=='CHARGING_START' for e in v['events']))
        self.assertAlmostEqual(v['reasons'][0]['predicted_return_percent'],24.9)

    def test_declared_charging_full_charge_and_mutually_exclusive_wait(self):
        v=self.run_case('charging')['candidate']
        for rows in v['trajectories'].values():
            self.assertAlmostEqual(rows[-1]['battery_percent'],99.4)
        acts=v['executed_reservations']
        self.assertEqual(len([a for a in acts if a['action']=='charging']),2)
        self.assertFalse(any(a['action']=='waiting' and a['start']<1 for a in acts))
        self.assertEqual(v['executed_resource_reference']['status'],'PASS')

    def test_repeat_equal_and_no_mutation_or_input_aliases(self):
        p,c,r,_=fixture();before=copy.deepcopy((p,c,r))
        one=evaluate_fixed_plan(p,c,r);two=evaluate_fixed_plan(p,c,r)
        self.assertEqual(one,two)
        self.assertEqual((p,c,r),before)
        one['candidate']['frozen_assignments'][0]['drone_id']='MODIFIED_OUTPUT'
        one['candidate']['executed_reservations'][0]['start']=-1
        self.assertEqual((p,c,r),before)

    def test_candidate_assignment_source_trajectory_and_resource_binding(self):
        for field in ('parent_plan_fingerprint','assignment_fingerprint','trajectory_fingerprint','resource_model_fingerprint'):
            p,c,r,_=fixture();c[field]='bad'
            v=evaluate_fixed_plan(p,c,r)
            self.assertEqual(v['status'],'UNVERIFIED')
            self.assertEqual(v['reasons'][0]['code'],'PLAN_BINDING_MISMATCH')
            self.assertIsNone(v['baseline'])

    def test_fixed_assignments_preserved_no_redispatch(self):
        p,c,r,_=fixture();v=evaluate_fixed_plan(p,c,r)
        for key in ('baseline','candidate'):
            self.assertEqual(v[key]['frozen_assignments'],p['assignments'])
            self.assertEqual({(o['order_id'],o['drone_id'],o['attempt_id']) for o in v[key]['order_results']},
                             {('OA','A','ATTA'),('OB','B','ATTB')})
        source=Path('backend/fixed_plan_replay.py').read_text(encoding='utf8')
        self.assertNotIn('from backend.delivery_runtime',source)
        self.assertNotIn('select_candidate(',source)

    def test_missing_resource_capacity_relationship_and_duration(self):
        for field in ('capacity','relationship','duration','charge','time_unit'):
            p,c,r,_=fixture()
            if field=='capacity':r['stations'][0]['pools']['T']=None
            elif field=='relationship':r['stations'][0].pop('action_relationships')
            elif field=='duration':p['tasks'][0].pop('landing_seconds')
            elif field=='charge':p['tasks'][0].pop('charge')
            else:p['window']['unit']=r['window']['unit']='hours'
            bind(p,c,r)
            v=evaluate_fixed_plan(p,c,r)
            self.assertEqual(v['status'],'UNVERIFIED')
            self.assertIsNone(v['candidate'])

    def test_precomputed_expected_reservations_not_accepted_as_execution(self):
        p,c,r,_=fixture();r['reservations']=[{'id':'fake'}];bind(p,c,r)
        v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['reasons'][0]['code'],'MISSING_RESOURCE_EVIDENCE')

    def test_nonempty_chain_and_more_than_two_tasks_rejected(self):
        self.run_case('successor')
        p,c,r,_=fixture();p['tasks'].append(copy.deepcopy(p['tasks'][0]));bind(p,c,r)
        v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['reasons'][0]['code'],'MODEL_UNSUPPORTED')

    def test_fault_dynamic_real_history_and_legacy_wait_semantics_rejected(self):
        for field in ('faults','dynamic_orders','source_kind','wait_anchor'):
            p,c,r,_=fixture()
            if field=='wait_anchor':c[field]='LEGACY_DEPARTED_EQUALS_TAKEOFF'
            elif field=='source_kind':p[field]='REAL_HISTORY'
            else:p[field]=[{'time':12}]
            if field!='wait_anchor':bind(p,c,r)
            v=evaluate_fixed_plan(p,c,r)
            self.assertEqual(v['status'],'UNVERIFIED')
            self.assertIsNone(v['candidate'])

    def test_trajectory_gaps_and_unknown_knots_not_interpolated(self):
        for kind in ('missing','time','position','fault'):
            p,c,r,_=fixture();knots=p['tasks'][0]['motion_knots']
            if kind=='missing':knots.pop(1)
            elif kind=='time':knots[1]['offset_seconds']=100
            elif kind=='position':knots[1]['position']=None
            else:knots[1]['faulted']=True
            bind(p,c,r);v=evaluate_fixed_plan(p,c,r)
            self.assertEqual(v['status'],'UNVERIFIED')
            self.assertIsNone(v['candidate'])

    def test_original_knots_all_present_and_detector_recomputation_equal(self):
        p,c,r,_=fixture();v=evaluate_fixed_plan(p,c,r)['candidate']
        for task in p['tasks']:
            rows=v['trajectories'][task['drone_id']]
            air=v['milestones'][task['id']]['first_airborne_motion']
            for knot in task['motion_knots']:
                row=next(row for row in rows if row['time']==air+knot['offset_seconds'])
                for a,b in zip(row['position'],knot['position']):self.assertAlmostEqual(a,b)
        tracks={did:[Sample(row['time'],i+1,tuple(row['position']),'P0_KINEMATIC_CONTINUOUS','SYNTHETIC_REPLAY',
            row['order_id'],row['attempt_id'],battery_percent=row['battery_percent']) for i,row in enumerate(rows)]
            for did,rows in v['trajectories'].items()}
        self.assertEqual(detect(tracks,Config(**p['detector_config']),start=0,end=150,prefilter=False),v['conflict_analysis'])

    def test_budget_abort_and_no_silent_window_extension(self):
        for limits in ({**LIMITS,'max_events':5},{**LIMITS,'max_output_points':3},
                       {**LIMITS,'max_sim_seconds':10}):
            p,c,r,_=fixture();self.assertEqual(evaluate_fixed_plan(p,c,r,limits)['status'],'ABORTED')
        p,c,r,_=fixture();p['window']['end']=r['window']['end']=112;bind(p,c,r)
        v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['status'],'ABORTED')
        self.assertEqual(v['reasons'][0]['code'],'TIME_LIMIT')

    def test_invalid_inputs_and_payload_failure(self):
        for value in (None,[],{},'bad'):
            self.assertEqual(evaluate_fixed_plan(value,{}, {})['status'],'UNVERIFIED')
        p,c,r,_=fixture();p['orders'][0]['weight_kg']=3;bind(p,c,r)
        self.assertEqual(evaluate_fixed_plan(p,c,r)['reasons'][0]['code'],'PAYLOAD_EXCEEDED')
        p,c,r,_=fixture();c['wait_seconds_by_task']['TA']=-1
        self.assertEqual(evaluate_fixed_plan(p,c,r)['status'],'UNVERIFIED')

    def test_detector_unknown_is_not_promoted_to_safe(self):
        p,c,r,_=fixture()
        # A guard with zero slack at 10m/s rejects some ENU edges: the existing
        # local-planar speed and height-100m WGS84 chord are not identical metrics.
        p['detector_config']['max_speed_mps']=10
        bind(p,c,r)
        v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['status'],'UNVERIFIED')
        self.assertEqual(v['reasons'][0]['code'],'TRAJECTORY_UNKNOWN')
        self.assertGreater(v['candidate']['conflict_analysis']['stats']['unknown_pair_seconds'],0)
        self.assertFalse(v['candidate']['declared_model_constraints_satisfied'])

    def test_multi_station_and_hidden_task_fields_explicitly_unsupported(self):
        p,c,r,_=fixture()
        other=copy.deepcopy(r['stations'][0]);other['id']='OTHER'
        r['stations'].append(other);bind(p,c,r)
        v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['reasons'][0]['code'],'MODEL_UNSUPPORTED')
        p,c,r,_=fixture();p['tasks'][0]['subsequent_jobs']=[{'id':'HIDDEN'}];bind(p,c,r)
        v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['reasons'][0]['code'],'MODEL_UNSUPPORTED')

    def test_task26_truth_stays_independent_and_legacy_unverified(self):
        fixtures=json.loads(Path('experiments/resource_constraint_fixtures.json').read_text(encoding='utf8'))
        # All independent task26 tables still pass their own handwritten oracle.
        for row in fixtures['cases']:
            self.assertEqual(check_resources(row['document'])['status'],row['expected_status'])
        from experiments.feasibility_cost_study import fixture as old_fixture
        from backend.deconfliction_feasibility import evaluate
        proposal,tr,config,ctx,end=old_fixture('all_existing_checks_pass')
        old=evaluate(proposal,tr,config,ctx,start=0,end=end,scenario_id='old',seed=42,input_version='synthetic-cost-v1')
        self.assertEqual(old['status'],'UNVERIFIED')
        self.assertFalse(old['full_resimulation'])


if __name__=='__main__':
    unittest.main()
