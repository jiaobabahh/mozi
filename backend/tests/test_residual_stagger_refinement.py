import copy
import unittest

from algorithms.trajectory_conflicts import digest
from backend import fixed_plan_replay as p0
from backend.multi_task_staggering import Context
from backend.residual_stagger_refinement import RefinePolicy,make_request,refine,local_vectors,pareto,fingerprint
from experiments.residual_refinement_fixtures import fixture


class ResidualRefinementTests(unittest.TestCase):
    def inputs(self,name='two_clear'):
        original=fixture(name);ctx=Context(original);c=ctx.candidate({},candidate_id='FROZEN_SEED')
        baseline={'candidate':c,'result':ctx.evaluate(c)}
        return ctx,baseline,copy.deepcopy(baseline)

    def study(self,name='two_clear',policy=None):
        ctx,baseline,seed=self.inputs(name);q=make_request(ctx,seed,baseline,policy or RefinePolicy())
        return ctx,baseline,seed,q,refine(ctx,seed,baseline,q)

    def test_two_mission_zero_and_wait_truth(self):
        _,_,_,_,v=self.study()
        selected=v['selected']['result']
        self.assertEqual(selected['classification'],'PASS')
        self.assertEqual(selected['metrics']['conflicts'],0)
        self.assertEqual(selected['metrics']['total_wait_seconds'],4)
        self.assertEqual(selected['metrics']['completed_tasks'],4)

    def test_chain_times_explicit_no_double_delay(self):
        _,_,_,_,v=self.study();c=v['selected']['candidate'];ms=v['selected']['result']['execution']['milestones']
        self.assertEqual(c['fixed_schedule']['TA1']['wait_seconds'],2)
        self.assertEqual(c['fixed_schedule']['TA2']['wait_seconds'],2)
        self.assertEqual((ms['TA1']['task_start'],ms['TA2']['task_start']),(12,132))
        self.assertEqual(ms['TA1']['ready_at'],115)

    def test_third_new_conflict_not_accepted_as_pass(self):
        _,_,_,_,v=self.study('third_new')
        low=next(e for e in v['evaluated'] if e['move']=={'kind':'CHAIN_DELTA','target':'A','delta_seconds':2.0})
        self.assertEqual((low['metrics']['conflicts'],low['metrics']['total_wait_seconds']),(2,4))
        self.assertGreater(low['comparison_to_seed']['new_event_count'],0)
        self.assertNotEqual(low['classification'],'PASS')
        self.assertEqual((v['selected']['result']['metrics']['conflicts'],v['selected']['result']['metrics']['total_wait_seconds']),(0,8))

    def test_deadline_rejects_without_changing_order_fact(self):
        ctx,b,s=self.inputs('late');captured=[]
        refine(ctx,s,b,make_request(ctx,s,b,RefinePolicy()),on_result=lambda c,r,e,t:captured.append(r))
        bad=next(r for r in captured if any(e['code']=='DEADLINE_MISSED' for e in r['reasons']))
        order=next(o for o in bad['execution']['order_results'] if o['order_id']=='OA1')
        self.assertEqual((order['state'],order['late_delivered'],order['delivered_at']),('DELIVERED',True,93))
        self.assertEqual(bad['classification'],'REJECTED')

    def test_resource_atomic_failure_is_preserved(self):
        _,_,_,_,v=self.study('resource')
        bad=[e for e in v['evaluated'] if e['classification']=='REJECTED']
        self.assertTrue(any(any(r['code']=='CAPACITY_OR_MUTEX' for r in e['reasons']) for e in bad))
        self.assertTrue(all(e['metrics']['conflicts'] is None for e in bad))

    def test_locked_charging_not_moved(self):
        _,_,_,_,v=self.study('charge_locked')
        self.assertTrue(any(any(r['code']=='CHARGING_DEPENDENCY_NOT_READY' for r in e['reasons']) for e in v['evaluated']))
        self.assertEqual(v['selected']['candidate']['fixed_schedule']['TA2']['locked_charge'],{'start':113,'seconds':372.5})

    def test_no_improvement_not_impossibility(self):
        _,_,_,_,v=self.study('no_improvement')
        self.assertEqual(v['status'],'NO_IMPROVEMENT')
        self.assertEqual(v['stop_reason'],'NO_LOCAL_IMPROVEMENT')
        self.assertFalse(v['global_optimality_proven'])

    def test_originally_safe_no_trial(self):
        _,_,_,_,v=self.study('safe')
        self.assertEqual(v['unique_evaluations'],0)
        self.assertEqual(v['stop_reason'],'ZERO_CONFIRMED_PROXIMITY')

    def test_candidate_limit_preserves_best_and_reason(self):
        _,_,_,_,v=self.study(policy=RefinePolicy(max_candidates=1))
        self.assertEqual(v['stop_reason'],'CANDIDATE_LIMIT')
        self.assertEqual(v['unique_evaluations'],1)
        self.assertEqual(v['selected']['result']['metrics']['conflicts'],0)
        self.assertFalse(v['global_optimality_proven'])

    def test_search_wall_limit_does_not_execute_future_trial(self):
        _,_,_,_,v=self.study(policy=RefinePolicy(wall_seconds=1e-9))
        self.assertEqual(v['stop_reason'],'SEARCH_WALL_LIMIT')
        self.assertEqual(v['unique_evaluations'],0)

    def test_deterministic_input_and_result_fingerprints(self):
        ctx,b,s,q,v=self.study();before=digest([ctx.original,b,s,q])
        again=refine(ctx,s,b,q)
        self.assertEqual(v['result_fingerprint'],again['result_fingerprint'])
        self.assertEqual(before,digest([ctx.original,b,s,q]))

    def test_bad_request_binding_not_resealed(self):
        ctx,b,s,q,_=self.study();q['seed_result_fingerprint']='wrong';q['payload_fingerprint']=fingerprint(q)
        v=refine(ctx,s,b,q);self.assertEqual(v['status'],'UNVERIFIED')
        self.assertEqual(v['unique_evaluations'],0)

    def test_bad_saved_execution_checksum_rejected(self):
        ctx,b,s=self.inputs();q=make_request(ctx,s,b,RefinePolicy());s['result']['metrics']['conflicts']=0
        v=refine(ctx,s,b,q)
        self.assertEqual(v['reasons'][0]['code'],'REFERENCE_BINDING')

    def test_partial_and_unknown_seed_not_used(self):
        ctx,b,s=self.inputs();s['result']['execution']['coverage_status']='PARTIAL'
        s['result']['result_fingerprint']=digest({k:v for k,v in s['result'].items() if k!='result_fingerprint'})
        q=make_request(ctx,s,b,RefinePolicy());v=refine(ctx,s,b,q)
        self.assertEqual(v['reasons'][0]['code'],'REFERENCE_NOT_COMPLETE')

    def test_swap_only_wait_values_not_task_ownership(self):
        ctx,_,_=self.inputs();vector={tid:(2 if t['drone_id']=='A' else 4) for tid,t in ctx.tasks.items()}
        move,new=next((m,v) for m,v in local_vectors(ctx.plan,vector,'A',RefinePolicy()) if m['kind']=='CHAIN_SWAP')
        self.assertEqual([new[t] for t in ctx.plan['task_order']['A']],[4,4])
        self.assertEqual([new[t] for t in ctx.plan['task_order']['B']],[2,2])
        self.assertEqual(sum(vector.values()),sum(new.values()))
        self.assertEqual(ctx.tasks['TA1']['drone_id'],'A')

    def test_unequal_chain_swap_is_not_truncated(self):
        plan={'task_order':{'A':['A1','A2'],'B':['B1']}};vector={'A1':0,'A2':0,'B1':2}
        skipped=[m for m,v in local_vectors(plan,vector,'A',RefinePolicy()) if v is None]
        self.assertEqual(skipped,[{'kind':'CHAIN_SWAP','target':'A','donor':'B','skip':'UNEQUAL_CHAIN_LENGTH'}])

    def test_frontier_keeps_lower_wait_partial_candidate(self):
        entries=[{'candidate_fingerprint':k,'hard_constraints_pass':h,'metrics':{'conflicts':n,'total_wait_seconds':w}}
                 for k,n,w,h in [('seed',16,760,True),('cheap',4,756,True),('zero',0,760,True),('bad',0,700,False)]]
        self.assertEqual(pareto(entries),['cheap','zero'])

    def test_invalid_budget_rejected(self):
        for policy in (RefinePolicy(step_seconds=0),RefinePolicy(max_candidates=0),RefinePolicy(max_wait_seconds=121),
                       RefinePolicy(max_extra_total_seconds=-1),RefinePolicy(wall_seconds=601)):
            with self.assertRaises(p0.Rejection):policy.validate()

    def test_original_wait_vector_unchanged(self):
        ctx,b,s=self.inputs();old=copy.deepcopy(s['candidate']);q=make_request(ctx,s,b,RefinePolicy())
        refine(ctx,s,b,q);self.assertEqual(s['candidate'],old)


if __name__=='__main__':unittest.main()
