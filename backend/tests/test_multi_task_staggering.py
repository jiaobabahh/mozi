import copy
import unittest
from unittest.mock import patch

from algorithms.trajectory_conflicts import digest
from backend import fixed_plan_replay as p0
from backend.multi_task_staggering import Context, SearchPolicy, search, fingerprint, vector_identity
from experiments.multi_stagger_fixtures import fixture
from experiments.fixed_plan_pair_audit import audit_pairs


class MultiTaskStaggerTests(unittest.TestCase):
    def case(self,name):
        original,waits,_=fixture(name);ctx=Context(original)
        b=ctx.evaluate(ctx.candidate({}));c=ctx.candidate(waits)
        return ctx,b,ctx.evaluate(c,b),c

    def test_both_drones_adjusted(self):
        _,b,v,_=self.case('two_adjusted')
        self.assertEqual(b['metrics']['conflicts'],4)
        self.assertEqual(v['classification'],'PASS')
        self.assertEqual(v['metrics']['conflicts'],0)
        self.assertEqual(v['metrics']['total_wait_seconds'],12)

    def test_three_related_pairs(self):
        _,b,v,_=self.case('three_related')
        self.assertEqual(b['metrics']['conflicts'],12)
        self.assertEqual(v['classification'],'PASS')
        self.assertEqual(v['metrics']['pairs'],3)

    def test_both_missions_explicit_times(self):
        _,_,v,_=self.case('two_missions');ms=v['execution']['milestones']
        self.assertEqual([ms[t][k] for t,k in [('TA1','task_start'),('TA2','task_start'),
            ('TA1','delivered_at'),('TA2','delivered_at'),('TA2','station_arrival'),('TA2','turnaround_complete')]],
            [12,134,93,215,235,237])

    def test_no_implicit_successor_repair(self):
        _,_,v,c=self.case('tight_chain')
        self.assertEqual(v['classification'],'REJECTED')
        self.assertEqual(v['execution']['reasons'][0]['code'],'DEPENDENCY_NOT_READY')
        self.assertEqual(c['fixed_schedule']['TA2']['candidate_task_start'],113)
        self.assertIsNone(v['execution']['conflict_analysis'])

    def test_explicit_successor_half_open_handoff(self):
        _,_,v,_=self.case('explicit_chain')
        self.assertEqual(v['metrics']['completed_tasks'],4)
        self.assertEqual(v['execution']['milestones']['TA2']['task_start'],115)
        self.assertEqual(v['execution']['milestones']['TA1']['ready_at'],115)
        self.assertTrue(v['metrics']['ledger_complete'])

    def test_capacity_failure_preserves_partial_evidence(self):
        _,_,v,_=self.case('wait_blocks_takeoff')
        self.assertEqual(v['classification'],'REJECTED')
        self.assertTrue(any(x['status']=='DENIED' for x in v['execution']['resource_ledger']))
        self.assertIsNone(v['metrics']['conflicts'])

    def test_waiting_capacity_not_infinite(self):
        _,_,v,_=self.case('wait_capacity')
        self.assertEqual(v['classification'],'REJECTED')
        self.assertEqual(v['execution']['simulation_time'],0)

    def test_third_drone_new_conflict_reported(self):
        _,b,v,_=self.case('third_new')
        self.assertTrue(v['comparison']['new_event_count']>0)
        self.assertIn(['A','C'],v['comparison']['new_event_pairs'])
        self.assertNotEqual(v['classification'],'PASS')

    def test_late_retains_actual_delivery(self):
        _,_,v,_=self.case('late')
        self.assertEqual(v['classification'],'REJECTED')
        o=next(o for o in v['execution']['order_results'] if o['order_id']=='OA1')
        self.assertEqual((o['state'],o['late_delivered'],o['delivered_at']),('DELIVERED',True,93))

    def test_no_energy_reset(self):
        _,_,v,_=self.case('low_energy')
        self.assertEqual(v['classification'],'REJECTED')
        self.assertTrue(any(r['code']=='ENERGY_RESERVE_BREACH' for r in v['reasons']))
        takeoffs=[r for r in v['execution']['energy_checks'] if r.get('task_id')=='TA2' and r['checkpoint']=='TAKEOFF']
        self.assertAlmostEqual(takeoffs[0]['predicted_return_percent'],24.9)

    def test_locked_charge_not_rebooked(self):
        _,_,v,c=self.case('charge_locked')
        self.assertEqual(v['classification'],'REJECTED')
        self.assertEqual(c['fixed_schedule']['TA2']['locked_charge'],{'start':113,'seconds':372.5})
        self.assertEqual(v['reasons'][0]['code'],'CHARGING_DEPENDENCY_NOT_READY')

    def test_multiple_independent_conflicts(self):
        _,b,v,_=self.case('independent_four')
        self.assertEqual((b['metrics']['conflicts'],v['metrics']['conflicts']),(8,0))
        self.assertEqual(v['classification'],'PASS')

    def test_missing_resources_unknown(self):
        original,_,_=fixture('missing_capacity')
        with self.assertRaises(p0.Rejection):Context(original)

    def test_fingerprint_mismatch_rejected(self):
        ctx,_,_,c=self.case('two_missions');c['parent_plan_fingerprint']='bad';c['payload_fingerprint']=fingerprint(c)
        self.assertEqual(ctx.evaluate(c)['reasons'][0]['code'],'PLAN_BINDING_MISMATCH')

    def test_missing_schedule_task_rejected(self):
        ctx,_,_,c=self.case('two_missions');del c['fixed_schedule']['TA2'];c['payload_fingerprint']=fingerprint(c)
        self.assertEqual(ctx.evaluate(c)['reasons'][0]['code'],'INCOMPLETE_TASK_CHAIN')

    def test_wrong_task_owner_rejected(self):
        ctx,_,_,c=self.case('two_missions');c['fixed_schedule']['TA2']['drone_id']='B';c['payload_fingerprint']=fingerprint(c)
        self.assertEqual(ctx.evaluate(c)['reasons'][0]['code'],'TASK_OWNERSHIP')

    def test_duplicate_adjustment_rejected(self):
        ctx,_,_,c=self.case('two_missions');c['adjustments'].append(copy.deepcopy(c['adjustments'][0]));c['payload_fingerprint']=fingerprint(c)
        self.assertEqual(ctx.evaluate(c)['reasons'][0]['code'],'DUPLICATE_CONTROL')

    def test_negative_nonfinite_boolean_wait(self):
        ctx,_,_,_=self.case('two_missions')
        for value in (-1,121,True):
            c=ctx.candidate({'TA1':value})
            self.assertEqual(ctx.evaluate(c)['reasons'][0]['code'],'WAIT_RANGE')

    def test_input_and_geometry_unchanged(self):
        original,waits,_=fixture('two_missions');before=digest(original);ctx=Context(original)
        ctx.evaluate(ctx.candidate(waits));self.assertEqual(before,digest(original))
        self.assertEqual(ctx.plan['trajectory_fingerprint'],original['plan']['trajectory_fingerprint'])

    def test_repeated_execution_deterministic(self):
        ctx,_,v,c=self.case('two_missions')
        a=ctx.evaluate(c);b=ctx.evaluate(c);self.assertEqual(digest(a),digest(b))

    def test_independent_pair_audit(self):
        ctx,_,v,_=self.case('three_related')
        proof=audit_pairs(v['execution'],ctx.plan['detector_config'],end=ctx.plan['window']['end'])
        self.assertEqual((proof['status'],proof['pair_count']),('PASS',3))

    def test_search_no_intervention_when_safe(self):
        original,_,_=fixture('safe');result=search(Context(original),SearchPolicy())
        self.assertEqual(result['stop_reason'],'NO_CONFIRMED_CONFLICT')
        self.assertEqual(result['search_evaluations'],0)

    def test_search_deterministic_and_bounded(self):
        original,_,_=fixture('three_related');ctx=Context(original);policy=SearchPolicy(step_seconds=3,max_wait_seconds=6,max_candidates=4)
        a=search(ctx,policy);b=search(ctx,policy)
        self.assertEqual(a['result_fingerprint'],b['result_fingerprint'])
        self.assertEqual(a['selected']['result']['classification'],'PASS')
        self.assertLessEqual(a['search_evaluations'],4)

    def test_search_no_improvement_is_not_impossibility_proof(self):
        original,_,_=fixture('no_improvement');v=search(Context(original),SearchPolicy(max_candidates=1))
        self.assertEqual(v['selection_status'],'NO_IMPROVEMENT')
        self.assertEqual(v['stop_reason'],'CANDIDATE_LIMIT')
        self.assertFalse(v['global_optimality_proven'])

    def test_search_wall_stop(self):
        original,_,_=fixture('two_adjusted');v=search(Context(original),SearchPolicy(wall_seconds=1e-8))
        self.assertEqual(v['stop_reason'],'SEARCH_WALL_LIMIT')
        self.assertEqual(v['search_evaluations'],0)

    def test_execution_event_budget_aborts(self):
        original,_,_=fixture('two_adjusted');original['limits']['max_events']=1;ctx=Context(original)
        v=ctx.evaluate(ctx.candidate({}));self.assertEqual(v['classification'],'ABORTED')
        self.assertIsNone(v['metrics']['conflicts'])

    def test_policy_limits(self):
        for policy in (SearchPolicy(step_seconds=0),SearchPolicy(max_wait_seconds=121),SearchPolicy(max_candidates=0),SearchPolicy(wall_seconds=601)):
            with self.assertRaises(p0.Rejection):policy.validate()

    def test_unauthorized_extra_task_rejected(self):
        ctx,_,_,_=self.case('two_missions')
        with self.assertRaises(p0.Rejection):ctx.candidate({'NOT_A_TASK':2})

    def test_search_dedup_vector_identity(self):
        original,_,_=fixture('two_adjusted');v=search(Context(original),SearchPolicy(max_wait_seconds=2,max_candidates=8))
        fingerprints=[r['candidate_fingerprint'] for r in v['evaluated']]
        self.assertEqual(len(fingerprints),len(set(fingerprints)))

    def test_cache_key_normalizes_numeric_and_id_order(self):
        self.assertEqual(vector_identity({'TA':0,'TB':2}),vector_identity({'TB':2.0,'TA':0.0}))
        self.assertNotEqual(vector_identity({'TA':2}),vector_identity({'TA':4}))

    def test_context_mutation_is_not_resealed(self):
        ctx,_,_,c=self.case('two_missions');ctx.plan['orders'][0]['deadline_at']=10000
        self.assertEqual(ctx.evaluate(c)['reasons'][0]['code'],'CONTEXT_MUTATED')

    def test_motion_gap_rejected_not_sorted_or_filled(self):
        original,_,_=fixture('two_missions');original['plan']['tasks'][0]['motion_knots'].pop(1)
        # Even a newly signed geometry cannot turn an incomplete motion into
        # valid P3 input: the existing executor checks exact four-knot timing.
        from experiments.fixed_plan_p2_fixtures import bind
        p,_,r=bind(original['plan'],{},original['resources']);original.update(plan=p,resources=r)
        with self.assertRaises(p0.Rejection) as caught:Context(original)
        self.assertEqual(caught.exception.code,'TRAJECTORY_GAP')

    def test_source_bound_successor_wait_and_raw_nodes_retained(self):
        from experiments.robustness_fixtures import fixture as source_fixture
        data=source_fixture('chain_roomy_five',encoder_revision='v2-exact-declared-endpoint')
        before=digest(data)
        ctx=Context(data['original'],energy_parameters=data['request']['energy_model'])
        b=ctx.evaluate(ctx.candidate({}));v=ctx.evaluate(ctx.candidate({'T-A':2,'T-A2':4}),b)
        self.assertEqual(v['metrics']['completed_tasks'],6)
        self.assertEqual(v['execution']['milestones']['T-A2']['task_start'],147)
        for tid in ctx.tasks:
            old=b['execution']['motion_evidence'][tid]['nodes'];new=v['execution']['motion_evidence'][tid]['nodes']
            self.assertEqual([n['position'] for n in old],[n['position'] for n in new])
            self.assertEqual([n['id'] for n in old],[n['id'] for n in new])
        self.assertEqual(before,digest(data))

    def test_source_bound_missing_energy_not_defaulted(self):
        from experiments.robustness_fixtures import fixture as source_fixture
        data=source_fixture('safe_two',encoder_revision='v2-exact-declared-endpoint')
        with self.assertRaises(p0.Rejection) as caught:Context(data['original'])
        self.assertEqual(caught.exception.code,'ENERGY_PARAMETERS_MISSING')

    def test_source_input_gap_is_unverified(self):
        from experiments.robustness_fixtures import fixture as source_fixture
        data=source_fixture('gap_three',encoder_revision='v2-exact-declared-endpoint')
        with self.assertRaises(p0.Rejection) as caught:Context(data['original'],energy_parameters=data['request']['energy_model'])
        self.assertEqual(caught.exception.code,'SOURCE_CONTINUITY_UNVERIFIED')


if __name__=='__main__':unittest.main()
