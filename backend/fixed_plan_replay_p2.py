"""P2 protocol for 3-5 synthetic UAVs; executes the verified P1 state machine.

Canonicalization applies only to ID sets, never causal sequences or coordinates.
No dispatcher, API, database, real flight action or monkey patch.
"""
import copy
import time

from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p1 as p1
from algorithms.trajectory_conflicts import digest, finite
from algorithms.predeparture_delay import _comparison

VERSION='fixed-plan-replay-p2-v1'
FORMAT='mozi-fixed-plan-p2-v1'
CANDIDATE_FORMAT='mozi-fixed-plan-candidate-p2-v1'
NORMALIZATION='id-sets-v1-sequences-preserved'
PROFILE={'formats':(VERSION,FORMAT,CANDIDATE_FORMAT),'min_drones':3,'max_drones':5}


def canonical_inputs(plan,candidate,resources):
    """Return copies; DO NOT re-seal or repair caller fingerprints."""
    p,c,r=copy.deepcopy((plan,candidate,resources))
    p0._require(all(isinstance(v,dict) for v in (p,c,r)),'INPUT_SCHEMA','Objects required')
    for field in ('drones','orders','tasks'):
        if isinstance(p.get(field),list):p[field].sort(key=lambda row:row['id'])
    if isinstance(p.get('assignments'),list):p['assignments'].sort(key=lambda row:row['task_id'])
    if isinstance(r.get('stations'),list):
        r['stations'].sort(key=lambda row:row['id'])
        for station in r['stations']:
            if isinstance(station.get('action_claims'),dict):
                for entries in station['action_claims'].values():
                    if isinstance(entries,list):entries.sort(key=lambda row:row['pool_id'])
            if isinstance(station.get('action_relationships'),list):
                for relation in station['action_relationships']:
                    relation['a'],relation['b']=sorted((relation['a'],relation['b']))
                    if isinstance(relation.get('shared_pool_ids'),list):relation['shared_pool_ids'].sort()
                station['action_relationships'].sort(key=lambda row:(row['a'],row['b']))
    return p,c,r


def evaluate_fixed_plan(plan,candidate,resource_model,limits=None,*,measurements=None):
    """Measurements are optional side-channel data, excluded from result hashes.

    Fatal execution errors globally stop that baseline/candidate independently.
    Late deliveries continue return for evidence, as in P1. Partial tracks never
    reach the fleet detector or become an all-flight zero-conflict assertion.
    """
    if isinstance(plan,dict) and plan.get('format') in (p0.PLAN_FORMAT,p1.FORMAT):
        return p1.evaluate_fixed_plan(plan,candidate,resource_model,limits)
    return _evaluate(plan,candidate,resource_model,limits,measurements=measurements,profile=PROFILE,
        version=VERSION,tag='synthetic_p2_execution',scope='EXPLICIT_SYNTHETIC_P2_ONLY_NOT_REAL_HISTORY_FEASIBILITY_OR_FLIGHT_SAFETY')


