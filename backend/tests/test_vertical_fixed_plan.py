import copy
import functools
import math
import unittest

from algorithms.trajectory_conflicts import digest,to_enu,Config
from backend.vertical_fixed_plan import evaluate_vertical_plan,FORMAT
from backend.fixed_plan_replay_p3 import evaluate_fixed_plan as legacy
from experiments.vertical_fixed_fixtures import fixture,seal_execution,EXPECTED,NAMES,TRUTH
from experiments.fixed_plan_pair_audit import audit_pairs
from experiments.fixed_plan_p2_fixtures import bind
from experiments.conflict_quality import geographic
from algorithms.city_delivery import LocalFrame


@functools.lru_cache(None)
def result(name='clear'):return evaluate_vertical_plan(*fixture(name))


class VerticalReplayTests(unittest.TestCase):
    def test_full_clock_and_independent_milestone_table(self):
        r=result();self.assertEqual(r['execution_status'],'EXECUTION_COMPLETE');self.assertEqual(r['feasibility'],'UNVERIFIED')
        m=r['candidate']['milestones']['T-A']
        for field,expected in [('task_start',10),('pickup_complete',40),('first_airborne_motion',41),
            ('delivered_at',TRUTH['clear']['delivered_at']),('station_arrival',TRUTH['clear']['return_at']),
            ('landing_complete',TRUTH['clear']['return_at']+1),('turnaround_complete',TRUTH['clear']['ready_at'])]:
            self.assertAlmostEqual(m[field],expected,places=6)
        self.assertTrue(all(s['phase']=='READY' for s in r['candidate']['final_drone_states'].values()))

    def test_all_vertical_nodes_are_actually_observed(self):
        a=result()['candidate'];self.assertEqual(a['motion_node_checks']['status'],'PASS')
        self.assertEqual(a['motion_node_checks']['checkpoints_observed'],122)
        self.assertEqual(a['motion_node_checks']['expected'],122)
        self.assertTrue(any(e['motion_evidence']['ending_phase']=='CLIMB' for e in a['events'] if e['kind']=='RESEARCH_MOTION'))
        self.assertTrue(any(e['motion_evidence']['ending_phase']=='DESCENT' for e in a['events'] if e['kind']=='RESEARCH_MOTION'))

    def test_continuous_height_and_vertical_speed(self):
        evidence=result()['candidate']['motion_evidence']['T-A'];edges=evidence['phase_segments']
        for a,b in zip(edges,edges[1:]):
            self.assertEqual(a['end'],b['start']);self.assertEqual(a['end_position'],b['start_position'])
        for e in edges:
            if e['kind'] in ('CLIMB','DESCENT'):
                self.assertEqual(e['start_position'][:2],e['end_position'][:2])
                self.assertAlmostEqual(abs(e['end_position'][2]-e['start_position'][2])/(e['end']-e['start']),10,places=7)

    def test_horizontal_and_source_nodes_preserved(self):
        p,c,resources,bundle,limits=fixture();r=result();m=bundle['input']['plan']['missions'][0]
        mapping=r['candidate']['motion_evidence']['T-A']['node_mapping']
        self.assertEqual(len(mapping),len(m['nodes']))
        self.assertEqual([v['id'] for v in m['nodes']],[v['node_id'] for v in mapping])
        self.assertTrue(all(v['original_position'][:2]==v['candidate_position'][:2] for v in mapping))
        self.assertEqual(r['candidate']['frozen_assignments'],r['baseline']['frozen_assignments'])

    def test_service_duration_never_scaled(self):
        for side in ('baseline','candidate'):
            checks=result()[side]['service_checks'];self.assertEqual(len(checks),4)
            self.assertTrue(all(math.isclose(x['seconds'],30,abs_tol=1e-9) for x in checks))

    def test_actual_clearance_and_unknown_accounting(self):
        r=result();self.assertEqual((r['comparison']['baseline_event_count'],r['comparison']['candidate_event_count']),(2,0))
        self.assertEqual(r['comparison']['new_event_count'],0);self.assertEqual(r['comparison']['candidate_unknown_pair_seconds'],0)
        self.assertAlmostEqual(r['comparison']['baseline_conflict_pair_seconds'],2*math.sqrt(2),places=6)
        self.assertGreater(r['candidate']['known_minima']['distance_3d_m']['value'],12)

    def test_deadline_retains_delivery_and_complete_return(self):
        r=result('deadline');self.assertEqual(r['execution_status'],'EXECUTION_COMPLETE');self.assertEqual(r['feasibility'],'INFEASIBLE')
        o=next(x for x in r['candidate']['order_results'] if x['drone_id']=='A')
        self.assertEqual(o['state'],'DELIVERED');self.assertTrue(o['late_delivered']);self.assertGreater(o['delivered_at'],92)
        self.assertEqual(r['candidate']['engine_status'],'FAILED')
        self.assertEqual(r['candidate']['final_drone_states']['A']['phase'],'READY')

    def test_climb_contact_not_just_cruise(self):
        r=result('climb_contact');self.assertEqual(r['feasibility'],'INFEASIBLE')
        events=r['candidate']['conflict_analysis']['events'];self.assertTrue(any(e['pair']==('A','C') and e['start']<41.5<e['end'] for e in events))
        self.assertTrue(any(v['pair']==('A','C') for v in r['candidate']['transition_events']))

    def test_third_drone_new_events_reject(self):
        r=result('third_new');self.assertEqual(r['feasibility'],'INFEASIBLE')
        self.assertIn(['A','C'],r['comparison']['new_event_pairs']);self.assertEqual(r['comparison']['new_event_count'],2)

    def test_bound_violation_is_not_executed(self):
        r=result('height_bounds');self.assertEqual(r['feasibility'],'INFEASIBLE');self.assertIsNone(r['candidate'])
        self.assertEqual(r['reasons'][0]['code'],'HEIGHT_OUT_OF_RANGE')

    def test_continuous_height_certificate_unknown(self):
        r=result('height_certificate');self.assertEqual(r['candidate']['height_constraints'],'UNVERIFIED')
        self.assertEqual(r['execution_status'],'EXECUTION_COMPLETE');self.assertEqual(r['feasibility'],'UNVERIFIED')

    def test_missing_vertical_parameter_no_default(self):
        r=result('missing_speed');self.assertEqual(r['execution_status'],'UNVERIFIED');self.assertIsNone(r['candidate'])

    def test_full_energy_null_not_zero_or_reserve_pass(self):
        a=result()['candidate'];self.assertEqual(a['constraint_summary']['energy_reserve'],'UNVERIFIED')
        self.assertIsNone(a['vertical_additional_energy_percentage_points']);self.assertIsNone(a['vertical_additional_energy_wh'])
        self.assertIsNone(a['energy_balance']['A']['final_percent'])
        self.assertGreater(a['energy_balance']['A']['distance_component_final_percent'],49)
        self.assertTrue(all(x['battery_percent'] is None for x in a['trajectories']['A']))
        self.assertTrue(all('distance_component_battery_percent' in x for x in a['trajectories']['A']))
        self.assertFalse(a['declared_model_constraints_satisfied'])
        first=next(x for x in a['energy_checks'] if x['task_id']=='T-A' and x['checkpoint']=='TAKEOFF')
        self.assertEqual(first['known_before_first_vertical_battery_percent'],50)

    def test_known_distance_reserve_failure_retained(self):
        r=result('low_energy');self.assertEqual(r['feasibility'],'INFEASIBLE')
        self.assertEqual(r['candidate']['reasons'][0]['code'],'ENERGY_RESERVE_BREACH');self.assertEqual(r['candidate']['simulation_time'],40)

    def test_chain_fixed_start_and_inherited_component(self):
        r=result('chain');m=r['candidate']['milestones']['T-A2'];self.assertEqual(m['task_start'],130)
        self.assertEqual((m['delivered_at'],m['station_arrival'],m['ready_at']),(211,231,233))
        checks=r['candidate']['dependency_checks'];second=next(x for x in checks if x['task_id']=='T-A2')
        self.assertTrue(second['landed']);self.assertIsNone(second['battery_percent'])
        self.assertGreater(second['distance_component_battery_percent'],49)
        self.assertLess(second['distance_component_battery_percent'],50)
        self.assertEqual(r['candidate']['task_order'],r['baseline']['task_order'])

    def test_early_successor_no_silent_shift(self):
        r=result('chain_early');self.assertEqual(r['feasibility'],'INFEASIBLE')
        self.assertEqual(r['candidate']['reasons'][0]['code'],'DEPENDENCY_NOT_READY')
        self.assertEqual(r['candidate']['coverage_status'],'NOT_EXECUTED');self.assertIsNone(r['candidate']['conflict_analysis'])
        self.assertEqual(r['baseline']['milestones']['T-A2']['task_start'],116)

    def test_locked_charge_not_rebooked(self):
        r=result('charge_locked');self.assertEqual(r['candidate']['reasons'][0]['code'],'CHARGING_DEPENDENCY_NOT_READY')
        self.assertEqual(r['candidate']['coverage_status'],'NOT_EXECUTED');self.assertEqual(r['baseline']['engine_status'],'COMPLETE')

    def test_charge_executed_only_as_known_component(self):
        p,c,resources,b,l=fixture('charge_execute');r=result('charge_execute')
        self.assertEqual(r['execution_status'],'EXECUTION_COMPLETE');self.assertEqual(r['feasibility'],'UNVERIFIED')
        charge=next(t for t in p['tasks'] if t['id']=='T-A2')['charge']
        e=next(e for e in r['candidate']['events'] if e['task_id']=='T-A2' and e['kind']=='CHARGING_COMPLETE')
        self.assertEqual(e['time'],charge['start']+charge['seconds'])
        check=next(x for x in r['candidate']['energy_checks'] if x['task_id']=='T-A2' and x['checkpoint']=='CHARGING_COMPLETE')
        self.assertIsNone(check['battery_percent']);self.assertAlmostEqual(check['distance_component_battery_percent'],100)

    def test_charge_capacity_partial_is_not_zero_conflict_success(self):
        r=result('charge_capacity');a=r['candidate'];self.assertEqual(r['feasibility'],'INFEASIBLE')
        self.assertEqual(a['simulation_time'],120);self.assertEqual(a['coverage_status'],'PARTIAL');self.assertIsNone(a['conflict_analysis'])
        self.assertTrue(any(o['state']=='DELIVERED' for o in a['order_results']))

    def test_takeoff_request_is_atomic_on_all_pools(self):
        a=result('takeoff_capacity')['candidate'];denied=[x for x in a['resource_ledger'] if x['status']=='DENIED']
        self.assertTrue(denied);self.assertTrue(all(x['occupied_before']==x['occupied_after'] for x in denied))
        self.assertEqual(a['simulation_time'],40)

    def test_landing_capacity_original_legal_candidate_fails(self):
        r=result('landing_capacity');self.assertEqual(r['baseline']['constraint_summary']['station_resources'],'PASS')
        self.assertEqual(r['candidate']['simulation_time'],TRUTH['landing_capacity']['failure_time'])
        self.assertEqual(r['candidate']['constraint_summary']['station_resources'],'FAIL')

    def test_shared_pad_competition(self):
        r=result('pad_capacity');self.assertEqual(r['candidate']['simulation_time'],115)
        self.assertTrue(any(x['pool_id']=='PAD' and x['status']=='DENIED' for x in r['candidate']['resource_ledger']))
        self.assertEqual(r['baseline']['engine_status'],'COMPLETE')

    def test_half_open_release_precedes_acquire(self):
        a=result('pad_boundary')['candidate'];self.assertEqual(a['engine_status'],'COMPLETE')
        at=a['milestones']['T-A']['landing_complete'];rows=[x for x in a['resource_ledger'] if x['time']==at and x['pool_id']=='PAD']
        self.assertEqual([x['operation'] for x in rows],['RELEASE','ACQUIRE'])
        self.assertEqual([x['occupied_after'] for x in rows],[0,1])

    def test_waiting_capacity_distinct_from_charging(self):
        r=result('waiting_capacity');self.assertEqual(r['candidate']['simulation_time'],0)
        self.assertTrue(any(x['pool_id']=='W' and x['status']=='DENIED' for x in r['candidate']['resource_ledger']))

    def test_missing_resource_policy_inventory_and_energy(self):
        for name in ('missing_resources','missing_policy','missing_energy','missing_chain'):
            r=result(name);self.assertEqual(r['feasibility'],'UNVERIFIED',name);self.assertIsNone(r['candidate'])

    def test_gap_and_height_jump_are_not_executed(self):
        for name in ('gap','height_jump'):
            r=result(name);self.assertEqual(r['feasibility'],'UNVERIFIED');self.assertIsNone(r['baseline']);self.assertIsNone(r['candidate'])

    def test_fingerprint_rejects_before_execution(self):
        self.assertIsNone(result('bad_fingerprint')['baseline'])
        p,c,r,b,l=fixture();r['stations'][0]['pools']['PAD']=1
        v=evaluate_vertical_plan(p,c,r,b,l);self.assertEqual(v['reasons'][0]['code'],'VERTICAL_BINDING_MISMATCH');self.assertIsNone(v['baseline'])

    def test_source_result_cannot_be_forged_with_new_outer_seal(self):
        p,c,r,b,l=fixture();b['result']['trajectory_status']='FAKE';c['source_result_fingerprint']=digest(b['result']);seal_execution(c)
        v=evaluate_vertical_plan(p,c,r,b,l);self.assertEqual(v['reasons'][0]['code'],'SOURCE_RESULT_MISMATCH');self.assertIsNone(v['candidate'])

    def test_source_ownership_and_deadline_bound(self):
        p,c,r,b,l=fixture();p['orders'][0]['deadline_at']+=1;c['parent_plan_fingerprint']=digest(p);seal_execution(c)
        self.assertEqual(evaluate_vertical_plan(p,c,r,b,l)['reasons'][0]['code'],'SOURCE_TASK_BINDING')
        p,c,r,b,l=fixture();c['task_sources']['T-A']['drone_id']='B';seal_execution(c)
        self.assertEqual(evaluate_vertical_plan(p,c,r,b,l)['reasons'][0]['code'],'TASK_OWNERSHIP')

    def test_legacy_public_protocol_not_reinterpreted(self):
        p,c,r,b,l=fixture();self.assertEqual(p['format'],FORMAT)
        v=legacy(p,c,r,l);self.assertEqual(v['status'],'UNVERIFIED');self.assertIsNone(v['candidate'])

    def test_unknown_is_not_conflict_free(self):
        r=result('unknown_motion');self.assertEqual(r['feasibility'],'UNVERIFIED')
        self.assertGreater(r['candidate']['conflict_analysis']['stats']['unknown_pair_seconds'],0)
        self.assertEqual(r['candidate']['constraint_summary']['full_trajectory_coverage'],'UNVERIFIED')

    def test_all_twenty_pairs_match_independent_decomposition(self):
        p,c,resources,b,l=fixture('twenty');r=result('twenty')
        for side in ('baseline','candidate'):
            a=audit_pairs(r[side],p['detector_config'],end=200)
            self.assertEqual(a['status'],'PASS');self.assertEqual(a['pair_count'],190)
            self.assertAlmostEqual(a['summed_counters']['known_pair_seconds'],38000)

    def test_forty_tasks_all_executed_but_second_cycle_not_cleared(self):
        p,c,resources,b,l=fixture('twenty_forty');r=result('twenty_forty')
        self.assertEqual(r['execution_status'],'EXECUTION_COMPLETE');self.assertEqual(r['feasibility'],'INFEASIBLE')
        self.assertEqual((r['comparison']['baseline_event_count'],r['comparison']['candidate_event_count']),(4,2))
        for side in ('baseline','candidate'):
            x=r[side];self.assertEqual(len(x['order_results']),40)
            self.assertTrue(all(o['state']=='DELIVERED' for o in x['order_results']))
            self.assertEqual(len(x['milestones']),40);self.assertEqual(x['task_order'],p['task_order'])
            a=audit_pairs(x,p['detector_config'],end=p['window']['end']);self.assertEqual(a['status'],'PASS');self.assertEqual(a['pair_count'],190)
        self.assertEqual(r['candidate']['milestones']['T-A2']['task_start'],130)
        self.assertEqual(len(r['candidate']['motion_evidence']['T-A2']['node_mapping']),4)

    def test_independent_resource_reference_and_ledger_complete(self):
        a=result()['candidate'];self.assertEqual(a['executed_resource_reference']['status'],'PASS')
        self.assertEqual(a['unreleased_resources'],[])
        acquire=sum(x['operation']=='ACQUIRE' for x in a['resource_ledger']);release=sum(x['operation']=='RELEASE' for x in a['resource_ledger'])
        self.assertEqual(acquire,release)

    def test_budget_aborts_without_full_detector_claim(self):
        for name in ('event_budget','point_budget'):
            r=result(name);self.assertEqual(r['feasibility'],'ABORTED');self.assertIsNone(r['candidate']['conflict_analysis'])
        p,c,r,b,l=fixture();l['wall_seconds']=1e-10;v=evaluate_vertical_plan(p,c,r,b,l)
        self.assertEqual(v['execution_status'],'ABORTED')
        # Independent budget truth: 20 successors with >=1800 simulated
        # flight seconds at <=2.5s derived cadence need >14000 nodes, over10000.
        p,c,r,b,l=fixture('twenty_forty');p['window']['end']=r['window']['end']=3600
        frame=LocalFrame(0,0);east,north=frame.scales();drones={d['id']:d for d in p['drones']};cfg=Config(**p['detector_config'])
        for t in p['tasks']:
            if not t['predecessor_id']:continue
            home=t['home_position'];x,y,z=to_enu(home,cfg);drop=list(geographic(x+9000,y,z))
            t['dropoff_position']=drop
            travel=math.hypot((drop[0]-home[0])*east,(drop[1]-home[1])*north)/drones[t['drone_id']]['speed_mps']
            t['motion_knots']=[{'offset_seconds':at,'position':pos} for at,pos in ((0,home),(travel,drop),(travel+30,drop),(2*travel+30,home))]
        p,c,r=bind(p,c,r);seal_execution(c);v=evaluate_vertical_plan(p,c,r,b,l)
        self.assertEqual(v['execution_status'],'ABORTED');self.assertEqual(v['reasons'][0]['code'],'POINT_LIMIT')

    def test_readonly_repeated_and_canonical_input_order(self):
        p,c,r,b,l=fixture();frozen=copy.deepcopy((p,c,r,b,l));v=evaluate_vertical_plan(p,c,r,b,l)
        self.assertEqual(v,evaluate_vertical_plan(p,c,r,b,l));self.assertEqual((p,c,r,b,l),frozen)
        p['drones'].reverse();p['orders'].reverse();p['tasks'].reverse();r['stations'][0]['action_relationships'].reverse()
        self.assertEqual(v,evaluate_vertical_plan(p,c,r,b,l))

    def test_all_declared_synthetic_classifications(self):
        for name in NAMES:
            with self.subTest(name=name):
                v=result(name);self.assertEqual((v['execution_status'],v['feasibility']),EXPECTED[name])


if __name__=='__main__':unittest.main()
