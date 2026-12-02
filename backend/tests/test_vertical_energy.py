import copy
import functools
import math
import unittest

from algorithms.trajectory_conflicts import digest
from backend.fixed_plan_replay import Rejection
from backend.vertical_fixed_plan import evaluate_vertical_plan
from backend.vertical_energy import build_curve,validate_model,evaluate_energy_plan,request_fingerprint
from experiments.vertical_energy_fixtures import fixture,new_synthetic,parameters
from experiments.fixed_plan_pair_audit import audit_pairs
from experiments.conflict_quality import geographic


def metering(kinds,positions,progress,times=None,params=None):
    times=times or list(range(len(positions)))
    nodes=[{'time':t,'position':p} for t,p in zip(times,positions)]
    phases=[{'kind':kind,'start':a,'end':b} for kind,a,b in zip(kinds,times,times[1:])]
    return build_curve(nodes,phases,progress,parameters() if params is None else params)


@functools.lru_cache(None)
def result(name='clear'):return evaluate_energy_plan(*fixture(name))


def hand_energy(original):
    # Independent closed-form reference: A has2 equal20s horizontal legs,
    # 2 climbs+2 descents, endpoints at sqrt((R+100)^2+100^2)-R.
    h=math.hypot(6378137+100,100)-6378137
    d=next(v['speed_mps'] for v in original['plan']['drones'] if v['id']=='A')*40
    horizontal=d/1000*1.5;up=2*(110-h)*.02;down=2*(110-h)*.01
    return horizontal,up,down


