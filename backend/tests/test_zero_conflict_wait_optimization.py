import copy
import unittest

from algorithms.trajectory_conflicts import digest
from backend import fixed_plan_replay as p0
from backend.multi_task_staggering import Context
from backend.zero_conflict_wait_optimization import (CostPolicy,make_request,optimize,EvaluationSession,
    RejectionPreview,acceptable,fingerprint,neighborhood)
from experiments.multi_stagger_fixtures import fixture


class ZeroWaitCostTests(unittest.TestCase):
    def inputs(self):
        original,_,_=fixture('two_missions');ctx=Context(original)
        zero=ctx.candidate({},candidate_id='ORIGINAL');baseline={'candidate':zero,'result':ctx.evaluate(zero)}
        c=ctx.candidate({'TA1':4,'TA2':4},candidate_id='ZERO_SEED')
        seed={'candidate':c,'result':ctx.evaluate(c,baseline['result'])}
        return ctx,seed,baseline

    def test_zero_constraint_reduces_cost_and_matches_plain(self):
        ctx,s,b=self.inputs();q=make_request(ctx,s,b,CostPolicy(max_proposals=64))
        plain=optimize(ctx,s,b,q,optimized=False);fast=optimize(ctx,s,b,q)
        self.assertEqual(plain['decision_fingerprint'],fast['decision_fingerprint'])
        self.assertEqual(fast['selected']['result']['metrics']['total_wait_seconds'],4)
        self.assertEqual(fast['selected']['result']['metrics']['conflicts'],0)
        self.assertTrue(acceptable(fast['selected']['result'],ctx))

    def test_shortening_wait_cannot_accept_new_conflict(self):
        ctx,s,b=self.inputs();q=make_request(ctx,s,b,CostPolicy())
        v=optimize(ctx,s,b,q)
        bad=[p for p in v['proposals'] if p.get('full_result') and p['full_result']['metrics']['conflicts']]
        self.assertTrue(bad)
        self.assertTrue(all(not p['accepted'] for p in bad))

    def test_explicit_single_task_and_chain_adjustments(self):
        ctx,s,b=self.inputs();v=optimize(ctx,s,b,make_request(ctx,s,b,CostPolicy()))
        kinds={p['move']['kind'] for p in v['proposals']}
        self.assertTrue({'TASK_REDUCTION','CHAIN_REDUCTION','SUFFIX_REDUCTION','PAIR_TRANSFER',
            'CHAIN_SWAP','INTRA_CHAIN_REBALANCE'}<=kinds)
        ms=v['selected']['result']['execution']['milestones'];schedule=v['selected']['candidate']['fixed_schedule']
        for did in ('A','B'):
            self.assertEqual(ms['T'+did+'1']['task_start'],10+schedule['T'+did+'1']['wait_seconds'])
            self.assertEqual(ms['T'+did+'2']['task_start'],130+schedule['T'+did+'2']['wait_seconds'])
        # Either drone may receive the2s offset after a valid swap; the known
        # independent optimum of this1s grid is two missions *2s =4s total.
        self.assertEqual(v['selected']['result']['metrics']['total_wait_seconds'],4)

    def test_swap_changes_wait_values_not_owners(self):
        ctx,s,_=self.inputs();vector={t:r['wait_seconds'] for t,r in s['candidate']['fixed_schedule'].items()}
        swaps=[(m,v) for m,v in neighborhood(ctx.plan,vector,CostPolicy()) if m['kind']=='CHAIN_SWAP']
        self.assertTrue(swaps)
        self.assertTrue(all(sum(v.values())==sum(vector.values()) for _,v in swaps))
        self.assertEqual(ctx.tasks['TA1']['drone_id'],'A')

    def test_cache_hit_exact_result_and_copy_isolation(self):
        ctx,s,b=self.inputs();policy=CostPolicy();session=EvaluationSession(ctx,b,policy,True)
        vector={tid:float(r['wait_seconds']) for tid,r in s['candidate']['fixed_schedule'].items()}
        c=ctx.candidate(vector,candidate_id='REPEAT');before=digest(c)
        a,ta,reason=session.evaluate(c,vector,vector);self.assertIsNone(reason)
        expected=digest(a);a['metrics']['conflicts']=999
        again,tb,reason=session.evaluate(c,vector,vector)
        self.assertEqual(tb['path'],'FULL_CACHE');self.assertEqual(digest(again),expected)
        self.assertEqual(digest(c),before);self.assertEqual(session.counts['full_executions'],1)

    def test_cache_does_not_mix_different_candidate_bindings(self):
        ctx,s,b=self.inputs();session=EvaluationSession(ctx,b,CostPolicy(),True)
        vector={tid:r['wait_seconds'] for tid,r in s['candidate']['fixed_schedule'].items()}
        a=ctx.candidate(vector,candidate_id='ONE');c=ctx.candidate(vector,candidate_id='TWO')
        one,_,_=session.evaluate(a,vector,vector);two,timing,_=session.evaluate(c,vector,vector)
        self.assertEqual(timing['path'],'FULL_EXECUTION')
        self.assertEqual(two['candidate_fingerprint'],c['payload_fingerprint'])
        self.assertNotEqual(one['candidate_fingerprint'],two['candidate_fingerprint'])

    def test_cache_invalidated_by_model_or_budget_change(self):
        ctx,s,b=self.inputs();session=EvaluationSession(ctx,b,CostPolicy(),True)
        vector={tid:r['wait_seconds'] for tid,r in s['candidate']['fixed_schedule'].items()}
        ctx.limits['max_events']=100
        with self.assertRaises(p0.Rejection):session.evaluate(s['candidate'],vector,vector)

    def test_rejection_preview_deadline_is_prediction_not_order_mutation(self):
        original,_,_=fixture('late');ctx=Context(original);c=ctx.candidate({});b={'candidate':c,'result':ctx.evaluate(c)}
        gate=RejectionPreview(ctx,b,16);vector={tid:2 if tid.startswith('TA') else 0 for tid in ctx.tasks}
        reason=gate.reject(vector,{tid:0 for tid in ctx.tasks})
        self.assertEqual(reason['code'],'DEADLINE_MISSED');self.assertTrue(reason['actual_delivery_not_executed'])
        self.assertEqual(ctx.orders['OA1']['deadline_at'],92)

    def test_preview_current_task_shift_cannot_hide_successor_ready(self):
        original,_,_=fixture('explicit_chain');ctx=Context(original);c=ctx.candidate({});b={'candidate':c,'result':ctx.evaluate(c)}
        reason=RejectionPreview(ctx,b,16).reject({tid:2 if tid=='TA1' else 0 for tid in ctx.tasks},{tid:0 for tid in ctx.tasks})
        self.assertEqual(reason['code'],'DEPENDENCY_NOT_READY')

    def test_preview_resources_reject_atomically(self):
        original,_,_=fixture('wait_blocks_takeoff');ctx=Context(original);c=ctx.candidate({});b={'candidate':c,'result':ctx.evaluate(c)}
        reason=RejectionPreview(ctx,b,16).reject({tid:2 if tid.startswith('TA') else 0 for tid in ctx.tasks},{tid:0 for tid in ctx.tasks})
        self.assertEqual(reason['code'],'RESOURCE_REFERENCE_FAIL')
        self.assertTrue(reason['violations'])

    def test_source_bound_node_witness_matches_full_detector(self):
        from experiments.robustness_fixtures import fixture as source_fixture
        d=source_fixture('only_stagger_two',encoder_revision='v2-exact-declared-endpoint')
        ctx=Context(d['original'],energy_parameters=d['request']['energy_model']);c=ctx.candidate({});b={'candidate':c,'result':ctx.evaluate(c)}
        gate=RejectionPreview(ctx,b,16);vector={tid:0 for tid in ctx.tasks}
        reason=gate.reject(vector,{tid:2 if tid=='T-A' else 0 for tid in ctx.tasks})
        self.assertEqual(reason['code'],'KNOWN_NODE_PROXIMITY')
        self.assertTrue(any(list(e['pair'])==reason['pair'] and e['start']<=reason['time']<=e['end']
            for e in b['result']['execution']['conflict_analysis']['events']))

    def test_native_geometry_not_assumed_enu_linear(self):
        ctx,s,b=self.inputs();preview=RejectionPreview(ctx,b,16)
        self.assertEqual(preview.cells,{})

    def test_policy_budget_end_does_not_prove_optimality(self):
        ctx,s,b=self.inputs();v=optimize(ctx,s,b,make_request(ctx,s,b,CostPolicy(max_proposals=1)))
        self.assertEqual(v['stop_reason'],'PROPOSAL_LIMIT');self.assertFalse(v['global_optimality_proven'])
        self.assertTrue(acceptable(v['selected']['result'],ctx))

    def test_wall_budget_keeps_original_zero_seed(self):
        ctx,s,b=self.inputs();v=optimize(ctx,s,b,make_request(ctx,s,b,CostPolicy(wall_seconds=1e-9)))
        self.assertEqual(v['stop_reason'],'SEARCH_WALL_LIMIT')
        self.assertEqual(v['selected']['candidate'],s['candidate'])

    def test_repeat_input_readonly_and_decisions_deterministic(self):
        ctx,s,b=self.inputs();q=make_request(ctx,s,b,CostPolicy());before=digest([ctx.original,s,b,q])
        a=optimize(ctx,s,b,q);c=optimize(ctx,s,b,q)
        self.assertEqual(a['result_fingerprint'],c['result_fingerprint'])
        self.assertEqual(before,digest([ctx.original,s,b,q]))

    def test_nonzero_seed_rejected(self):
        ctx,_,b=self.inputs();q=make_request(ctx,b,b,CostPolicy());v=optimize(ctx,b,b,q)
        self.assertEqual(v['status'],'UNVERIFIED');self.assertEqual(v['reasons'][0]['code'],'ZERO_SEED_REQUIRED')

    def test_wrong_seed_checksum_not_repaired(self):
        ctx,s,b=self.inputs();q=make_request(ctx,s,b,CostPolicy());q['seed_result_fingerprint']='bad';q['payload_fingerprint']=fingerprint(q)
        self.assertEqual(optimize(ctx,s,b,q)['status'],'UNVERIFIED')

    def test_invalid_limits_rejected(self):
        for policy in (CostPolicy(step_seconds=0),CostPolicy(max_proposals=0),CostPolicy(max_wait_seconds=121),CostPolicy(full_cache_entries=100)):
            with self.assertRaises(p0.Rejection):policy.validate()


if __name__=='__main__':unittest.main()
