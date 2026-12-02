"""Four-way read-only synthetic control-parameter composition study.

Historical candidate artefacts are pinned and validated in their OWN protocols.
Only explicitly authorized control parameters transfer, never a prior PASS.
No source plan is edited, no existing execution module is patched.
"""
import copy
from dataclasses import asdict
import time

from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p1 as p1
from backend import fixed_plan_replay_p3 as p3
from backend import speed_fixed_plan as speed
from algorithms.trajectory_conflicts import digest, Config, Sample
from algorithms.preflight_speed import known_minima

VERSION='combined-fixed-plan-study-v1'
FORMAT='mozi-combined-controls-v1'
MODES=('BASELINE','STAGGER_ONLY','SPEED_ONLY','COMBINED')
TRANSFER='CONTROL_PARAMETERS_ONLY_NO_LEGACY_PASS_TRANSFER'
CATALOG={
 'wait_first':{'path':'logs/task30-fixed-plan-p3-20261028-01/final-results/scale20-input.json',
    'sha256':'f7d6d4483856dbab4b06ef0fca2dc89a0b52ea178633b5ce6e0aa9256161d17d',
    'content':'2d703646601411988df68d2bdcbac8a7343a413ec2e5640601f58b065c06f747','kind':'STAGGER'},
 'wait_both':{'path':'logs/task30-fixed-plan-p3-20261028-01/final-results/crossing_clear-input.json',
    'sha256':'154eda484e3c674a414242a6e7b4d5543292fb872591670aa67107ed14fc75f2',
    'content':'88ca72434aab9e8da16613d58b4197487243f3ebc53e9134e79a81c5d845fa95','kind':'STAGGER'},
 'speed':{'path':'logs/task33-speed-fixed-plan-20261029-01/study/twenty-input.json',
    'sha256':'f38f18cf1887087d1da162370748107eebb7418f26ad5b23ff5ea41cf9f5689f',
    'content':'386aaf471c0ecb667d9103648e1cd4e1b2123c9fdcb218d8a453cdc4c24cecda','kind':'SPEED'}}
require=p0._require


def request_fingerprint(request):return digest({k:v for k,v in request.items() if k!='request_fingerprint'})


def _source(identity, supplied, kind):
    require(identity in CATALOG and CATALOG[identity]['kind']==kind,'SOURCE_ID','Unsupported source identity')
    entry=CATALOG[identity];value=supplied[identity]
    require(value['file_sha256']==entry['sha256'] and digest(value['artifact'])==entry['content'],
            'SOURCE_ARTIFACT_MISMATCH','Pinned prior candidate artefact changed; do not invent provenance')
    raw=value['artifact'];p,r=speed.canonical(raw['plan'],raw['resource_model']);c=raw['candidate']
    config,drones,orders,tasks,_,_,_=p1._validate(p,speed.validation_witness(p,r),r,raw['limits'],profile=p3.PROFILE)
    if kind=='STAGGER':
        # Validate old candidate against original bindings and original anchor.
        p1._validate(p,c,r,raw['limits'],profile=p3.PROFILE)
        require(all(c['charge_windows_by_task'][tid]==tasks[tid]['charge'] for tid in tasks),
                'SOURCE_EFFECT_UNSUPPORTED','Stagger source also changes charge; cannot silently combine')
        parameters=c['wait_seconds_by_task']
    else:
        parameters=speed._candidate(c,p,r,tasks)
        require(all(c['start_offsets_by_task'][tid]==0 and c['charge_windows_by_task'][tid]==tasks[tid]['charge'] for tid in tasks),
                'SOURCE_EFFECT_UNSUPPORTED','Speed source has extra delay/charge effects')
    return p,r,tasks,parameters,{'id':identity,'file':entry['path'],'file_sha256':entry['sha256'],
        'artifact_fingerprint':entry['content'],'source_plan_fingerprint':digest(p),'source_candidate_fingerprint':digest(c),
        'source_protocol_candidate_fingerprint':digest(c) if kind=='STAGGER' else speed.candidate_fingerprint(c),
        'source_execution_version':c['execution_version'],
        'kind':kind,'parameter_transfer_only':True,'legacy_pass_transferred':False}


