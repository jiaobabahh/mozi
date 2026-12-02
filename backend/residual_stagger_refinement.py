"""Task41: bounded local edits of an explicitly bound fixed wait timetable.

Every trial uses task40 Context.evaluate on the whole fleet. No runtime, new
motion law, dispatcher, rebooking, or hidden successor propagation.
"""
import copy
from dataclasses import asdict, dataclass
from fractions import Fraction
import time

from algorithms.predeparture_delay import _comparison
from algorithms.trajectory_conflicts import digest, finite
from backend import fixed_plan_replay as p0
from backend.multi_task_staggering import fingerprint as candidate_fingerprint, vector_identity

VERSION = 'residual-stagger-refinement-v1'
FORMAT = 'mozi-bound-local-wait-refinement-v1'
MOVES = 'EXPLICIT_WHOLE_CHAIN_GRID_DELTA_THEN_WAIT_VECTOR_SWAP'
require = p0._require


@dataclass(frozen=True)
class RefinePolicy:
    step_seconds: float = 2
    max_step_multiples: int = 2
    max_wait_seconds: float = 46
    max_extra_total_seconds: float = 16
    max_candidates: int = 48
    max_rounds: int = 3
    wall_seconds: float = 180

    def validate(self):
        require(finite(self.step_seconds) and 0 < self.step_seconds <= 10 and
                finite(self.max_wait_seconds) and self.step_seconds <= self.max_wait_seconds <= 120 and
                finite(self.max_extra_total_seconds) and 0 <= self.max_extra_total_seconds <= 120,
                'REFINEMENT_GRID', 'Finite explicit local wait bounds required')
        require(type(self.max_step_multiples) is int and 1 <= self.max_step_multiples <= 4 and
                type(self.max_candidates) is int and 1 <= self.max_candidates <= 128 and
                type(self.max_rounds) is int and 1 <= self.max_rounds <= 8 and
                finite(self.wall_seconds) and 0 < self.wall_seconds <= 600,
                'REFINEMENT_BUDGET', 'Bounded local enumeration required')


def fingerprint(request):
    return digest({k:v for k,v in request.items() if k != 'payload_fingerprint'})


def make_request(context, seed, baseline, policy):
    policy.validate()
    value = {'format':FORMAT,'version':VERSION,'context_fingerprint':context.context_hash,
        'seed_candidate_fingerprint':candidate_fingerprint(seed['candidate']),
        'seed_result_fingerprint':seed['result']['result_fingerprint'],
        'baseline_result_fingerprint':baseline['result']['result_fingerprint'],
        'policy':asdict(policy),'moves':MOVES,
        'authorization_reference':'TASK41_EXPLICIT_SYNTHETIC_LOCAL_WAITS_ONLY',
        'prior_controls_already_applied':False}
    value['payload_fingerprint'] = fingerprint(value)
    return value


def _record(context, record):
    require(isinstance(record,dict) and set(record)=={'candidate','result'},
            'REFERENCE_SCHEMA', 'Original candidate and complete saved execution required')
    waits = context._validate_candidate(record['candidate'])
    row=record['result']
    require(isinstance(row,dict) and row.get('context_fingerprint')==context.context_hash and
            row.get('candidate_fingerprint')==candidate_fingerprint(record['candidate']) and
            row.get('result_fingerprint')==digest({k:v for k,v in row.items() if k!='result_fingerprint'}),
            'REFERENCE_BINDING', 'Saved execution checksum, context or candidate differs')
    e=row.get('execution');m=row.get('metrics')
    require(e is not None and m is not None and e.get('coverage_status')=='FULL' and
            e.get('execution_status')=='COMPLETE' and row.get('hard_constraints_pass') is True and
            e.get('conflict_analysis') is not None and not e['conflict_analysis']['unknown'] and
            m['completed_tasks']==len(context.tasks) and m['pairs']==len(context.drones)*(len(context.drones)-1)//2,
            'REFERENCE_NOT_COMPLETE', 'No refinement from partial, failed, aborted or unknown execution')
    return waits


def targets(execution):
    """Most remaining incident events, then duration (9-decimal tie), then ID."""
    counts={};seconds={}
    for event in execution['conflict_analysis']['events']:
        for did in event['pair']:
            counts[did]=counts.get(did,0)+1
            seconds[did]=seconds.get(did,0.)+event['end']-event['start']
    return sorted(counts,key=lambda did:(-counts[did],-round(seconds[did],9),did))


