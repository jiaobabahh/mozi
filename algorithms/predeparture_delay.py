"""Bounded counterfactual time translation of certified isolated plans only.

No runtime imports, flight commands, database writes or safety certification.
"""
from dataclasses import dataclass,asdict,replace
import heapq
import math
from algorithms.trajectory_conflicts import Config,Sample,detect,digest,finite,to_enu,_validate_config

VERSION='predeparture-delay-offline-v1'


@dataclass(frozen=True)
class DelayPolicy:
    minimum_wait_s: float=1
    maximum_wait_s: float=6
    step_s: float=1
    max_candidates: int=128


@dataclass(frozen=True)
class TaskEvidence:
    drone_id: str
    task_id: str
    order_id: str
    attempt_id: str
    departure_seq: int
    arrival_seq: int
    station_id: str
    station_position: tuple
    wait_evidence_seqs: tuple
    hold_until: float
    source_kind: str='SYNTHETIC_EXPLICIT_PLAN'
    dependent_task_ids: tuple=()
    can_delay: bool=True


def _reason(points,task,config,end):
    if task.source_kind!='SYNTHETIC_EXPLICIT_PLAN':return 'uncertified_historical_wait_model'
    if task.dependent_task_ids:return 'downstream_task_dependency_unmodelled'
    if not task.station_id or not task.task_id:return 'missing_task_or_station_identity'
    if len({s.seq for s in points})!=len(points) or any(a.time>=b.time for a,b in zip(points,points[1:])):return 'ambiguous_duplicate_time_or_sequence'
    by={s.seq:s for s in points};depart=by.get(task.departure_seq);arrive=by.get(task.arrival_seq)
    if depart is None or arrive is None or depart.time>=arrive.time:return 'unconfirmed_task_boundary'
    if not finite(task.hold_until) or task.hold_until<end:return 'uncertified_postflight_occupancy'
    if any(s.position is None or s.faulted or s.fault_id or s.incoming_break or not s.continuity_known or s.event_sequence is not None for s in points):return 'fault_gap_or_global_event_dependency'
    if any(s.phase!='OFFLINE_PLAN' or s.run_state!='PLANNED' or s.order_id!=task.order_id or s.attempt_id!=task.attempt_id or s.battery_percent is not None for s in points):return 'unsupported_state_attempt_or_battery_model'
    if any(b.time-a.time>config.max_gap_s for a,b in zip(points,points[1:])):return 'trajectory_sampling_gap'
    evidence=[by.get(i) for i in task.wait_evidence_seqs]
    if len(evidence)<2 or any(s is None or s.time>depart.time for s in evidence) or len({s.time for s in evidence})<2:return 'insufficient_predeparture_wait_evidence'
    if depart.seq not in task.wait_evidence_seqs:return 'departure_not_in_wait_evidence'
    # Exact source coordinates, no permissive "nearby" station snapping.
    if depart.position!=task.station_position or any(s.position!=task.station_position for s in points if s.time<=depart.time):return 'waiting_position_not_station'
    if any(s.position!=task.station_position for s in evidence):return 'waiting_evidence_not_stationary'
    if any(s.position!=arrive.position for s in points if s.time>=arrive.time):return 'postflight_motion_or_dependency'
    to_enu(task.station_position,config)
    return None


def _complete(points,end,gap):
    result=list(points);last=points[-1]
    while result[-1].time<end:
        if len(result)>=50000:raise ValueError('Modeled hold point budget exceeded')
        result.append(replace(last,time=min(end,result[-1].time+gap),seq=result[-1].seq+1))
    return result


def _translate(points,task,wait,end,gap):
    depart=next(s for s in points if s.seq==task.departure_seq)
    if points[-1].time+wait>end:return None,'translated_samples_outside_analysis_horizon',[]
    # All original points retained, including postflight observations. Only suffix time changes.
    items=[(replace(s,time=s.time+wait if s.time>=depart.time else s.time),s.seq) for s in points]
    at=depart.time
    while at<depart.time+wait:
        items.append((replace(depart,time=at),None));at=min(depart.time+wait,at+gap)
    items.sort(key=lambda item:item[0].time)
    translated=[replace(s,seq=i+1) for i,(s,_) in enumerate(items)]
    mapping=[{'original_seq':original,'candidate_seq':i+1,'original_time':next(s.time for s in points if s.seq==original),'candidate_time':item.time} for i,(item,original) in enumerate(items) if original is not None]
    return _complete(translated,end,gap),None,mapping