def _binding(request,plan,resources,tasks):
    fields={'format','version','experiment_id','parent_plan_fingerprint','resource_fingerprint','assignment_fingerprint',
            'trajectory_fingerprint','source_ids','task_map','transfer_scope','authorization_reference',
            'composition_order','already_applied_components','request_fingerprint'}
    require(isinstance(request,dict) and set(request)==fields and request['format']==FORMAT and request['version']==VERSION,
            'COMPOSITION_PROTOCOL','Explicit versioned composition request required')
    require(request['request_fingerprint']==request_fingerprint(request) and
            request['parent_plan_fingerprint']==digest(plan) and request['resource_fingerprint']==digest(resources) and
            request['assignment_fingerprint']==plan['assignment_fingerprint'] and request['trajectory_fingerprint']==plan['trajectory_fingerprint'],
            'COMPOSITION_BINDING','Frozen plan, inventory, assignment or composition fingerprint differs')
    require(request['transfer_scope']==TRANSFER and isinstance(request['authorization_reference'],str) and request['authorization_reference'] and
            isinstance(request['experiment_id'],str) and request['experiment_id'],
            'TRANSFER_UNVERIFIED','A new synthetic parameter-transfer experiment must be explicit')
    require(set(request['source_ids'])=={'STAGGER','SPEED'} and set(request['task_map'])==set(tasks) and
            len(set(request['task_map'].values()))==len(tasks),'INCOMPLETE_MAPPING','Full one-to-one target task projection required')
    require(isinstance(request['already_applied_components'],list),'DUPLICATE_CONTROL','Applied-component manifest required')
    require(all(k in ('STAGGER','SPEED') for k in request['already_applied_components']),
            'DUPLICATE_CONTROL','Unknown previous transformation cannot be ignored')


def _bridge(mode,request,plan,resources,tasks,supplied):
    needs={'BASELINE':(), 'STAGGER_ONLY':('STAGGER',),'SPEED_ONLY':('SPEED',),'COMBINED':('STAGGER','SPEED')}[mode]
    if mode=='COMBINED':
        order=request['composition_order']
        require(isinstance(order,list) and len(order)==len(set(order)),'DUPLICATE_CONTROL','A control can be applied only once')
        require(order==['STAGGER','SPEED'],'ORDER_UNSUPPORTED','Only declared task-start wait then flight-relative scaling supported')
    require(not any(k in request['already_applied_components'] for k in needs),'DUPLICATE_CONTROL','Refuse reapplication to an already-adjusted input')
    waits={tid:0 for tid in tasks};scales={tid:1 for tid in tasks};provenance=[]
    for kind in needs:
        original,inventory,source_tasks,params,proof=_source(request['source_ids'][kind],supplied,kind)
        proof['target_plan_fingerprint']=digest(plan)
        proof['different_plan_fields']=[k for k in plan if digest(plan[k])!=digest(original.get(k))]
        proof['same_resource_fingerprint']=digest(inventory)==digest(resources)
        proof['mapping']=copy.deepcopy(request['task_map']);provenance.append(proof)
        for tid,t in tasks.items():
            source_tid=request['task_map'][tid]
            require(source_tid in source_tasks and all(t[k]==source_tasks[source_tid][k] for k in ('drone_id','order_id','attempt_id')),
                    'CONTROL_OWNERSHIP','Source control is not authorized for this task/drone/order/attempt')
            if kind=='STAGGER':waits[tid]=params[source_tid]
            else:scales[tid]=params[source_tid]
    candidate={'format':speed.FORMAT,'execution_version':speed.VERSION,'candidate_id':request['experiment_id']+':'+mode,
        'timing_policy':speed.POLICY,'parent_plan_fingerprint':digest(plan),'resource_model_fingerprint':digest(resources),
        'assignment_fingerprint':plan['assignment_fingerprint'],'trajectory_fingerprint':plan['trajectory_fingerprint'],
        'speed_by_task':{tid:{'drone_id':t['drone_id'],'scale':scales[tid]} for tid,t in tasks.items()},
        'start_offsets_by_task':waits,'charge_windows_by_task':{tid:copy.deepcopy(t['charge']) for tid,t in tasks.items()},
        'change_reasons_by_task':{tid:'AUTHOR '+mode+';source-controls once;fixed charge and successors not repaired' for tid in tasks},
        'source_trajectory_study':VERSION+':'+request['request_fingerprint']+':'+mode}
    candidate['payload_fingerprint']=speed.candidate_fingerprint(candidate)
    return candidate,provenance