class VerticalEnergyTests(unittest.TestCase):
    def test_same_horizontal_zero_vertical_is_percentage_points(self):
        curve=metering(['HORIZONTAL'],[[0,0,100],[.008983,0,100]],[0,1000])
        self.assertEqual(curve.at(1)['total_pp'],1.5)
        self.assertEqual(curve.at(1)['climb_pp'],0);self.assertEqual(curve.at(1)['descent_pp'],0)
        self.assertEqual(50-curve.at(1)['total_pp'],48.5)  # not49.25 from applying1.5% to50.

    def test_known_climb_ten_meters(self):
        c=metering(['CLIMB'],[[0,0,100],[0,0,110]],[0,0]);self.assertAlmostEqual(c.at(1)['total_pp'],.2)
        self.assertEqual(c.at(1)['horizontal_pp'],0)

    def test_known_descent_ten_meters_no_regeneration(self):
        c=metering(['DESCENT'],[[0,0,110],[0,0,100]],[0,0]);self.assertAlmostEqual(c.at(1)['total_pp'],.1)
        self.assertGreater(c.at(1)['total_pp'],0)

    def test_combined_independent_arithmetic_no_double_count(self):
        c=metering(['CLIMB','HORIZONTAL','DESCENT'],[[0,0,100],[0,0,110],[.008983,0,110],[.008983,0,100]],
            [0,0,1000,1000],[0,1,101,102])
        self.assertAlmostEqual(c.at(102)['total_pp'],1.8)
        self.assertAlmostEqual(c.at(51)['total_pp'],.95)  # 0.2 + half of1.5.
        self.assertAlmostEqual(c.at(.5)['total_pp'],.1)
        self.assertEqual(c.at(-1)['total_pp'],0);self.assertAlmostEqual(c.at(1000)['total_pp'],1.8)

    def test_curvature_drift_not_counted_as_vertical_maneuver(self):
        c=metering(['HORIZONTAL'],[list(geographic(0,0,100)),list(geographic(1000,0,100))],[0,1000])
        self.assertEqual(c.at(1)['climb_m'],0);self.assertEqual(c.at(1)['total_pp'],1.5)

    def test_unmodeled_sloping_successor_not_assumed_free(self):
        x,q,p=new_synthetic('unmodeled_slope');r=evaluate_energy_plan(x,q,p)
        self.assertEqual(r['feasibility'],'UNVERIFIED')
        self.assertEqual(r['reasons'][0]['code'],'ENERGY_MOTION_SCOPE_UNVERIFIED')

    def test_stationary_and_service_zero_are_explicit_assumptions(self):
        c=metering(['WAIT','DELIVERY_SERVICE'],[[0,0,100]]*3,[0,0,0],[0,20,50])
        self.assertEqual(c.at(50)['total_pp'],0)
        p=parameters();del p['stationary_pp_per_second']
        with self.assertRaises(Rejection):validate_model(p)
        p=parameters();p['service_pp_per_second']=.01
        with self.assertRaises(Rejection):validate_model(p)

    def test_missing_and_invalid_coefficients_no_default(self):
        for bad in (None,0,-1,True,float('nan'),float('inf')):
            p=parameters();p['climb_pp_per_m']=bad
            with self.subTest(value=bad),self.assertRaises(Rejection):validate_model(p)
        p=parameters();del p['descent_pp_per_m']
        with self.assertRaises(Rejection):validate_model(p)

    def test_version_provenance_units_and_original_rates(self):
        for key,bad in [('version','real_power_v2'),('source_kind','MEASURED_UAV'),('drain_unit','percent_of_current'),
            ('reserve_percent',24),('horizontal_pp_per_km',1.4),('charge_pp_per_second',.3),('descent_regeneration','YES')]:
            p=parameters();p[key]=bad
            with self.subTest(key=key),self.assertRaises(Rejection):validate_model(p)

    def test_invalid_motion_evidence_not_zero_cost(self):
        with self.assertRaises(Rejection):metering(['CLIMB'],[[0,0,110],[0,0,100]],[0,0])
        with self.assertRaises(Rejection):metering(['DESCENT'],[[0,0,110],[0,0,100]],[0,10])
        with self.assertRaises(Rejection):metering(['CLIMB'],[[0,0,100],[.01,0,110]],[0,0])
        with self.assertRaises(Rejection):metering(['WAIT'],[[0,0,100],[.01,0,100]],[0,10])
        with self.assertRaises(Rejection):metering(['HORIZONTAL'],[[0,0,100],[.01,0,100]],[0,10],[1,0])

    def test_clear_full_declared_model_constraints_and_hand_value(self):
        original,_,_=fixture();r=result();a=r['candidate'];h,u,d=hand_energy(original)
        self.assertEqual(r['feasibility'],'FEASIBLE');self.assertEqual(r['execution_status'],'EXECUTION_COMPLETE')
        self.assertAlmostEqual(a['synthetic_energy_accounting']['A']['total_pp'],h+u+d,places=9)
        self.assertAlmostEqual(a['energy_balance']['A']['final_percent'],50-h-u-d,places=9)
        for field in ('time_and_deadlines','energy_reserve','station_resources','full_trajectory_coverage','fixed_assignments','proximity'):
            self.assertEqual(a['constraint_summary'][field],'PASS',field)
        self.assertEqual(a['height_constraints'],'PASS');self.assertEqual(a['motion_node_checks']['status'],'PASS')
        self.assertEqual(r['comparison']['candidate_event_count'],0);self.assertEqual(r['comparison']['candidate_unknown_pair_seconds'],0)

    def test_original_geometry_services_and_timeline_unchanged(self):
        original,q,old=fixture();r=result()
        for side in ('baseline','candidate'):
            def geometry(v):return {did:[{k:x[k] for k in ('time','position','phase','task_id','order_id','attempt_id','order_state')} for x in rows]
                for did,rows in v['trajectories'].items()}
            self.assertEqual(geometry(r[side]),geometry(old[side]))
            self.assertEqual(r[side]['events'],old[side]['events'])
            self.assertTrue(all(math.isclose(x['seconds'],30,abs_tol=1e-8) for x in r[side]['service_checks']))

    def test_horizontal_sufficient_vertical_reserve_fails(self):
        x,q,p=new_synthetic('vertical_reserve');r=evaluate_energy_plan(x,q,p);a=r['candidate']
        self.assertEqual(r['feasibility'],'INFEASIBLE');self.assertEqual(a['simulation_time'],40)
        b=next(v for v in r['baseline']['energy_checks'] if v['checkpoint']=='TAKEOFF' and v['task_id']=='T-A')
        c=next(v for v in a['energy_checks'] if v['checkpoint']=='TAKEOFF')
        self.assertGreater(b['predicted_return_percent'],25);self.assertLess(c['predicted_return_percent'],25)
        self.assertAlmostEqual(a['energy_balance']['A']['final_percent'],25.9)  # stopped before flight, not a fabricated return.
        self.assertEqual(a['synthetic_energy_accounting']['A']['total_pp'],0)
        self.assertIsNone(a['conflict_analysis'])

    def test_initial_low_battery_not_recharged_or_reassigned(self):
        x,q,p=new_synthetic('initial_low');r=evaluate_energy_plan(x,q,p)
        self.assertEqual(r['feasibility'],'INFEASIBLE');self.assertEqual(r['candidate']['reasons'][0]['code'],'ENERGY_RESERVE_BREACH')
        self.assertFalse(any(e['kind']=='CHARGING_START' for e in r['candidate']['events']))

    def test_existing_charge_case_now_fails_known_reserve(self):
        r=result('charge_execute');self.assertEqual(r['previous_feasibility'],'UNVERIFIED')
        self.assertEqual(r['feasibility'],'INFEASIBLE');self.assertEqual(r['candidate']['simulation_time'],40)
        c=next(v for v in r['candidate']['energy_checks'] if v['checkpoint']=='TAKEOFF')
        self.assertAlmostEqual(c['predicted_return_percent'],24.9000564419752,places=8)
        self.assertIsNone(r['candidate']['conflict_analysis'])

    def test_chain_energy_inherited_and_fixed_start_kept(self):
        x,_,_=fixture('chain');r=result('chain');h,u,d=hand_energy(x)
        a=r['candidate'];self.assertEqual(r['feasibility'],'FEASIBLE')
        self.assertEqual(a['milestones']['T-A2']['task_start'],130)
        takeoff=next(v for v in a['energy_checks'] if v['checkpoint']=='TAKEOFF' and v['task_id']=='T-A2')
        self.assertAlmostEqual(takeoff['battery_percent'],50-h-u-d,places=8)
        self.assertAlmostEqual(a['energy_balance']['A']['final_percent'],50-2*h-u-d,places=8)

    def test_explicit_preflight_charge_and_full_conservation(self):
        x,q,p=new_synthetic('preflight_charge');r=evaluate_energy_plan(x,q,p);a=r['candidate'];h,u,d=hand_energy(x)
        self.assertEqual(r['feasibility'],'FEASIBLE')
        self.assertAlmostEqual(a['synthetic_energy_accounting']['A']['charged_pp'],.2)
        self.assertAlmostEqual(a['energy_balance']['A']['final_percent'],100-2*h-u-d,places=8)
        self.assertTrue(any(e['kind']=='CHARGING_COMPLETE' and e['time']==1 for e in a['events']))

    def test_fixed_full_charge_window_is_not_extended(self):
        x,q,p=new_synthetic('locked_full_charge');frozen=copy.deepcopy(x)
        r=evaluate_energy_plan(x,q,p);self.assertEqual(r['feasibility'],'INFEASIBLE')
        a=r['candidate'];self.assertEqual(a['simulation_time'],120)
        self.assertIn('CHARGING_MODEL_BREACH',a['constraint_failures'])
        check=next(v for v in a['energy_checks'] if v['checkpoint']=='CHARGING_START')
        self.assertGreater(check['required_full_charge_seconds'],check['planned_seconds'])
        self.assertEqual(x,frozen)

    def test_charging_resource_failure_preserved(self):
        x,q,p=new_synthetic('charging_capacity');r=evaluate_energy_plan(x,q,p)
        self.assertEqual(r['feasibility'],'INFEASIBLE');self.assertEqual(r['candidate']['simulation_time'],0)
        self.assertTrue(any(v['pool_id']=='C' and v['status']=='DENIED' for v in r['candidate']['resource_ledger']))

    def test_deadline_failure_still_late_delivered(self):
        r=result('deadline');self.assertEqual(r['feasibility'],'INFEASIBLE')
        a=next(v for v in r['candidate']['order_results'] if v['drone_id']=='A')
        self.assertEqual(a['state'],'DELIVERED');self.assertTrue(a['late_delivered']);self.assertGreater(a['delivered_at'],92)

    def test_third_drone_proximity_not_cured_by_energy_model(self):
        r=result('third_new');self.assertEqual(r['feasibility'],'INFEASIBLE')
        self.assertIn(['A','C'],r['comparison']['new_event_pairs'])

    def test_unknown_and_uncertified_height_stay_unverified(self):
        for name in ('height_certificate','unknown_motion'):
            r=result(name);self.assertEqual(r['feasibility'],'UNVERIFIED')
            self.assertEqual(r['candidate']['complete_energy_status'],'PASS')
        self.assertGreater(result('unknown_motion')['candidate']['conflict_analysis']['stats']['unknown_pair_seconds'],0)

    def test_missing_model_fields_api_unverified(self):
        x,q,p=fixture();del q['energy_model']['climb_pp_per_m'];q['payload_fingerprint']=request_fingerprint(q)
        r=evaluate_energy_plan(x,q,p);self.assertEqual(r['feasibility'],'UNVERIFIED');self.assertIsNone(r['candidate'])

    def test_input_model_and_previous_fingerprint_mismatch(self):
        x,q,p=fixture();q['energy_model']['climb_pp_per_m']=.03
        self.assertEqual(evaluate_energy_plan(x,q,p)['reasons'][0]['code'],'ENERGY_BINDING_MISMATCH')
        x,q,p=fixture();x['plan']['drones'][0]['battery_percent']=100
        self.assertEqual(evaluate_energy_plan(x,q,p)['feasibility'],'UNVERIFIED')
        x,q,p=fixture();p['resource_fingerprint']='wrong';q['previous_result_fingerprint']=digest(p);q['payload_fingerprint']=request_fingerprint(q)
        self.assertEqual(evaluate_energy_plan(x,q,p)['reasons'][0]['code'],'ENERGY_PARENT_EVIDENCE_MISMATCH')

    def test_bad_model_version_api_unverified(self):
        x,q,p=fixture();q['energy_model']['version']='v99';q['payload_fingerprint']=request_fingerprint(q)
        self.assertEqual(evaluate_energy_plan(x,q,p)['feasibility'],'UNVERIFIED')

    def test_repeated_results_input_readonly_and_timing_separate(self):
        x,q,p=fixture();before=copy.deepcopy((x,q,p));m={};a=evaluate_energy_plan(x,q,p,measurements=m)
        self.assertEqual(a,evaluate_energy_plan(x,q,p));self.assertEqual((x,q,p),before)
        self.assertGreater(m['total_seconds'],0);self.assertEqual(a,result())

    def test_model_off_preserves_legacy_null_output(self):
        x,q,previous=fixture();v=evaluate_vertical_plan(x['plan'],x['candidate'],x['resources'],x['source_bundle'],x['limits'])
        self.assertEqual(digest(v),digest(previous));self.assertEqual(v['feasibility'],'UNVERIFIED')
        self.assertIsNone(v['candidate']['vertical_additional_energy_percentage_points'])

    def test_twenty_all190_pairs_and_complete_energy(self):
        x,_,_=fixture('twenty');r=result('twenty');self.assertEqual(r['feasibility'],'FEASIBLE')
        for side in ('baseline','candidate'):
            audit=audit_pairs(r[side],x['plan']['detector_config'],end=x['plan']['window']['end'])
            self.assertEqual(audit['status'],'PASS');self.assertEqual(audit['pair_count'],190)
            self.assertAlmostEqual(audit['summed_counters']['known_pair_seconds'],38000)
            self.assertEqual(r[side]['complete_energy_status'],'PASS')

    def test_forty_task_conflicts_remain_infeasible(self):
        r=result('twenty_forty');self.assertEqual(r['feasibility'],'INFEASIBLE')
        self.assertEqual(r['execution_status'],'EXECUTION_COMPLETE')
        self.assertEqual((r['comparison']['baseline_event_count'],r['comparison']['candidate_event_count']),(4,2))
        self.assertEqual(len(r['candidate']['order_results']),40)
        self.assertEqual(r['candidate']['conflict_analysis']['stats']['candidate_pairs'],190)

    def test_budget_aborts_not_promoted(self):
        for name in ('event_budget','point_budget'):
            r=result(name);self.assertEqual(r['feasibility'],'ABORTED');self.assertEqual(r['execution_status'],'ABORTED')

    def test_wh_still_not_invented(self):
        a=result()['candidate'];self.assertIsNone(a['vertical_additional_energy_wh'])
        self.assertIn('SYNTHETIC',result()['scope']);self.assertIn('not measured',parameters()['reference'])


if __name__=='__main__':unittest.main()