def _comparison(base,candidate):
    pairs=lambda r:{tuple(e['pair']) for e in r['events']}
    duration=lambda r:sum(e['end']-e['start'] for e in r['events'])
    overlap=lambda a,b:tuple(a['pair'])==tuple(b['pair']) and max(a['start'],b['start'])<=min(a['end'],b['end'])
    new=[e for e in candidate['events'] if not any(overlap(e,b) for b in base['events'])]
    eliminated=[e for e in base['events'] if not any(overlap(e,c) for c in candidate['events'])]
    return {'baseline_event_count':len(base['events']),'candidate_event_count':len(candidate['events']),
        'baseline_conflict_pair_seconds':duration(base),'candidate_conflict_pair_seconds':duration(candidate),
        'new_event_pairs':[list(p) for p in sorted(pairs(candidate)-pairs(base))],
        'new_event_count':len(new),'new_event_ids':[e['id'] for e in new],
        'eliminated_event_count':len(eliminated),'eliminated_event_ids':[e['id'] for e in eliminated],
        'event_correspondence':'Same unordered pair and overlapping closed time intervals; shifted disjoint windows count as new, not safe.',
        'baseline_unknown_pair_seconds':base['stats']['unknown_pair_seconds'],
        'candidate_unknown_pair_seconds':candidate['stats']['unknown_pair_seconds'],
        'unknown_pair_seconds_change':candidate['stats']['unknown_pair_seconds']-base['stats']['unknown_pair_seconds']}