def _metrics(execution,baseline,plan,candidate):
    full=execution['coverage_status']=='FULL';cf=execution.get('conflict_analysis');end=execution.get('simulation_time')
    counts={kind:{} for kind in ('AIRBORNE','DELIVERY_SERVICE','DELIVERED','STATION_ARRIVAL','TASK_START','TURNAROUND_COMPLETE')}
    for e in execution.get('events',[]):
        if e['kind'] in counts:counts[e['kind']][e['task_id']]=e['time']
    actual_flight=None
    if end is not None:
        actual_flight=0.
        for tid,m in execution.get('milestones',{}).items():
            for first,last,field in (('AIRBORNE','DELIVERY_SERVICE','dropoff_arrival'),('DELIVERED','STATION_ARRIVAL','station_arrival')):
                if tid in counts[first]:actual_flight+=max(0,min(end,counts[last].get(tid,m[field]))-counts[first][tid])
    orders={r['order_id']:r for r in execution.get('order_results',[])}
    baseorders={r['order_id']:r for r in baseline.get('order_results',[])}
    timing=[]
    for t in sorted(plan['tasks'],key=lambda t:t['id']):
        tid=t['id'];now=orders.get(t['order_id'],{}).get('delivered_at');before=baseorders.get(t['order_id'],{}).get('delivered_at')
        returns=counts['STATION_ARRIVAL'].get(tid);base_returns=next((e['time'] for e in baseline.get('events',[]) if e['kind']=='STATION_ARRIVAL' and e['task_id']==tid),None)
        starts=counts['TASK_START'].get(tid);base_start=next((e['time'] for e in baseline.get('events',[]) if e['kind']=='TASK_START' and e['task_id']==tid),None)
        timing.append({'task_id':tid,'drone_id':t['drone_id'],'order_id':t['order_id'],'delivered_at':now,
            'delivery_delta_seconds':now-before if now is not None and before is not None else None,
            'station_arrival_at':returns,'return_delta_seconds':returns-base_returns if returns is not None and base_returns is not None else None,
            'actual_start_at':starts,'successor_start_delta_seconds':starts-base_start if t['predecessor_id'] and starts is not None and base_start is not None else None,
            'order_state':orders.get(t['order_id'],{}).get('state'),'late_delivered':orders.get(t['order_id'],{}).get('late_delivered')})
    pool_usage={};action_usage={};inventory=execution.get('executed_reservations',[])
    # Integrate only acquired occupancy up to actual stop, never future booked
    # duration after a fatal failure. Full booking evidence stays in execution.
    claims=execution.get('_metric_claims',{})
    for booking in inventory:
        elapsed=max(0,min(end,booking['end'])-booking['start']) if end is not None else 0
        action_usage[booking['action']]=action_usage.get(booking['action'],0)+elapsed
        for claim in claims.get(booking['action'],[]):
            key=claim['pool_id'];pool_usage[key]=pool_usage.get(key,0)+elapsed*claim['units']
    energy=execution.get('energy_balance')
    return {'declared_wait_seconds':sum(candidate['start_offsets_by_task'].values()),'actual_flight_seconds_to_stop':actual_flight,
        'orders_total':len(plan['orders']),'delivered_orders':sum(r.get('state')=='DELIVERED' for r in orders.values()) if orders else None,
        'on_time_orders':sum(r.get('state')=='DELIVERED' and not r['late_delivered'] for r in orders.values()) if orders else None,
        'completed_tasks':len(counts['TURNAROUND_COMPLETE']),'uncompleted_tasks':len(plan['tasks'])-len(counts['TURNAROUND_COMPLETE']),
        'completion_evidence':'Actual TURNAROUND_COMPLETE events; input rejection is NOT zero-work success',
        'events':len(execution.get('events',[])),'trajectory_points':sum(map(len,execution.get('trajectories',{}).values())),
        'resource_ledger_rows':len(execution.get('resource_ledger',[])),'resource_ledger_complete':full and not execution.get('unreleased_resources'),
        'resource_action_seconds_to_stop':action_usage,'resource_pool_unit_seconds_to_stop':pool_usage,
        'resource_usage_scope':'Actual acquired occupancy clipped at simulation stop; failed future bookings are not actual usage',
        'flight_distance_m':sum(v['distance_m'] for v in energy.values()) if energy else None,
        'distance_model_drain_percentage_points':sum(v['flight_drain_percentage_points'] for v in energy.values()) if energy else None,
        'wh':None,'task_timing':timing,'coverage_status':execution['coverage_status'],
        'remaining_events':len(cf['events']) if cf else None,'conflict_pair_seconds':sum(e['end']-e['start'] for e in cf['events']) if cf else None,
        'unknown_pair_seconds':cf['stats']['unknown_pair_seconds'] if cf else None,'pairs_detected':cf['stats']['candidate_pairs'] if cf else None}


