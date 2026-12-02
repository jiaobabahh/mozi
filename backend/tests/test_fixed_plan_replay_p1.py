import copy
import unittest

from algorithms.trajectory_conflicts import Config, Sample, detect, digest
from backend.fixed_plan_replay import evaluate_fixed_plan as execute_p0, LIMITS
from backend.fixed_plan_replay_p1 import evaluate_fixed_plan
from experiments.fixed_plan_p0_fixtures import fixture as p0_fixture, bind
from experiments.fixed_plan_p1_fixtures import fixture, NAMES


class FixedPlanP1Tests(unittest.TestCase):
    def run_case(self,name='chain'):
        p,c,r,e=fixture(name);v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['status'],e['status'],(name,v['reasons']))
        if e.get('reason'):self.assertIn(e['reason'],[row['code'] for row in v['reasons']])
        return v

    def test_all_handwritten_cases(self):
        for name in NAMES:
            with self.subTest(name=name):self.run_case(name)

    def test_p0_dispatch_exact_compatibility(self):
        for name in ('baseline','delay_two','late','charging','successor'):
            p,c,r,_=p0_fixture(name)
            self.assertEqual(evaluate_fixed_plan(p,c,r),execute_p0(p,c,r))

    def test_two_task_timeline_and_actual_prerequisites(self):
        v=self.run_case()['candidate'];m=v['milestones']
        self.assertEqual(m['TA']['ready_at'],115)
        self.assertEqual(m['TA2'],{'task_start':130,'pickup_complete':160,'takeoff_start':160,
            'first_airborne_motion':161,'dropoff_arrival':181,'delivered_at':211,
            'station_arrival':231,'landing_complete':232,'turnaround_complete':233,'ready_at':233})
        gate=next(g for g in v['dependency_checks'] if g['task_id']=='TA2')
        self.assertTrue(all(gate[k] for k in ('predecessor_completed','returned','landed','charge_complete')))
        self.assertEqual(gate['actual_phase'],'READY')
        events=v['events'];start=next(i for i,e in enumerate(events) if e['kind']=='TASK_START' and e['task_id']=='TA2')
        for kind in ('DELIVERED','STATION_ARRIVAL','LANDING_COMPLETE','TURNAROUND_COMPLETE','READY'):
            self.assertTrue(any(e['kind']==kind and e['task_id']=='TA' for e in events[:start]))

    def test_strict_candidate_fails_and_different_candidate_explicitly_succeeds(self):
        bad=self.run_case('fixed_too_early');good=self.run_case('explicit_successor')
        self.assertEqual(bad['plan_fingerprint'],good['plan_fingerprint'])
        self.assertEqual(bad['resource_fingerprint'],good['resource_fingerprint'])
        self.assertEqual(bad['baseline'],good['baseline'])
        self.assertEqual(bad['baseline']['execution_status'],'COMPLETE')
        self.assertEqual(bad['candidate']['events'],[])
        self.assertEqual(bad['reasons'][0]['failure_stage'],'FIXED_TIMETABLE_PRECHECK')
        self.assertNotEqual(bad['candidate_fingerprint'],good['candidate_fingerprint'])
        self.assertEqual(good['candidate']['milestones']['TA2']['task_start'],115)
        self.assertEqual(good['candidate']['milestones']['TA2']['ready_at'],218)
        self.assertIn('Explicitly declared successor',next(c for c in good['declared_schedule_changes'] if c['task_id']=='TA2')['reason'])

    def test_return_is_not_landing_or_ready(self):
        v=self.run_case('landing_not_clear')
        self.assertEqual(v['reasons'][0]['code'],'DEPENDENCY_NOT_READY')
        self.assertEqual(v['candidate']['constraint_summary']['time_and_deadlines'],'FAIL')
        self.assertFalse(v['candidate']['declared_model_constraints_satisfied'])
        self.assertEqual(v['candidate']['constraint_summary']['proximity'],'UNVERIFIED')

    def test_cross_task_energy_no_reset(self):
        v=self.run_case()['candidate']
        takeoffs={e['task_id']:e for e in v['energy_checks'] if e['checkpoint']=='TAKEOFF'}
        self.assertAlmostEqual(takeoffs['TA']['battery_percent'],50)
        self.assertAlmostEqual(takeoffs['TA2']['battery_percent'],49.4)
        self.assertAlmostEqual(takeoffs['TA2']['predicted_return_percent'],48.8)
        a=v['energy_balance']['A'];b=v['energy_balance']['B']
        self.assertAlmostEqual(a['distance_m'],800);self.assertAlmostEqual(b['distance_m'],400)
        self.assertAlmostEqual(a['flight_drain_percentage_points'],1.2)
        self.assertAlmostEqual(a['final_percent'],48.8)
        self.assertEqual(a['charged_percentage_points'],0)
        self.assertAlmostEqual(a['conservation_error_percentage_points'],0,places=10)

    def test_second_battery_failure_after_real_first_completion(self):
        v=self.run_case('second_low_battery')['candidate']
        self.assertEqual(v['simulation_time'],160)
        self.assertEqual(v['reasons'][0]['task_id'],'TA2')
        self.assertEqual(v['constraint_summary']['energy_reserve'],'FAIL')
        self.assertTrue(any(e['kind']=='READY' and e['task_id']=='TA' for e in v['events']))
        self.assertFalse(any(e['kind']=='AIRBORNE' and e['task_id']=='TA2' for e in v['events']))
        self.assertEqual(sum(o['state']=='DELIVERED' for o in v['order_results']),2)
        self.assertAlmostEqual(v['energy_balance']['A']['final_percent'],25.5)
        self.assertTrue(v['unreleased_resources'])

    def test_full_charging_window_inherits_actual_battery_and_conserves(self):
        v=self.run_case('charging')['candidate'];checks=v['energy_checks']
        c=next(c for c in checks if c['task_id']=='TA2' and c['checkpoint']=='CHARGING_START')
        self.assertAlmostEqual(c['battery_percent'],25.5)
        self.assertAlmostEqual(c['required_full_charge_seconds'],372.5)
        a=v['energy_balance']['A']
        self.assertAlmostEqual(a['charged_percentage_points'],74.5)
        self.assertAlmostEqual(a['flight_drain_percentage_points'],1.2)
        self.assertAlmostEqual(a['final_percent'],99.4)
        self.assertAlmostEqual(a['conservation_error_percentage_points'],0,places=9)
        self.assertEqual(v['milestones']['TA']['turnaround_complete'],115)
        self.assertEqual(v['milestones']['TA']['ready_at'],487.5)
        self.assertEqual(v['milestones']['TA2']['task_start'],487.5)
        self.assertEqual(v['milestones']['TA2']['delivered_at'],568.5)
        self.assertEqual(v['milestones']['TA2']['ready_at'],590.5)
        self.assertTrue(v['declared_model_constraints_satisfied'])

    def test_charge_capacity_and_atomic_denial(self):
        v=self.run_case('charge_contention')['candidate']
        denied=[r for r in v['resource_ledger'] if r['status']=='DENIED']
        self.assertTrue(any(r['pool_id']=='C' and r['time']==113 for r in denied))
        self.assertTrue(all(r['occupied_before']==r['occupied_after'] for r in denied))
        self.assertEqual(v['constraint_summary']['station_resources'],'FAIL')
        self.assertEqual(v['resource_reference']['status'],'FAIL')
        self.assertFalse(any(e['kind']=='CHARGING_COMPLETE' for e in v['events']))

    def test_locked_charge_not_shifted_and_wrong_duration_not_repaired(self):
        self.run_case('charge_too_early')
        bad=self.run_case('bad_charge_duration')['candidate']
        self.assertEqual(bad['simulation_time'],115)
        self.assertEqual(bad['energy_balance']['A']['charged_percentage_points'],0)
        self.assertAlmostEqual(bad['energy_balance']['A']['final_percent'],25.5)

    def test_second_order_not_released_no_silent_wait(self):
        p,c,r,_=fixture('order_unreleased');before=copy.deepcopy(p)
        v=evaluate_fixed_plan(p,c,r)['candidate']
        self.assertEqual(v['simulation_time'],130)
        self.assertEqual(v['reasons'][0]['code'],'ORDER_NOT_RELEASED')
        self.assertFalse(any(e['kind']=='TASK_START' and e['task_id']=='TA2' and e['time']>=140 for e in v['events']))
        self.assertEqual(p,before)

    def test_second_late_preserves_delivery_counts(self):
        v=self.run_case('second_late')
        self.assertEqual(v['comparison']['on_time_before'],3)
        self.assertEqual(v['comparison']['on_time_after'],2)
        orders=v['candidate']['order_results']
        self.assertEqual(sum(o['state']=='DELIVERED' for o in orders),3)
        self.assertEqual(sum(o['late_delivered'] for o in orders),1)
        self.assertEqual(next(o['delivered_at'] for o in orders if o['order_id']=='OA2'),213)
        self.assertEqual(v['candidate']['unreleased_resources'],[])

    def test_second_chain_conflicts_not_hidden_by_first_task_success(self):
        v=self.run_case('new_second_conflict')
        self.assertEqual(v['comparison']['baseline_event_count'],2)
        self.assertEqual(v['comparison']['candidate_event_count'],2)
        self.assertEqual(v['comparison']['new_event_count'],2)
        self.assertEqual(v['comparison']['eliminated_event_count'],2)
        self.assertTrue(all(e['start']>140 for e in v['candidate']['conflict_analysis']['events']))
        self.assertEqual(v['candidate']['constraint_summary']['proximity'],'FAIL')
        self.assertFalse(v['candidate']['declared_model_constraints_satisfied'])
        self.assertEqual(len(v['candidate']['order_results']),4)
        for did in ('A','B'):self.assertAlmostEqual(v['candidate']['energy_balance'][did]['distance_m'],800)

    def test_complete_entire_chain_no_unknown(self):
        v=self.run_case()
        self.assertEqual(v['comparison']['candidate_event_count'],0)
        self.assertEqual(v['comparison']['candidate_unknown_pair_seconds'],0)
        self.assertEqual(v['comparison']['unknown_pair_seconds_change'],0)
        self.assertTrue(v['candidate']['declared_model_constraints_satisfied'])
        s=v['candidate']['constraint_summary']
        self.assertTrue(all(s[k]=='PASS' for k in ('time_and_deadlines','energy_reserve','station_resources','full_trajectory_coverage','fixed_assignments')))
        self.assertEqual((s['delivered_orders'],s['all_orders']),(3,3))
        self.assertEqual(s['proximity'],'PASS')
        self.assertEqual(s['unknown_pair_seconds'],0)

    def test_two_two_task_chains_both_complete_without_conflict(self):
        p,c,r,_=fixture('new_second_conflict')
        next(t for t in p['tasks'] if t['id']=='TB2')['task_start']=117
        bind(p,c,r);v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['status'],'COMPLETE')
        self.assertTrue(v['candidate']['declared_model_constraints_satisfied'])
        self.assertEqual(v['comparison']['candidate_event_count'],0)
        self.assertEqual(v['comparison']['candidate_unknown_pair_seconds'],0)
        self.assertEqual(len(v['candidate']['order_results']),4)
        for did in ('A','B'):
            self.assertAlmostEqual(v['candidate']['energy_balance'][did]['final_percent'],48.8)

    def test_missing_successor_and_cycles_are_never_truncated(self):
        for name in ('missing_successor','bad_predecessor','cycle'):
            v=self.run_case(name);self.assertIsNone(v['candidate'])
        p,c,r,_=fixture();p['manifest_complete']=False;bind(p,c,r)
        self.assertEqual(evaluate_fixed_plan(p,c,r)['reasons'][0]['code'],'INCOMPLETE_TASK_CHAIN')

    def test_same_time_ready_before_next_task_and_half_open_resource_handoff(self):
        v=self.run_case('half_open')['candidate']
        rows=[e for e in v['events'] if e['time']==113 and e['drone_id']=='A']
        self.assertEqual([e['kind'] for e in rows],['TURNAROUND_COMPLETE','READY','TASK_START'])
        c=self.run_case('charging')['candidate']
        # At115 A releases W before acquiring C, no simultaneous body occupation.
        rows=[r for r in c['resource_ledger'] if r['time']==115 and r['drone_id']=='A']
        self.assertEqual([r['operation'] for r in rows],['RELEASE','ACQUIRE'])
        self.assertEqual([r['action'] for r in rows],['waiting','charging'])
        self.assertEqual(c['executed_resource_reference']['status'],'PASS')

    def test_handwritten_complete_resource_calendar(self):
        v=self.run_case()['candidate']
        actual=sorted((a['drone_id'],a['task_id'],a['action'],a['start'],a['end']) for a in v['executed_reservations'])
        expected=sorted([('A','TA','waiting',0,42),('A','TA','takeoff',42,43),('A','TA','landing',113,114),
            ('A','TA','waiting',114,160),('A','TA2','takeoff',160,161),('A','TA2','landing',231,232),
            ('A','TA2','waiting',232,280),('B','TB','waiting',0,40),('B','TB','takeoff',40,41),
            ('B','TB','landing',111,112),('B','TB','waiting',112,280)])
        self.assertEqual(actual,expected)
        self.assertEqual(v['resource_reference']['status'],'PASS')
        self.assertEqual(v['executed_resource_reference']['status'],'PASS')
        self.assertTrue(all(r['status']=='SUCCESS' for r in v['resource_ledger']))

    def test_full_chain_source_knots_and_order_checkpoints_preserved(self):
        p,c,r,_=fixture();v=evaluate_fixed_plan(p,c,r)['candidate']
        for t in p['tasks']:
            points=v['trajectories'][t['drone_id']];air=v['milestones'][t['id']]['first_airborne_motion']
            for knot in t['motion_knots']:
                row=next(row for row in points if row['time']==air+knot['offset_seconds'])
                for a,b in zip(row['position'],knot['position']):self.assertAlmostEqual(a,b)
        end=v['trajectories']['A'][-1]
        self.assertEqual(set(end['order_states']),{'OA','OB','OA2'})
        self.assertEqual(set(end['order_states'].values()),{'DELIVERED'})
        self.assertEqual({row['task_id'] for row in v['trajectories']['A'] if row['task_id']},{'TA','TA2'})
        tracks={did:[Sample(row['time'],i+1,tuple(row['position']),'P0_KINEMATIC_CONTINUOUS','SYNTHETIC_REPLAY',
            battery_percent=row['battery_percent']) for i,row in enumerate(points)] for did,points in v['trajectories'].items()}
        self.assertEqual(detect(tracks,Config(**p['detector_config']),start=0,end=280,prefilter=False),v['conflict_analysis'])

    def test_repeat_exact_and_source_readonly_no_output_aliases(self):
        p,c,r,_=fixture('charging');before=copy.deepcopy((p,c,r))
        a=evaluate_fixed_plan(p,c,r);b=evaluate_fixed_plan(p,c,r);d=evaluate_fixed_plan(p,c,r)
        self.assertEqual(a,b);self.assertEqual(b,d);self.assertEqual((p,c,r),before)
        a['candidate']['frozen_assignments'][0]['drone_id']='NOT_SOURCE'
        a['candidate']['executed_reservations'][0]['start']=-1
        a['declared_schedule_changes'][0]['candidate_charge']={'start':0}
        self.assertEqual((p,c,r),before)

    def test_binding_and_frozen_assignment_integrity(self):
        for key in ('parent_plan_fingerprint','assignment_fingerprint','trajectory_fingerprint','resource_model_fingerprint'):
            p,c,r,_=fixture();c[key]='bad'
            v=evaluate_fixed_plan(p,c,r);self.assertEqual(v['status'],'UNVERIFIED');self.assertIsNone(v['candidate'])
        p,c,r,_=fixture();v=evaluate_fixed_plan(p,c,r)
        for key in ('baseline','candidate'):
            self.assertEqual(v[key]['frozen_assignments'],p['assignments'])
            self.assertEqual(v[key]['task_order'],p['task_order'])
            self.assertEqual(len({o['order_id'] for o in v[key]['order_results']}),3)

    def test_resource_missing_evidence_and_supplied_expected_table_rejected(self):
        for kind in ('capacity','relationship','expected'):
            p,c,r,_=fixture()
            if kind=='capacity':r['stations'][0]['pools']['W']=None
            elif kind=='relationship':r['stations'][0]['action_relationships'].pop()
            else:r['reservations']=[{'id':'expected-is-not-execution'}]
            bind(p,c,r);v=evaluate_fixed_plan(p,c,r)
            self.assertEqual(v['status'],'UNVERIFIED');self.assertIsNone(v['candidate'])

    def test_invalid_motion_or_battery_missing_not_defaulted(self):
        for field in ('motion','battery','missing_charge','duplicate_attempt'):
            p,c,r,_=fixture()
            if field=='motion':p['tasks'][-1]['motion_knots'].pop(1)
            elif field=='battery':p['drones'][0].pop('battery_percent')
            elif field=='missing_charge':p['tasks'][-1].pop('charge')
            else:p['tasks'][-1]['attempt_id']=p['tasks'][0]['attempt_id']
            bind(p,c,r);v=evaluate_fixed_plan(p,c,r)
            self.assertEqual(v['status'],'UNVERIFIED');self.assertIsNone(v['candidate'])

    def test_scope_fault_dynamic_multistation_and_large_chain_rejected(self):
        for field in ('fault','dynamic','station','third_task','history'):
            p,c,r,_=fixture()
            if field=='fault':p['faults']=[{'time':10}]
            elif field=='dynamic':p['dynamic_orders']=[{'time':1}]
            elif field=='station':r['stations'].append(copy.deepcopy(r['stations'][0]))
            elif field=='third_task':p['task_order']['A'].append('THIRD_TASK')
            else:p['source_kind']='REAL_HISTORY'
            bind(p,c,r);self.assertEqual(evaluate_fixed_plan(p,c,r)['status'],'UNVERIFIED')

    def test_abort_budgets_do_not_reduce_sampling(self):
        p,c,r,_=fixture()
        for limits in ({**LIMITS,'max_events':5},{**LIMITS,'max_output_points':3},{**LIMITS,'max_sim_seconds':10}):
            self.assertEqual(evaluate_fixed_plan(p,c,r,limits)['status'],'ABORTED')
        p['window']['end']=r['window']['end']=200;bind(p,c,r)
        self.assertEqual(evaluate_fixed_plan(p,c,r)['status'],'ABORTED')

    def test_unknown_not_promoted_and_legacy_evaluator_unchanged(self):
        p,c,r,_=fixture();p['detector_config']['max_speed_mps']=10;bind(p,c,r)
        v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['status'],'UNVERIFIED')
        self.assertGreater(v['candidate']['conflict_analysis']['stats']['unknown_pair_seconds'],0)
        self.assertFalse(v['candidate']['declared_model_constraints_satisfied'])
        from experiments.feasibility_cost_study import fixture as legacy_fixture
        from backend.deconfliction_feasibility import evaluate
        proposal,tr,config,ctx,end=legacy_fixture('all_existing_checks_pass')
        self.assertEqual(evaluate(proposal,tr,config,ctx,start=0,end=end,scenario_id='old',seed=42,input_version='synthetic-cost-v1')['status'],'UNVERIFIED')


if __name__=='__main__':unittest.main()
