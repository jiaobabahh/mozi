import copy
import unittest

from algorithms.trajectory_conflicts import Config, Sample, detect, digest
from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p1 as p1
from backend.fixed_plan_replay_p2 import evaluate_fixed_plan, canonical_inputs
from experiments.fixed_plan_p2_fixtures import fixture, bind, NAMES


class FixedPlanP2Tests(unittest.TestCase):
    def run_case(self,name='three_single'):
        p,c,r,e=fixture(name);v=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v['status'],e['status'],(name,v['reasons']))
        if e.get('reason'):self.assertIn(e['reason'],[row['code'] for row in v['reasons']])
        if e.get('failure_time') is not None:self.assertEqual(v['candidate']['simulation_time'],e['failure_time'])
        return v

    def test_all_independent_statuses_and_capacity_witnesses(self):
        for name in NAMES:
            with self.subTest(name=name):
                p,c,r,e=fixture(name);v=self.run_case(name)
                if e.get('witness'):
                    self.assertTrue(any(all(w.get(k)==value for k,value in e['witness'].items())
                        for w in v['candidate']['resource_reference']['violations']))

    def test_three_one_task_assignments_and_pair_coverage(self):
        v=self.run_case();r=v['candidate']
        self.assertEqual((v['fleet_size'],v['task_count']),(3,3))
        self.assertEqual(len(r['order_results']),3)
        self.assertEqual(r['coverage_status'],'FULL')
        self.assertEqual(r['conflict_analysis']['stats']['candidate_pairs'],3)
        self.assertTrue(r['declared_model_constraints_satisfied'])

    def test_three_with_chain_exact_timeline_and_inherited_energy(self):
        v=self.run_case('three_chain')['candidate'];m=v['milestones']['TA2']
        self.assertEqual(m['task_start'],130);self.assertEqual(m['delivered_at'],211)
        self.assertEqual(m['station_arrival'],231);self.assertEqual(m['landing_complete'],232);self.assertEqual(m['ready_at'],233)
        self.assertAlmostEqual(v['energy_balance']['A']['final_percent'],48.8)
        for did in ('B','C'):self.assertAlmostEqual(v['energy_balance'][did]['final_percent'],49.4)
        gate=next(g for g in v['dependency_checks'] if g['task_id']=='TA2')
        self.assertTrue(all(gate[k] for k in ('predecessor_completed','returned','landed','charge_complete')))
        self.assertEqual(gate['actual_phase'],'READY')

    def test_five_two_task_fleet_all_ten_pairs_and_orders(self):
        v=self.run_case('five_double');r=v['candidate']
        self.assertEqual((v['fleet_size'],v['task_count']),(5,10))
        self.assertEqual(len(r['order_results']),10)
        self.assertEqual(len({o['order_id'] for o in r['order_results']}),10)
        self.assertEqual(r['conflict_analysis']['stats']['candidate_pairs'],10)
        self.assertEqual(r['fleet_pair_count'],10)
        self.assertTrue(r['declared_model_constraints_satisfied'])
        for b in r['energy_balance'].values():
            self.assertAlmostEqual(b['final_percent'],48.8)
            self.assertAlmostEqual(b['distance_m'],800)
            self.assertAlmostEqual(b['flight_drain_percentage_points'],1.2)
            self.assertAlmostEqual(b['conservation_error_percentage_points'],0,places=9)

    def test_four_device_middle_boundary(self):
        v=self.run_case('four_double')
        self.assertEqual(v['candidate']['conflict_analysis']['stats']['candidate_pairs'],6)
        self.assertTrue(v['candidate']['declared_model_constraints_satisfied'])

    def test_takeoff_atomic_failure_global_stop(self):
        r=self.run_case('takeoff_capacity')['candidate']
        denied=[row for row in r['resource_ledger'] if row['status']=='DENIED']
        self.assertEqual({row['pool_id'] for row in denied},{'T','PAD'})
        self.assertTrue(all(row['occupied_after']==row['occupied_before'] for row in denied))
        self.assertFalse(any(a['id']=='TB1:takeoff' for a in r['executed_reservations']))
        self.assertEqual(r['simulation_time'],40)
        self.assertEqual(r['events'][-1]['kind'],'ACQUIRE')
        self.assertTrue(r['unreleased_resources'])
        self.assertEqual(r['coverage_status'],'PARTIAL')
        self.assertIsNone(r['conflict_analysis'])

    def test_landing_takeoff_shared_pad_and_boundary(self):
        self.run_case('landing_pad')
        r=self.run_case('half_open')['candidate']
        rows=[row for row in r['resource_ledger'] if row['time']==112 and row['pool_id']=='PAD']
        self.assertEqual([(row['operation'],row['drone_id'],row['occupied_before'],row['occupied_after']) for row in rows],
                         [('RELEASE','A',1,0),('ACQUIRE','B',0,1)])
        self.assertEqual(r['executed_resource_reference']['status'],'PASS')

    def test_shared_ground_not_confused_with_charging_capacity(self):
        r=self.run_case('shared_ground')['candidate']
        self.assertTrue(any(row['pool_id']=='GROUND' for row in r['resource_reference']['violations']))
        self.assertFalse(any(row.get('pool_id') in ('C','W') for row in r['resource_reference']['violations']))
        denied=[row for row in r['resource_ledger'] if row['status']=='DENIED']
        self.assertEqual({row['pool_id'] for row in denied},{'GROUND','W'})
        self.assertTrue(all(row['occupied_before']==row['occupied_after'] for row in denied))

    def test_waiting_capacity_counts_entire_fleet(self):
        r=self.run_case('waiting_capacity')['candidate']
        self.assertEqual(r['reasons'][0]['task_id'],'TC1')
        self.assertEqual(r['constraint_summary']['station_resources'],'FAIL')
        self.assertIsNone(r['conflict_analysis'])

    def test_charging_contention_between_chains(self):
        r=self.run_case('charge_contention')['candidate']
        self.assertEqual(r['reasons'][0]['task_id'],'TB2')
        self.assertEqual(sum(row['kind']=='TURNAROUND_COMPLETE' for row in r['events']),3)
        self.assertAlmostEqual(r['energy_balance']['A']['final_percent'],25.5)
        self.assertAlmostEqual(r['energy_balance']['B']['final_percent'],25.5)
        self.assertTrue(any(row['task_id']=='TA2' and row['action']=='charging' for row in r['executed_reservations']))
        self.assertFalse(any(row['task_id']=='TB2' and row['action']=='charging' for row in r['executed_reservations']))

    def test_charging_energy_and_every_uav_independent(self):
        v=self.run_case('charging');r=v['candidate']
        self.assertTrue(r['declared_model_constraints_satisfied'])
        a=r['energy_balance']['A'];self.assertAlmostEqual(a['initial_percent'],26.1)
        self.assertAlmostEqual(a['charged_percentage_points'],74.5);self.assertAlmostEqual(a['final_percent'],99.4)
        self.assertAlmostEqual(a['conservation_error_percentage_points'],0,places=9)
        for did in ('B','C'):
            self.assertEqual(r['energy_balance'][did]['charged_percentage_points'],0)
            self.assertAlmostEqual(r['energy_balance'][did]['final_percent'],49.4)
        self.assertEqual(r['milestones']['TA2']['task_start'],487.5)
        self.assertEqual(r['milestones']['TA2']['delivered_at'],568.5)

    def test_turnaround_boundary_hands_waiting_and_charger_between_drones(self):
        r=self.run_case('turnaround_handoff')['candidate']
        charger=[row for row in r['resource_ledger'] if row['time']==113 and row['pool_id']=='C']
        self.assertEqual([(v['operation'],v['drone_id'],v['occupied_before'],v['occupied_after']) for v in charger],
            [('RELEASE','B',1,0),('ACQUIRE','A',0,1)])
        waiting=[row for row in r['resource_ledger'] if row['time']==113 and row['pool_id']=='W']
        self.assertEqual([(v['operation'],v['drone_id'],v['occupied_before'],v['occupied_after']) for v in waiting],
            [('RELEASE','A',2,1),('ACQUIRE','B',1,2)])
        events=[e for e in r['events'] if e['time']==113 and e['drone_id']=='A']
        self.assertEqual([e['kind'] for e in events],['RELEASE','TURNAROUND_COMPLETE','ACQUIRE','CHARGING_START'])
        self.assertTrue(r['declared_model_constraints_satisfied'])

    def test_fixed_schedule_failure_and_explicit_new_candidate_same_frozen_input(self):
        a=self.run_case('too_early');b=self.run_case('explicit_fix')
        self.assertEqual(a['plan_fingerprint'],b['plan_fingerprint'])
        self.assertEqual(a['resource_fingerprint'],b['resource_fingerprint'])
        self.assertEqual(a['baseline'],b['baseline'])
        self.assertNotEqual(a['candidate_fingerprint'],b['candidate_fingerprint'])
        self.assertEqual(a['candidate']['coverage_status'],'NOT_EXECUTED')
        self.assertEqual(b['candidate']['milestones']['TA2']['task_start'],115)

    def test_low_energy_stops_fleet_without_fabricating_full_tracks(self):
        v=self.run_case('low_battery');r=v['candidate']
        self.assertEqual(r['simulation_time'],160);self.assertIsNone(v['comparison'])
        self.assertEqual(r['coverage_status'],'PARTIAL')
        self.assertFalse(any(e['kind']=='AIRBORNE' and e['task_id']=='TA2' for e in r['events']))
        self.assertEqual(sum(o['state']=='DELIVERED' for o in r['order_results']),3)
        self.assertAlmostEqual(r['energy_balance']['C']['final_percent'],49.4)
        self.assertFalse(r['declared_model_constraints_satisfied'])

    def test_deadline_preserves_delivered_but_rejects_constraints(self):
        v=self.run_case('deadline')
        self.assertEqual(v['comparison']['on_time_before'],4)
        self.assertEqual(v['comparison']['on_time_after'],3)
        self.assertEqual(v['candidate']['coverage_status'],'FULL')
        self.assertEqual(sum(r['state']=='DELIVERED' for r in v['candidate']['order_results']),4)
        self.assertEqual(v['candidate']['constraint_summary']['time_and_deadlines'],'FAIL')

    def test_order_release_fixed_no_silent_delay(self):
        r=self.run_case('unreleased')['candidate']
        self.assertEqual(r['simulation_time'],130)
        self.assertEqual(next(o['state'] for o in r['order_results'] if o['order_id']=='OA2'),'NOT_RELEASED')
        self.assertFalse(any(e['time']>=140 for e in r['events']))

    def test_third_device_new_conflict_not_only_original_pair(self):
        v=self.run_case('third_new_conflict')
        self.assertEqual(v['comparison']['baseline_event_count'],2)
        self.assertEqual(v['comparison']['candidate_event_count'],1)
        self.assertEqual(v['comparison']['new_event_count'],1)
        self.assertEqual(v['comparison']['eliminated_event_count'],2)
        e=v['candidate']['conflict_analysis']['events'][0]
        self.assertEqual(tuple(e['pair']),('A','C'))
        self.assertAlmostEqual(e['start'],42.4,places=3);self.assertAlmostEqual(e['end'],61.6,places=3)
        self.assertAlmostEqual(e['minimum']['horizontal_m'],8,places=2)
        self.assertTrue(e['minimum']['a']['brackets'][0]['raw_samples'])
        self.assertFalse(v['candidate']['declared_model_constraints_satisfied'])

    def test_crossing_reduced_only_when_all_fleet_constraints_pass(self):
        v=self.run_case('crossing_clear')
        self.assertEqual((v['comparison']['baseline_event_count'],v['comparison']['candidate_event_count']),(2,0))
        self.assertEqual(v['comparison']['candidate_unknown_pair_seconds'],0)
        self.assertTrue(v['comparison']['resource_comparable'])
        self.assertTrue(v['candidate']['declared_model_constraints_satisfied'])

    def test_unknown_not_promoted_or_converted_to_zero(self):
        v=self.run_case('unknown');r=v['candidate']
        self.assertGreater(r['conflict_analysis']['stats']['unknown_pair_seconds'],0)
        self.assertEqual(r['constraint_summary']['proximity'],'UNVERIFIED')
        self.assertFalse(r['declared_model_constraints_satisfied'])

    def test_manual_full_resource_table_and_reference(self):
        r=self.run_case('three_chain')['candidate']
        expected_a=[('waiting',0,42),('takeoff',42,43),('landing',113,114),('waiting',114,160),
                    ('takeoff',160,161),('landing',231,232),('waiting',232,280)]
        actual=sorted((a['action'],a['start'],a['end']) for a in r['executed_reservations'] if a['drone_id']=='A')
        self.assertEqual(actual,sorted(expected_a))
        for did in ('B','C'):
            self.assertEqual(sorted((a['action'],a['start'],a['end']) for a in r['executed_reservations'] if a['drone_id']==did),
                sorted([('waiting',0,40),('takeoff',40,41),('landing',111,112),('waiting',112,280)]))
        self.assertEqual(r['resource_reference']['status'],'PASS')
        self.assertEqual(r['executed_resource_reference']['status'],'PASS')

    def test_original_knots_full_chain_and_detector_recalculation(self):
        p,c,r,_=fixture('five_double');v=evaluate_fixed_plan(p,c,r)['candidate']
        for task in p['tasks']:
            rows=v['trajectories'][task['drone_id']];at=v['milestones'][task['id']]['first_airborne_motion']
            for knot in task['motion_knots']:
                row=next(row for row in rows if row['time']==at+knot['offset_seconds'])
                for a,b in zip(row['position'],knot['position']):self.assertAlmostEqual(a,b)
        tracks={did:[Sample(row['time'],i+1,tuple(row['position']),'P0_KINEMATIC_CONTINUOUS','SYNTHETIC_REPLAY',
            battery_percent=row['battery_percent']) for i,row in enumerate(rows)] for did,rows in v['trajectories'].items()}
        self.assertEqual(detect(tracks,Config(**p['detector_config']),start=0,end=280,prefilter=False),v['conflict_analysis'])

    def test_reordered_id_sets_and_dicts_same_full_result_and_ids(self):
        p,c,r,_=fixture('five_double');before=copy.deepcopy((p,c,r));v=evaluate_fixed_plan(p,c,r)
        for field in ('drones','tasks','orders','assignments'):p[field].reverse()
        p['task_order']=dict(reversed(list(p['task_order'].items())))
        for entries in r['stations'][0]['action_claims'].values():entries.reverse()
        r['stations'][0]['action_relationships'].reverse()
        for relation in r['stations'][0]['action_relationships']:
            relation['a'],relation['b']=relation['b'],relation['a'];relation['shared_pool_ids'].reverse()
        c['wait_seconds_by_task']=dict(reversed(list(c['wait_seconds_by_task'].items())))
        permuted=copy.deepcopy((p,c,r))
        w=evaluate_fixed_plan(p,c,r)
        self.assertEqual(v,w)
        self.assertEqual((p,c,r),permuted)
        self.assertNotEqual(before[0]['tasks'],p['tasks'])

    def test_causal_sequences_never_sorted_to_hide_invalid_plan(self):
        p,c,r,_=fixture('three_chain');p['task_order']['A'].reverse();p,c,r=bind(p,c,r)
        self.assertEqual(evaluate_fixed_plan(p,c,r)['status'],'UNVERIFIED')
        p,c,r,_=fixture();p['tasks'][0]['motion_knots'].reverse();p,c,r=bind(p,c,r)
        self.assertEqual(evaluate_fixed_plan(p,c,r)['status'],'UNVERIFIED')

    def test_repeat_readonly_and_measurements_are_not_result_data(self):
        p,c,r,_=fixture('five_double');before=copy.deepcopy((p,c,r));m={}
        a=evaluate_fixed_plan(p,c,r,measurements=m);b=evaluate_fixed_plan(p,c,r);d=evaluate_fixed_plan(p,c,r)
        self.assertEqual(a,b);self.assertEqual(b,d);self.assertEqual((p,c,r),before)
        self.assertGreater(m['candidate']['execution_seconds'],0)
        self.assertGreater(m['candidate']['detector_seconds'],0)
        a['candidate']['executed_reservations'][0]['start']=-1
        self.assertEqual((p,c,r),before)

    def test_malformed_assignment_missing_task_and_bindings_rejected(self):
        self.run_case('missing_task');self.run_case('wrong_owner')
        for field in ('parent_plan_fingerprint','trajectory_fingerprint','assignment_fingerprint','resource_model_fingerprint'):
            p,c,r,_=fixture();c[field]='bad'
            self.assertEqual(evaluate_fixed_plan(p,c,r)['reasons'][0]['code'],'PLAN_BINDING_MISMATCH')

    def test_scope_limits_no_truncation(self):
        for field in ('two','six','station','third_task','fault','dynamic'):
            p,c,r,_=fixture('three_chain')
            if field=='two':p['drones'].pop()
            elif field=='six':
                p['drones'] += [{**p['drones'][0],'id':did} for did in ('D','E','F')]
            elif field=='station':r['stations'].append({**copy.deepcopy(r['stations'][0]),'id':'OTHER'})
            elif field=='third_task':p['task_order']['A'].append('THIRD')
            elif field=='fault':p['faults']=[{'time':10}]
            else:p['dynamic_orders']=[{'time':10}]
            p,c,r=bind(p,c,r);v=evaluate_fixed_plan(p,c,r)
            self.assertEqual(v['status'],'UNVERIFIED');self.assertIsNone(v['candidate'])

    def test_budgets_scaled_by_actual_fleet_size_and_fatal_partial(self):
        p,c,r,_=fixture('five_double')
        for limits in ({**p0.LIMITS,'max_events':10},{**p0.LIMITS,'max_output_points':200},{**p0.LIMITS,'max_sim_seconds':100}):
            v=evaluate_fixed_plan(p,c,r,limits)
            self.assertEqual(v['status'],'ABORTED');self.assertIsNone(v['comparison'])
            if v['candidate']:self.assertFalse(v['candidate']['declared_model_constraints_satisfied'])

    def test_p0_p1_fixture_protocol_dispatch_is_identical(self):
        # Portable regression; the separate delivery evidence also compares the
        # 29 archived original outputs without making unit tests depend on logs.
        from experiments.fixed_plan_p0_fixtures import fixture as old0, NAMES as names0
        from experiments.fixed_plan_p1_fixtures import fixture as old1, NAMES as names1
        count=0
        for factory,names,executor in ((old0,names0,p0.evaluate_fixed_plan),(old1,names1,p1.evaluate_fixed_plan)):
            for name in names:
                p,c,r,_=factory(name)
                self.assertEqual(evaluate_fixed_plan(p,c,r),executor(p,c,r),name)
                count+=1
        self.assertEqual(count,29)


if __name__=='__main__':unittest.main()