def study(plan,resources,request,sources,limits=None,*,measurements=None):
    out={'schema_version':1,'study_version':VERSION,'status':'UNVERIFIED',
         'groups':{k:{'classification':'UNVERIFIED','execution_status':'UNVERIFIED','execution':None,
                      'comparison':None,'reasons':[],'metrics':None} for k in MODES},'reasons':[],
         'scope':'SYNTHETIC_FIXED_PLAN_ONLY_NOT_REAL_FLIGHT_SAFETY','energy_limitation':'Distance-only model; same full path may consume same modeled battery, no speed-related power/Wh model'}
    start=time.perf_counter()
    try:
        p,r=speed.canonical(plan,resources);limit=copy.deepcopy(p0.LIMITS) if limits is None else copy.deepcopy(limits)
        from algorithms.trajectory_conflicts import finite
        require(set(limit)==set(p0.LIMITS) and all(finite(v) and 0<v<=p0.LIMITS[k] for k,v in limit.items()) and
                all(type(limit[k]) is int for k in ('max_events','max_output_points')),
                'INVALID_LIMITS','No expansion of original execution budgets')
        config,drones,orders,tasks,_,_,_=p1._validate(p,speed.validation_witness(p,r),r,limit,profile=p3.PROFILE)
        _binding(request,p,r,tasks)
        out.update(study_id=digest({'plan':p,'resources':r,'request':request,'limits':limit,'version':VERSION}),
                   plan_fingerprint=digest(p),resource_fingerprint=digest(r),request_fingerprint=request['request_fingerprint'],
                   assignment_fingerprint=p['assignment_fingerprint'],trajectory_fingerprint=p['trajectory_fingerprint'])
        reference=None
        for mode in MODES:
            group_started=time.perf_counter()
            row={'classification':'UNVERIFIED','execution_status':'UNVERIFIED','execution':None,'comparison':None,'reasons':[],'metrics':None}
            out['groups'][mode]=row
            try:
                candidate,provenance=_bridge(mode,request,p,r,tasks,sources)
                m={};result=speed.evaluate_speed_plan(p,candidate,r,limit,measurements=m)
                if measurements is not None:measurements[mode]=m
                if result['baseline'] is not None:
                    if reference is None:reference=result['baseline']
                    require(digest(reference)==digest(result['baseline']),'BASELINE_MISMATCH','Four-way baseline data must be identical')
                value=result['candidate']
                row.update(execution_status=result['status'],classification='ABORTED' if result['status']=='ABORTED' else result['evaluation'],
                           execution=value,comparison=result['comparison'],reasons=result['reasons'],
                           candidate=candidate,source_provenance=provenance,execution_trial_id=result.get('trial_id'))
                if value is not None:
                    # Local metrics view only; no field added to executed state.
                    view={**value,'_metric_claims':r['stations'][0]['action_claims']}
                    row['metrics']=_metrics(view,reference,p,candidate)
                    if value['conflict_analysis'] is not None:
                        tracks={k:[Sample(v['time'],i+1,tuple(v['position']),'P0_KINEMATIC_CONTINUOUS','SYNTHETIC_REPLAY',
                                  battery_percent=v['battery_percent']) for i,v in enumerate(points)] for k,points in value['trajectories'].items()}
                        began=time.perf_counter()
                        try:row['metrics']['known_minima']=known_minima(tracks,config,0,p['window']['end'],began+min(30,limit['wall_seconds']))
                        except ValueError as e:row['metrics']['known_minima']=None;row['metrics']['minima_issue']=str(e)
                        if measurements is not None:measurements[mode]['supplementary_minima_seconds']=time.perf_counter()-began
            except p0.Rejection as e:
                row['reasons']=[{'code':e.code,'message':str(e)}]
            except (KeyError,TypeError,ValueError,IndexError,AttributeError) as e:
                row['reasons']=[{'code':'COMPONENT_INPUT','message':str(e)}]
            if measurements is not None:measurements.setdefault(mode,{})['group_total_seconds']=time.perf_counter()-group_started
        out['status']='ANALYZED';out['common_baseline_fingerprint']=digest(reference) if reference is not None else None
        baseline_metrics=out['groups']['BASELINE']['metrics']
        for row in out['groups'].values():
            metric=row['metrics']
            if metric is None:continue
            comparable=baseline_metrics is not None and baseline_metrics['resource_ledger_complete'] and metric['resource_ledger_complete']
            for field,key in (('resource_pool_unit_seconds_to_stop','resource_pool_delta_unit_seconds'),
                              ('resource_action_seconds_to_stop','resource_action_delta_seconds')):
                metric[key]={k:metric[field].get(k,0)-baseline_metrics[field].get(k,0)
                             for k in sorted(set(metric[field])|set(baseline_metrics[field]))} if comparable else None
            metric['modeled_drain_change_percentage_points']=(metric['distance_model_drain_percentage_points']-
                baseline_metrics['distance_model_drain_percentage_points']) if comparable else None
            metric['full_cost_comparison_available']=comparable
        out['ranking_policy']='No mixed-unit score or automatic best-candidate claim; compare each PASS and each cost dimension separately'
    except p0.Rejection as e:out['reasons']=[{'code':e.code,'message':str(e)}]
    except (KeyError,TypeError,ValueError,IndexError,AttributeError) as e:out['reasons']=[{'code':'INPUT_SCHEMA','message':str(e)}]
    if out['status']=='UNVERIFIED':
        for row in out['groups'].values():row['reasons']=copy.deepcopy(out['reasons'])
    if measurements is not None:measurements['total_seconds']=time.perf_counter()-start
    return out