def _evaluate(plan,candidate,resource_model,limits,*,measurements,profile,version,tag,scope):
    """Shared versioned research orchestration; no plan repair or dispatch."""
    out={'schema_version':1,'execution_version':version,'normalization_version':NORMALIZATION,'status':'UNVERIFIED',
        'baseline':None,'candidate':None,'comparison':None,'reasons':[],
        tag:True,'full_delivery_runtime_resimulation':False,
        'failure_policy':'GLOBAL_STOP_ON_FATAL_FAILURE; LATE_DELIVERY_CONTINUES_FOR_RETURN_EVIDENCE'}
    try:
        p0._require(measurements is None or isinstance(measurements,dict),'INPUT_SCHEMA','Measurements side channel must be a dictionary')
        limits=copy.deepcopy(p0.LIMITS) if limits is None else dict(limits)
        p0._require(set(limits)==set(p0.LIMITS) and all(finite(v) and 0<v<=p0.LIMITS[k] for k,v in limits.items()) and
            all(type(limits[k]) is int for k in ('max_events','max_output_points')),'INVALID_LIMITS','Bounded P1 budgets required')
        deadline=time.perf_counter()+limits['wall_seconds']
        validation_started=time.perf_counter() if measurements is not None else None
        plan,candidate,resource_model=canonical_inputs(plan,candidate,resource_model)
        config,drones,orders,tasks,ph,ch,rh=p1._validate(plan,candidate,resource_model,limits,profile=profile)
        if measurements is not None:measurements['validation_seconds']=time.perf_counter()-validation_started
        out.update(plan_fingerprint=ph,candidate_fingerprint=ch,resource_fingerprint=rh,scenario_id=plan['scenario_id'],seed=plan['seed'],
            fleet_size=len(drones),task_count=len(tasks),assignment_fingerprint=plan['assignment_fingerprint'],
            trajectory_fingerprint=plan['trajectory_fingerprint'],
            trial_id=digest({'plan':ph,'candidate':ch,'resources':rh,'limits':limits,'version':version}))
        for label,waits,charges in [('baseline',{tid:0 for tid in tasks},{tid:t['charge'] for tid,t in tasks.items()}),
                ('candidate',candidate['wait_seconds_by_task'],candidate['charge_windows_by_task'])]:
            metrics={} if measurements is not None else None
            began=time.perf_counter() if metrics is not None else None
            result=p1._execute(plan,drones,orders,tasks,resource_model,waits,charges,config,limits,deadline,
                scope=scope,measurements=metrics)
            if profile.get('check_deadline_after_execute') and time.perf_counter()>deadline:
                # P3 can spend significant time in a single detector call.
                # Cooperative budget cannot interrupt it, but must not accept
                # a late return as COMPLETE. Legacy profiles keep their results.
                result['execution_status']='ABORTED'
                result['reasons'].append({'code':'POST_EXECUTION_WALL_LIMIT','message':'Execution/detection returned after wall budget'})
                result['declared_model_constraints_satisfied']=False
            if metrics is not None:
                metrics['execution_seconds']=time.perf_counter()-began
                metrics.setdefault('detector_seconds',None)
                measurements[label]=metrics
            result['coverage_status']='FULL' if result['conflict_analysis'] is not None else 'PARTIAL' if result['events'] else 'NOT_EXECUTED'
            result['fleet_pair_count']=len(drones)*(len(drones)-1)//2
            out[label]=result
        out['status']=out['candidate']['execution_status'];out['reasons']=out['candidate']['reasons']
        out['declared_schedule_changes']=[{'task_id':tid,'baseline_start':tasks[tid]['task_start'],
            'candidate_start':tasks[tid]['task_start']+candidate['wait_seconds_by_task'][tid],
            'baseline_charge':copy.deepcopy(tasks[tid]['charge']),'candidate_charge':copy.deepcopy(candidate['charge_windows_by_task'][tid]),
            'reason':candidate['change_reasons_by_task'][tid]} for tid in sorted(tasks)]
        if all(out[k]['coverage_status']=='FULL' for k in ('baseline','candidate')):
            out['comparison']=_comparison(out['baseline']['conflict_analysis'],out['candidate']['conflict_analysis'])
            out['comparison'].update(resource_comparable=all(out[k]['resource_reference']['status']=='PASS' for k in ('baseline','candidate')),
                order_denominator=len(orders),total_declared_delay_seconds=sum(candidate['wait_seconds_by_task'].values()),
                on_time_before=sum(r['state']=='DELIVERED' and not r['late_delivered'] for r in out['baseline']['order_results']),
                on_time_after=sum(r['state']=='DELIVERED' and not r['late_delivered'] for r in out['candidate']['order_results']))
    except p0.Rejection as e:out['status']=e.status;out['reasons']=[{'code':e.code,'message':str(e)}]
    except (KeyError,TypeError,ValueError,IndexError,AttributeError,OverflowError) as e:
        out['status']='UNVERIFIED';out['reasons']=[{'code':'INPUT_SCHEMA','message':str(e)}]
    return out