def local_vectors(plan, current, target, policy):
    """Explicit vectors for all chain tasks. Swaps transfer values, NOT owners.

    No shortening of a longer chain to fit a donor: unequal lengths are skipped
    with evidence. The executor still rejects an early READY/charge timetable.
    """
    chain=plan['task_order'][target]
    for multiple in range(1,policy.max_step_multiples+1):
        for sign in (-1,1):
            delta=sign*multiple*Fraction(str(policy.step_seconds));v=dict(current)
            for tid in chain:v[tid]=float(Fraction(str(v[tid]))+delta)
            yield {'kind':'CHAIN_DELTA','target':target,'delta_seconds':float(delta)},v
    for donor in sorted(plan['task_order']):
        if donor==target:continue
        other=plan['task_order'][donor]
        if len(other)!=len(chain):
            yield {'kind':'CHAIN_SWAP','target':target,'donor':donor,'skip':'UNEQUAL_CHAIN_LENGTH'},None
            continue
        v=dict(current)
        for a,b in zip(chain,other):v[a],v[b]=current[b],current[a]
        yield {'kind':'CHAIN_SWAP','target':target,'donor':donor},v


def score(row, vector):
    m=row['metrics']
    return (m['conflicts'],round(m['conflict_pair_seconds'],9),m['total_wait_seconds'],
            tuple(vector[k] for k in sorted(vector)))


def hard_valid(row):
    return row.get('hard_constraints_pass') is True and row.get('classification')!='ABORTED' and \
        row.get('metrics',{}).get('coverage')=='FULL' and row['metrics']['unknown_pair_seconds']==0


def pareto(entries):
    """Descriptive event-count / total-wait frontier; no safety score."""
    eligible=[e for e in entries if e.get('hard_constraints_pass') and e.get('metrics')]
    def axes(e):return (e['metrics']['conflicts'],e['metrics']['total_wait_seconds'])
    return [e['candidate_fingerprint'] for e in eligible if not any(
        all(x<=y for x,y in zip(axes(a),axes(e))) and any(x<y for x,y in zip(axes(a),axes(e)))
        for a in eligible)]