def study(tracks,config:Config,policy:DelayPolicy,tasks,*,start,end,source_kind='SYNTHETIC_TEST',barriers=()):
    _validate_config(config)
    if not finite(start) or not finite(end) or not 0<=start<end or end-start>36000:raise ValueError('Bounded finite horizon required')
    if not isinstance(tracks,dict) or not 2<=len(tracks)<=20 or any(not isinstance(ps,(list,tuple)) or not ps or any(not isinstance(s,Sample) or not finite(s.time) for s in ps) for ps in tracks.values()):raise ValueError('Expected nonempty named Sample tracks')
    if sum(map(len,tracks.values()))>50000:raise ValueError('Offline input point budget exceeded')
    for value in (policy.minimum_wait_s,policy.maximum_wait_s,policy.step_s):
        if not finite(value) or value<=0:raise ValueError('Positive finite delay grid required')
    if policy.minimum_wait_s>policy.maximum_wait_s or type(policy.max_candidates) is not int or not 1<=policy.max_candidates<=256:raise ValueError('Invalid delay policy budget')
    if (policy.maximum_wait_s-policy.minimum_wait_s)/policy.step_s>1000:raise ValueError('Delay grid too large')
    tasks=tuple(tasks);barriers=tuple(barriers)
    if any(not isinstance(t,TaskEvidence) or t.drone_id not in tracks for t in tasks):raise ValueError('Invalid task evidence')
    grouped={k:[t for t in tasks if t.drone_id==k] for k in tracks}
    valid={};rejected=[];prepared={}
    for drone,points in sorted(tracks.items()):
        group=grouped[drone]
        reason='multiple_tasks_require_resimulation' if len(group)>1 else 'missing_task_and_wait_certificate' if not group else _reason(points,group[0],config,end)
        if not reason and (not points or points[0].time!=start or points[-1].time>end):reason='uncovered_analysis_boundary'
        if reason:rejected.append({'drone_id':drone,'stage':'eligibility','reason':reason});prepared[drone]=list(points)
        else:valid[drone]=group[0];prepared[drone]=_complete(points,end,config.max_gap_s)
        if sum(map(len,prepared.values()))>50000:raise ValueError('Offline prepared point budget exceeded')
    base=detect(prepared,config,start=start,end=end,prefilter=False,barriers=barriers)
    identity={'source_kind':source_kind,'tracks':{k:[asdict(s) for s in tracks[k]] for k in sorted(tracks)},'tasks':[asdict(t) for t in sorted(tasks,key=lambda t:(t.drone_id,t.task_id))],'config':asdict(config),'policy':asdict(policy),'barriers':[asdict(b) for b in barriers],'start':start,'end':end}
    result={'schema_version':1,'strategy_version':VERSION,'study_id':digest(identity),'input_fingerprint':digest({k:v for k,v in identity.items() if k not in ('config','policy')}),'config_fingerprint':digest({'config':asdict(config),'policy':asdict(policy)}),
        'detector_config':asdict(config),'policy':asdict(policy),'source_kind':source_kind,'task_evidence':identity['tasks'],
        'modeled_occupancy':{'provenance':'Synthetic constraint certificates, not additional observed history',
            'postflight_holds':[{'drone_id':k,'from':tracks[k][-1].time,'until':end,'position':tracks[k][-1].position} for k in sorted(valid) if tracks[k][-1].time<end]},
        'baseline_analysis':base,'candidate_analysis':None,'candidate_tracks':None,'plan':[],
        'wait_seconds_by_drone':None,'total_wait_seconds':None,
        'rejected':rejected,'search_evaluated':0,'status':'NO_CANDIDATE',
        'constraints':{'scope':'Isolated synthetic plan time translation, not dynamic delivery resimulation',
            'required_checks':['stationary launch evidence','single attempt','all source points retained','all-fleet proximity','complete known horizon','no faults or global event dependencies'],
            'eligibility_by_drone':{k:{'eligible':k in valid,'reason':next((e['reason'] for e in rejected if e.get('drone_id')==k),None)} for k in sorted(tracks)},
            'candidate_checks':None,
            'unverified':['flight dynamics','energy and charging','station/shared airspace capacity','deadlines','actual delivery outcomes'],
            'estimated_delivery_delay_seconds':None}}
    if not base['events']:
        result.update(status='UNCHANGED_UNCONFIRMED_ANALYSIS' if base['unknown'] else 'UNCHANGED_NO_CONFIRMED_CONFLICT',
            wait_seconds_by_drone={k:0.0 for k in sorted(tracks)},total_wait_seconds=0.0)
        return result
    if source_kind!='SYNTHETIC_TEST':result['rejected'].append({'stage':'search','reason':'historical_counterfactual_requires_resimulation'});return result
    if barriers:result['rejected'].append({'stage':'search','reason':'external_event_time_dependencies_unmodelled'});return result
    # No unknown is accepted, even if its total duration merely stays unchanged.
    if base['unknown'] or len(valid)!=len(tracks):result['rejected'].append({'stage':'search','reason':'unconfirmed_input_coverage_or_eligibility'});return result
    involved={k for e in base['events'] for k in e['pair']}
    adjustable=sorted(k for k in valid if k in involved and valid[k].can_delay)
    if not adjustable:result['rejected'].append({'stage':'search','reason':'no_adjustable_task'});return result
    grid=[0.0]+[policy.minimum_wait_s+i*policy.step_s for i in range(math.floor((policy.maximum_wait_s-policy.minimum_wait_s)/policy.step_s)+1)]
    heap=[(0.0,(0,)*len(adjustable))];seen={(0,)*len(adjustable)}
    while heap and result['search_evaluated']<policy.max_candidates:
        cost,vector=heapq.heappop(heap)
        if cost:
            result['search_evaluated']+=1;candidate=dict(prepared);mappings={};failure=None
            for drone,index in zip(adjustable,vector):
                if not index:continue
                points,error,mapping=_translate(tracks[drone],valid[drone],grid[index],end,config.max_gap_s)
                if error:failure=error;break
                candidate[drone]=points;mappings[drone]=mapping
            waits={k:grid[i] for k,i in zip(adjustable,vector) if i}
            if failure:result['rejected'].append({'waits':waits,'reason':failure})
            else:
                analysis=detect(candidate,config,start=start,end=end,prefilter=False);comparison=_comparison(base,analysis)
                if not analysis['events'] and not analysis['unknown']:
                    result.update(status='FEASIBLE_OFFLINE_PLAN',candidate_analysis=analysis,candidate_tracks={k:[asdict(s) for s in candidate[k]] for k in sorted(candidate)},comparison=comparison,
                        plan=[{'drone_id':k,'task_id':valid[k].task_id,'order_id':valid[k].order_id,'attempt_id':valid[k].attempt_id,'wait_seconds':w,
                            'flight_arrival_shift_seconds':w,'order_eta_delay_seconds':None,'point_mapping':mappings[k]} for k,w in sorted(waits.items())],
                        wait_seconds_by_drone={k:waits.get(k,0.0) for k in sorted(tracks)},total_wait_seconds=cost,grid_minimality='First feasible minimum-total-wait grid vector; stable drone-ID tie break; no continuous-time optimality claim')
                    result['constraints']['candidate_checks']={'all_fleet_no_detected_conflict':True,'all_pair_time_known':True,'original_points_retained':True,'horizon_respected':True}
                    return result
                result['rejected'].append({'waits':waits,'reason':'unknown_or_new_or_remaining_conflict','comparison':comparison,'analysis':analysis})
        for axis in range(len(vector)):
            if vector[axis]+1>=len(grid):continue
            child=tuple(v+1 if i==axis else v for i,v in enumerate(vector))
            if child not in seen:
                seen.add(child);heapq.heappush(heap,(sum(grid[i] for i in child),child))
    result['search_exhausted']=not heap
    result['rejected'].append({'stage':'search','reason':'grid_exhausted' if not heap else 'candidate_budget_exhausted'})
    return result
