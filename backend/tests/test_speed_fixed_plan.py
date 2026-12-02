import copy
import math
import unittest
from unittest.mock import patch

from backend.speed_fixed_plan import evaluate_speed_plan, candidate_fingerprint
from algorithms.trajectory_conflicts import digest
from experiments.speed_fixed_plan_fixtures import fixture, seal, TRUTH
from experiments.fixed_plan_pair_audit import audit_pairs


class SpeedFixedPlanTests(unittest.TestCase):
    def run_case(self,name='two_clear'):
        p,c,r,l=fixture(name);return evaluate_speed_plan(p,c,r,l)

    def test_two_clear_enters_actual_event_clock_and_passes(self):
        r=self.run_case();self.assertEqual((r['status'],r['evaluation']),('COMPLETE','PASS'))
        self.assertEqual((len(r['baseline']['conflict_analysis']['events']),len(r['candidate']['conflict_analysis']['events'])),(2,0))
        a=r['candidate']
        for k,v in TRUTH['speed08'].items():self.assertAlmostEqual(a['milestones']['TA1'][k],v)
        self.assertTrue(a['declared_model_constraints_satisfied'])
        self.assertTrue(all(s['seconds']==30 for s in a['service_checks']))
        self.assertEqual(a['resource_reference']['status'],'PASS');self.assertEqual(a['executed_resource_reference']['status'],'PASS')

    def test_motion_coordinates_preserved_and_executed_at_correct_times(self):
        p,c,r,l=fixture();result=evaluate_speed_plan(p,c,r,l)['candidate']
        evidence=result['execution_model']['task_motion_evidence']['TA1']['node_mapping']
        source=next(t for t in p['tasks'] if t['id']=='TA1')['motion_knots']
        self.assertEqual([x['position'] for x in evidence],[x['position'] for x in source])
        self.assertEqual([x['execution_offset_seconds'] for x in evidence],[0,25,55,80])
        samples=result['trajectories']['A']
        for at,pos in ((41,source[0]['position']),(66,source[1]['position']),(96,source[2]['position']),(121,source[3]['position'])):
            self.assertEqual(next(x['position'] for x in samples if x['time']==at),pos)
        motion=result['execution_model']['task_motion_evidence']['TA1'];self.assertEqual(motion['execution_speed_mps'],8)
        at45=next(x for x in samples if x['time']==45)
        self.assertAlmostEqual(at45['distance_m'],32);self.assertAlmostEqual(at45['battery_percent'],49.952)
        self.assertTrue(all(a['time']<b['time'] for a,b in zip(samples,samples[1:])))

    def test_identity_candidate_has_same_full_execution_as_baseline(self):
        r=self.run_case('identity')
        a,b=(copy.deepcopy(r[k]) for k in ('baseline','candidate'))
        a.pop('execution_model');b.pop('execution_model');self.assertEqual(a,b)
        self.assertEqual(r['status'],'COMPLETE');self.assertEqual(r['evaluation'],'REJECTED')

    def test_deadline_failure_keeps_delivered_order(self):
        r=self.run_case('deadline');self.assertEqual((r['status'],r['evaluation']),('FAILED','REJECTED'))
        a=next(x for x in r['candidate']['order_results'] if x['order_id']=='OA1')
        self.assertEqual(a['state'],'DELIVERED');self.assertEqual(a['delivered_at'],96);self.assertTrue(a['late_delivered'])
        self.assertEqual(r['candidate']['coverage_status'],'FULL')

    def test_third_party_rejected_even_when_execution_complete(self):
        r=self.run_case('third_new');self.assertEqual((r['status'],r['evaluation']),('COMPLETE','REJECTED'))
        self.assertIn(['A','C'],r['comparison']['new_event_pairs'])
        self.assertGreater(r['comparison']['new_event_count'],0)

    def test_chain_inherits_actual_energy_and_fixed_start(self):
        r=self.run_case('chain');a=r['candidate'];self.assertEqual(r['evaluation'],'PASS')
        self.assertEqual(a['milestones']['TA2']['task_start'],130)
        self.assertEqual(a['milestones']['TA2']['delivered_at'],216)
        self.assertEqual(a['milestones']['TA2']['turnaround_complete'],243)
        self.assertAlmostEqual(a['energy_balance']['A']['final_percent'],48.8)
        checks=[x for x in a['energy_checks'] if x['task_id']=='TA2' and x['checkpoint']=='TAKEOFF']
        self.assertAlmostEqual(checks[0]['battery_percent'],49.4)

    def test_early_successor_is_not_silently_moved(self):
        r=self.run_case('chain_early');self.assertEqual(r['status'],'FAILED')
        self.assertIn('DEPENDENCY_NOT_READY',[x['code'] for x in r['reasons']])
        self.assertEqual(r['candidate']['coverage_status'],'NOT_EXECUTED')

    def test_explicit_new_successor_offset_is_separate_candidate(self):
        p,c,res,l=fixture('chain_early');p2,c2,res2,l2=fixture('chain_explicit')
        self.assertEqual(p,p2);self.assertEqual(res,res2);self.assertNotEqual(candidate_fingerprint(c),candidate_fingerprint(c2))
        r=evaluate_speed_plan(p2,c2,res2,l2);self.assertEqual(r['evaluation'],'PASS')
        self.assertEqual(r['candidate']['milestones']['TA2']['task_start'],123)

    def test_locked_charge_cannot_move_itself_after_late_landing(self):
        r=self.run_case('charge_locked');self.assertEqual(r['status'],'FAILED')
        self.assertEqual(r['candidate']['reasons'][0]['code'],'CHARGING_DEPENDENCY_NOT_READY')

    def test_explicit_charge_recomputed_in_real_clock_and_resources(self):
        r=self.run_case('charge_explicit');a=r['candidate'];self.assertEqual(r['evaluation'],'PASS')
        self.assertEqual(a['milestones']['TA1']['ready_at'],495.5)
        self.assertEqual(a['milestones']['TA2']['task_start'],495.5)
        self.assertAlmostEqual(a['energy_balance']['A']['charged_percentage_points'],74.5)
        self.assertAlmostEqual(a['energy_balance']['A']['final_percent'],99.4)
        booking=next(x for x in a['executed_reservations'] if x['action']=='charging')
        self.assertEqual((booking['start'],booking['end']),(123,495.5))
        self.assertAlmostEqual(a['energy_balance']['A']['conservation_error_percentage_points'],0,places=7)

    def test_low_energy_not_reset_per_task(self):
        r=self.run_case('low_energy');self.assertEqual(r['status'],'FAILED')
        self.assertIn('ENERGY_RESERVE_BREACH',[x['code'] for x in r['reasons']])

    def test_all_resource_competitions_have_atomic_failure_evidence(self):
        for name,at in TRUTH['resource_failures'].items():
            r=self.run_case(name);self.assertEqual(r['status'],'FAILED',name)
            denies=[x for x in r['candidate']['resource_ledger'] if x['status']=='DENIED']
            self.assertTrue(denies,name);self.assertTrue(all(x['time']==at for x in denies),name)
            self.assertTrue(all(x['occupied_after']==x['occupied_before'] for x in denies))

    def test_candidate_landing_and_pad_resource_fail_after_baseline_success(self):
        for name in ('landing_capacity','pad_capacity'):
            r=self.run_case(name);self.assertEqual(r['baseline']['execution_status'],'COMPLETE')
            self.assertEqual(r['candidate']['execution_status'],'FAILED')
            self.assertEqual(r['candidate']['coverage_status'],'PARTIAL')
            self.assertIsNone(r['candidate']['conflict_analysis'])

    def test_retimed_half_open_pad_release_before_next_acquire(self):
        r=self.run_case('pad_boundary');self.assertEqual(r['evaluation'],'PASS')
        rows=[x for x in r['candidate']['resource_ledger'] if x['time']==122 and x['pool_id']=='PAD']
        self.assertEqual([x['operation'] for x in rows],['RELEASE','ACQUIRE'])
        self.assertEqual([(x['occupied_before'],x['occupied_after']) for x in rows],[(1,0),(0,1)])

    def test_unknown_is_not_passed(self):
        r=self.run_case('unknown');self.assertEqual(r['status'],'UNVERIFIED')
        self.assertEqual(r['evaluation'],'UNVERIFIED');self.assertTrue(r['candidate']['conflict_analysis']['unknown'])

    def test_bad_or_missing_evidence_never_executes(self):
        for name in ('missing_energy','missing_chain','gap','unsupported','bad_fingerprint'):
            r=self.run_case(name);self.assertEqual(r['status'],'UNVERIFIED',name)
            self.assertEqual(r['evaluation'],'UNVERIFIED');self.assertIsNone(r['candidate'])

    def test_wrong_drone_and_source_bindings_refused(self):
        for field in ('parent_plan_fingerprint','trajectory_fingerprint','resource_model_fingerprint'):
            p,c,r,l=fixture();c[field]='wrong';seal(c)
            self.assertEqual(evaluate_speed_plan(p,c,r,l)['status'],'UNVERIFIED')
        p,c,r,l=fixture();c['speed_by_task']['TA1']['drone_id']='B';seal(c)
        self.assertEqual(evaluate_speed_plan(p,c,r,l)['reasons'][0]['code'],'SPEED_TASK_OWNERSHIP')

    def test_original_invalid_fingerprint_is_never_repaired(self):
        p,c,r,l=fixture();p['trajectory_fingerprint']='bad';c['parent_plan_fingerprint']=digest(p);seal(c)
        result=evaluate_speed_plan(p,c,r,l);self.assertEqual(result['status'],'UNVERIFIED')
        self.assertIsNone(result['baseline'])

    def test_illegal_speeds_and_incomplete_task_vectors(self):
        for scale in (.6,1.1,True,float('nan')):
            p,c,r,l=fixture();c['speed_by_task']['TA1']['scale']=scale
            if finite_json(scale):seal(c)
            self.assertEqual(evaluate_speed_plan(p,c,r,l)['status'],'UNVERIFIED')
        p,c,r,l=fixture('chain');del c['speed_by_task']['TA2'];seal(c)
        self.assertEqual(evaluate_speed_plan(p,c,r,l)['reasons'][0]['code'],'INCOMPLETE_TASK_CHAIN')

    def test_event_and_point_budgets_abort(self):
        for name in ('event_budget','point_budget'):
            r=self.run_case(name);self.assertEqual(r['status'],'ABORTED')
            self.assertNotEqual(r['evaluation'],'PASS')

    def test_wall_budget_cannot_be_raised(self):
        p,c,r,l=fixture();l['wall_seconds']=120
        self.assertEqual(evaluate_speed_plan(p,c,r,l)['reasons'][0]['code'],'INVALID_LIMITS')

    def test_post_detection_deadline_is_aborted(self):
        # Real detector still runs; only clock reading advances after its return.
        from backend import speed_fixed_plan as api
        clock=[0.]
        actual=api.p1.detect
        def detect_then_advance(*a,**kw):
            result=actual(*a,**kw);clock[0]=100.;return result
        p,c,r,l=fixture()
        with patch.object(api.time,'perf_counter',side_effect=lambda:clock[0]),patch.object(api.p1,'detect',side_effect=detect_then_advance):
            result=evaluate_speed_plan(p,c,r,l)
        self.assertEqual(result['status'],'ABORTED');self.assertNotEqual(result['evaluation'],'PASS')

    def test_repeats_input_readonly_and_optional_timing_sidechannel(self):
        p,c,r,l=fixture('chain');original=copy.deepcopy((p,c,r,l));metrics={}
        a=evaluate_speed_plan(p,c,r,l,measurements=metrics)
        self.assertEqual(a,evaluate_speed_plan(p,c,r,l));self.assertEqual((p,c,r,l),original)
        self.assertGreater(metrics['candidate']['event_seconds'],0)
        self.assertGreater(metrics['candidate']['detector_seconds'],0)

    def test_twenty_forty_complete_and_all_190_pairs(self):
        p,c,res,l=fixture('twenty');r=evaluate_speed_plan(p,c,res,l)
        self.assertEqual(r['evaluation'],'PASS')
        self.assertEqual((r['comparison']['baseline_event_count'],r['comparison']['candidate_event_count']),(4,0))
        for side in ('baseline','candidate'):
            a=r[side];self.assertEqual(len(a['order_results']),40);self.assertEqual(len(a['executed_reservations']),140)
            self.assertTrue(all(x['state']=='DELIVERED' for x in a['order_results']))
            audit=audit_pairs(a,p['detector_config'],end=280)
            self.assertEqual(audit['status'],'PASS');self.assertEqual(audit['pair_count'],190)
            self.assertTrue(all(row['match'] for row in audit['pairs']))

    def test_public_p3_does_not_accept_or_silently_upgrade_speed_protocol(self):
        from backend.fixed_plan_replay_p3 import evaluate_fixed_plan
        p,c,r,l=fixture()
        old=evaluate_fixed_plan(p,c,r,l)
        self.assertEqual(old['status'],'UNVERIFIED');self.assertIsNone(old['baseline'])

    def test_id_set_reordering_keeps_bindings_and_execution_deterministic(self):
        p,c,r,l=fixture('chain');a=evaluate_speed_plan(p,c,r,l)
        for key in ('drones','orders','tasks','assignments'):p[key].reverse()
        p['task_order']=dict(reversed(list(p['task_order'].items())))
        for entries in r['stations'][0]['action_claims'].values():entries.reverse()
        self.assertEqual(a,evaluate_speed_plan(p,c,r,l))

    def test_incomplete_invalid_baseline_cannot_certify_relative_candidate(self):
        p,c,r,l=fixture('takeoff_capacity')
        # Explicit submitted start change, not auto resource waiting; this is a
        # negative comparability check, not a combined-strategy experiment.
        c['start_offsets_by_task']['TB1']=1;seal(c)
        value=evaluate_speed_plan(p,c,r,l)
        self.assertEqual(value['baseline']['execution_status'],'FAILED')
        self.assertEqual(value['candidate']['execution_status'],'COMPLETE')
        self.assertEqual(value['evaluation'],'UNVERIFIED')


def finite_json(value):return isinstance(value,(int,float)) and math.isfinite(value)

if __name__=='__main__':unittest.main()