def refine(context, seed, baseline, request, *, measurements=None, on_result=None):
    began=time.perf_counter();times=measurements if measurements is not None else {}
    out={'version':VERSION,'status':'UNVERIFIED','reasons':[],'evaluated':[],'rounds':[],
         'skipped':[],'unique_evaluations':0,'deduplicated':0,'stop_reason':None,
         'selected':None,'global_optimality_proven':False}
    try:
        require(isinstance(request,dict) and request.get('format')==FORMAT and request.get('version')==VERSION and
                request.get('payload_fingerprint')==fingerprint(request), 'REFINEMENT_BINDING', 'Request version/checksum differs')
        policy=RefinePolicy(**request['policy']);policy.validate()
        seed_waits=_record(context,seed);base_waits=_record(context,baseline)
        require(all(v==0 for v in base_waits.values()),'BASELINE_NOT_ORIGINAL','Baseline must have no added waits')
        require(request==make_request(context,seed,baseline,policy),
                'REFINEMENT_BINDING','Wrong seed, original baseline, context, policy or duplicate-control declaration')
        require(all(v<=policy.max_wait_seconds for v in seed_waits.values()),'REFINEMENT_GRID','Seed exceeds local absolute bound')
        out.update(request_fingerprint=fingerprint(request),context_fingerprint=context.context_hash,
            seed_candidate_fingerprint=candidate_fingerprint(seed['candidate']),seed_result_fingerprint=seed['result']['result_fingerprint'])
        times['binding_seconds']=time.perf_counter()-began
        deadline=began+policy.wall_seconds;initial_total=sum(seed_waits.values())
        current=seed['result'];current_vector=dict(seed_waits);selected=seed
        seen={vector_identity(seed_waits)}
        for round_index in range(policy.max_rounds):
            order=targets(current['execution'])
            if not order:out['stop_reason']='ZERO_CONFIRMED_PROXIMITY';break
            target=order[0];best=current;best_vector=current_vector;best_record=selected
            round_row={'round':round_index+1,'target':target,'affected_current_drones':order,
                'parent_candidate_fingerprint':candidate_fingerprint(selected['candidate']),
                'before_events':current['metrics']['conflicts'],'before_wait_seconds':sum(current_vector.values())}
            out['rounds'].append(round_row)
            for move,vector in local_vectors(context.plan,current_vector,target,policy):
                if out['unique_evaluations']>=policy.max_candidates:out['stop_reason']='CANDIDATE_LIMIT';break
                if time.perf_counter()>deadline:out['stop_reason']='SEARCH_WALL_LIMIT';break
                if vector is None:out['skipped'].append(move);continue
                if any(v<0 or v>policy.max_wait_seconds for v in vector.values()):
                    out['skipped'].append({**move,'skip':'ABSOLUTE_WAIT_BOUND'});continue
                if sum(vector.values())-initial_total>policy.max_extra_total_seconds:
                    out['skipped'].append({**move,'skip':'EXTRA_TOTAL_WAIT_BOUND'});continue
                identity=vector_identity(vector)
                if identity in seen:out['deduplicated']+=1;continue
                seen.add(identity);number=out['unique_evaluations']+1
                candidate=context.candidate(vector,candidate_id=f'LOCAL_R{round_index+1}_{number:03}',
                    reasons={tid:'TASK41 explicit absolute chain timetable; locked charges and original allocation' for tid in vector})
                timing={};row=context.evaluate(candidate,baseline['result'],measurements=timing)
                out['unique_evaluations']+=1
                full=row.get('execution') is not None and row['execution'].get('conflict_analysis') is not None
                vs_seed=_comparison(seed['result']['execution']['conflict_analysis'],row['execution']['conflict_analysis']) if full else None
                vs_parent=_comparison(current['execution']['conflict_analysis'],row['execution']['conflict_analysis']) if full else None
                entry={'candidate_id':candidate['candidate_id'],'candidate_fingerprint':candidate_fingerprint(candidate),
                    'result_fingerprint':row['result_fingerprint'],'round':round_index+1,'move':move,
                    'classification':row['classification'],'hard_constraints_pass':hard_valid(row),
                    'metrics':row.get('metrics'),'comparison_to_seed':vs_seed,'comparison_to_parent':vs_parent,
                    'reasons':row['reasons']}
                out['evaluated'].append(entry)
                if on_result:on_result(candidate,row,entry,timing)
                times.setdefault('candidates',[]).append({'candidate_id':candidate['candidate_id'],**timing})
                if hard_valid(row) and score(row,vector)<score(best,best_vector):
                    best=row;best_vector=vector;best_record={'candidate':candidate,'result':row}
            round_row.update(after_events=best['metrics']['conflicts'],after_wait_seconds=sum(best_vector.values()),
                selected_candidate_fingerprint=candidate_fingerprint(best_record['candidate']))
            if best is current:
                if out['stop_reason'] is None:out['stop_reason']='NO_LOCAL_IMPROVEMENT'
                break
            current,current_vector,selected=best,best_vector,best_record
            if out['stop_reason'] is not None:break
        if out['stop_reason'] is None:
            out['stop_reason']='ZERO_CONFIRMED_PROXIMITY' if current['metrics']['conflicts']==0 else 'ROUND_LIMIT'
        if time.perf_counter()>deadline:out['stop_reason']='SEARCH_WALL_LIMIT'
        out['selected']=selected
        out['status']='IMPROVED' if selected is not seed else 'NO_IMPROVEMENT'
        out['pareto_candidate_fingerprints']=pareto([{'candidate_fingerprint':candidate_fingerprint(seed['candidate']),
            'hard_constraints_pass':True,'metrics':seed['result']['metrics']},*out['evaluated']])
    except p0.Rejection as exc:
        out['reasons'].append({'code':exc.code,'message':str(exc)})
        out['status']='ABORTED' if exc.status=='ABORTED' else 'UNVERIFIED'
    except (KeyError,TypeError,ValueError,AttributeError,IndexError) as exc:
        out['reasons'].append({'code':'REFINEMENT_SCHEMA','message':str(exc)})
    times['total_seconds']=time.perf_counter()-began
    out['result_fingerprint']=digest(out)
    return out
