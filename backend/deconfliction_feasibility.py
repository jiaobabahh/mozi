"""Read-only model-bound cost checks. Not a scheduler or executable flight plan."""
from dataclasses import asdict
import math
from algorithms.city_delivery import LocalFrame,DRAIN_PER_KM,RESERVE,CHARGE_PER_SECOND,SERVICE_SECONDS
from algorithms.trajectory_conflicts import Config,Sample,detect,digest,finite,to_enu
from algorithms.predeparture_delay import VERSION as STRATEGY_VERSION,TaskEvidence,_reason,_complete,_translate,_comparison
from backend.charging_queue import earliest_charging_start

VERSION='deconfliction-feasibility-cost-v1'
MODEL_PARAMETERS={'drain_percent_per_km':DRAIN_PER_KM,'reserve_percent':RESERVE,'charge_percent_per_second':CHARGE_PER_SECOND}


def aggregate(checks):
    if any(c['status']=='FAIL' for c in checks):return 'INFEASIBLE'
    if not checks or any(c.get('status')!='PASS' for c in checks):return 'UNVERIFIED'
    return 'FEASIBLE'


def _position(job,t):
    points=job['timeline']
    if t<=points[0]['time']:return tuple(points[0][k] for k in ('lon','lat','alt'))
    for a,b in zip(points,points[1:]):
        if t<=b['time']:
            f=(t-a['time'])/(b['time']-a['time'])
            return tuple(a[k]+(b[k]-a[k])*f for k in ('lon','lat','alt'))
    return tuple(points[-1][k] for k in ('lon','lat','alt'))


def _route_evidence(points,task,job,config):
    by={s.seq:s for s in points};dep=by[task.departure_seq];arrival=by[task.arrival_seq]
    if job['drone_id']!=task.drone_id or job['id']!=task.order_id or job['start']!=dep.time or job['return_at']!=arrival.time:return False
    if not job['start']<=job['delivered_at']<=job['return_at']:return False
    if not math.isclose(job['depart_at']-job['pickup_at'],SERVICE_SECONDS):return False
    if not job['start']<=job['pickup_at']<=job['depart_at']<=job['delivered_at']-SERVICE_SECONDS<=job['delivered_at']<=job['return_at']:return False
    for at,place in ((job['pickup_at'],job['pickup']),(job['depart_at'],job['pickup']),(job['delivered_at']-SERVICE_SECONDS,job['dropoff']),(job['delivered_at'],job['dropoff'])):
        if not any(p['time']==at and all(p[k]==place[k] for k in ('lon','lat','alt')) for p in job['timeline']):return False
    for s in points:
        if s.position is None or math.dist(to_enu(s.position,config),to_enu(_position(job,s.time),config))>1e-5:return False
    # Every original turn/service milestone must be recorded, not inferred across corners.
    if any(not any(s.time==p['time'] and math.dist(to_enu(s.position,config),to_enu(tuple(p[k] for k in ('lon','lat','alt')),config))<=1e-5 for s in points) for p in job['timeline']):return False
    if tuple(job['timeline'][-1][k] for k in ('lon','lat','alt'))!=task.station_position:return False
    frame=LocalFrame(config.origin_lon,config.origin_lat);east,north=frame.scales()
    distance=sum(math.hypot((b.position[0]-a.position[0])*east,(b.position[1]-a.position[1])*north) for a,b in zip(points,points[1:]))
    return math.isclose(distance,job['distance_m'],abs_tol=1e-5,rel_tol=1e-8)


def evaluate(proposal,original_tracks,config:Config,contexts,*,start,end,scenario_id,seed,input_version):
    """Contexts contain frozen route-model jobs and explicit, potentially missing evidence.

    A missing takeoff/landing capacity model is always a required UNVERIFIED check.
    No caller flag can turn it into PASS.
    """
    checks=[];orders=[];batteries=[];dependencies=[]
    def check(name,status,basis,values=None,reason=None,task=None):
        checks.append({'constraint':name,'status':status,'basis':basis,'values':values or {},'reason':reason,
            'drone_id':task.drone_id if task else None,'task_id':task.task_id if task else None,'order_id':task.order_id if task else None,
            'verification_level':'OFFLINE_MODEL_CHECK_NOT_FULL_RESIMULATION'})
    identity={'proposal_id':proposal.get('study_id'),'original_tracks':{k:[asdict(s) for s in v] for k,v in sorted(original_tracks.items())},
        'contexts':contexts,'config':asdict(config),'window':[start,end],'scenario_id':scenario_id,'seed':seed,'input_version':input_version}
    result={'schema_version':1,'evaluation_version':VERSION,'evaluation_id':digest(identity),'input_fingerprint':digest(identity),
        'scenario_id':scenario_id,'seed':seed,'input_version':input_version,'checks':checks,'order_estimates':orders,'battery_estimates':batteries,
        'dependency_estimates':dependencies,'comparison':None,'status':'UNVERIFIED','full_resimulation':False,
        'metrics':{},'limitations':['No takeoff/landing or ordinary waiting-pad capacity model','No real flight certification','No fixed-dispatch-vector runtime replay interface']}
    check('launch_and_waiting_resource_capacity','UNVERIFIED','Station schema exposes charging_slots only; no launch/landing/waiting-slot model',
        {'affected_drone_ids':sorted(original_tracks),'launch_capacity':None,'waiting_capacity':None,'occupancy_change_seconds':None},reason='Capacity cannot be proven; caller assertions cannot bypass this check')
    try:
        if proposal['source_kind']!='SYNTHETIC_TEST' or proposal['strategy_version']!=STRATEGY_VERSION or proposal['detector_config']!=asdict(config):raise ValueError('Source, strategy version or detector config mismatch')
        tasks={t['drone_id']:TaskEvidence(**{**t,'station_position':tuple(t['station_position']),'wait_evidence_seqs':tuple(t['wait_evidence_seqs']),'dependent_task_ids':tuple(t['dependent_task_ids'])}) for t in proposal['task_evidence']}
        if set(tasks)!=set(original_tracks) or len(tasks)!=len(proposal['task_evidence']):raise ValueError('Incomplete or duplicate task certificates')
        base_tracks={};invalid=[]
        for key,points in original_tracks.items():
            reason=_reason(points,tasks[key],config,end)
            if reason:invalid.append(key+': '+reason)
            base_tracks[key]=list(points) if reason else _complete(points,end,config.max_gap_s)
        base=detect(base_tracks,config,start=start,end=end,prefilter=False)
        result['baseline_analysis']=base
        if invalid:raise ValueError('; '.join(invalid))
        if base['input_fingerprint']!=proposal['baseline_analysis']['input_fingerprint']:raise ValueError('Stale original input fingerprint')
        plans=proposal['plan'];waits={p['drone_id']:p['wait_seconds'] for p in plans}
        if len(waits)!=len(plans) or set(waits)-set(tasks) or any(not finite(v) or v<0 for v in waits.values()):raise ValueError('Invalid delay vector')
        for p in plans:
            t=tasks[p['drone_id']]
            if any(p[k]!=getattr(t,k) for k in ('task_id','order_id','attempt_id')):raise ValueError('Task identity mismatch')
            w=p['wait_seconds'];policy=proposal['policy']
            if w and (not t.can_delay or not policy['minimum_wait_s']<=w<=policy['maximum_wait_s'] or not math.isclose((w-policy['minimum_wait_s'])/policy['step_s'],round((w-policy['minimum_wait_s'])/policy['step_s']),abs_tol=1e-8)):raise ValueError('Delay outside certified search grid')
        candidate={k:[Sample(**s) for s in ps] for k,ps in proposal['candidate_tracks'].items()}
        if set(candidate)!=set(original_tracks):raise ValueError('Candidate fleet mismatch')
        for key,points in original_tracks.items():
            expected=base_tracks[key]
            if waits.get(key,0):
                expected,error,_=_translate(points,tasks[key],waits[key],end,config.max_gap_s)
                if error:raise ValueError(error)
            if digest([asdict(s) for s in expected])!=digest([asdict(s) for s in candidate[key]]):raise ValueError('Candidate changed source geometry/state or lost points')
        analysis=detect(candidate,config,start=start,end=end,prefilter=False)
        result.update(baseline_analysis=base,candidate_analysis=analysis,comparison=_comparison(base,analysis),wait_seconds_by_drone={k:waits.get(k,0.0) for k in sorted(tasks)},total_wait_seconds=sum(waits.values()))
        check('proposal_input_binding','PASS','Original certificates, exact point/time translation and detector input fingerprint')
        unknown_chains=any(not isinstance(contexts.get(t.task_id),dict) or contexts[t.task_id].get('dependency_complete') is not True or contexts[t.task_id].get('subsequent_jobs')!=[] for t in tasks.values())
        check('all_fleet_proximity','FAIL' if analysis['events'] else 'UNVERIFIED' if analysis['unknown'] or base['unknown'] or unknown_chains else 'PASS',
            'Existing reference detector on all provided first-task tracks; future chain trajectories are not fabricated',result['comparison'],
            reason='Any remaining/new proximity rejects execution' if analysis['events'] else 'Full successor trajectory coverage unavailable' if unknown_chains else None)
    except (ValueError,KeyError,TypeError,AttributeError) as error:
        check('proposal_input_binding','UNVERIFIED','Versioned proposal and source data',reason=str(error));result['status']=aggregate(checks);return result
    for key,task in sorted(tasks.items()):
        ctx=contexts.get(task.task_id);wait=waits.get(key,0.0)
        if not isinstance(ctx,dict):check('task_execution_evidence','UNVERIFIED','Frozen execution context',reason='Missing task context',task=task);continue
        try:
            job=ctx['job']
            if not _route_evidence(original_tracks[key],task,job,config):raise ValueError('Route-model job does not bind original flight and full station return')
            check('route_and_return_evidence','PASS','Frozen DeliveryRun._route output and recorded knots',{'distance_m':job['distance_m'],'return_sim_seconds':job['return_at']+wait},task=task)
        except (ValueError,KeyError,TypeError,IndexError,ZeroDivisionError) as error:
            check('route_and_return_evidence','UNVERIFIED','Frozen DeliveryRun._route output',reason=str(error),task=task);continue
        deadline=ctx.get('deadline_at')
        if not finite(deadline):check('order_deadline','UNVERIFIED','Absolute simulation deadline',reason='Missing/invalid deadline',task=task)
        else:
            before=job['delivered_at'];after=before+wait
            row={'drone_id':key,'task_id':task.task_id,'order_id':task.order_id,'baseline_delivery_sim_seconds':before,'candidate_delivery_sim_seconds':after,
                'delay_seconds':wait,'deadline_sim_seconds':deadline,'baseline_on_time':before<=deadline,'candidate_on_time':after<=deadline,
                'basis':'Frozen isolated task; every milestone preserved and translated; not applied to unrelated orders'}
            orders.append(row);check('order_deadline','PASS' if after<=deadline else 'FAIL','Same <= deadline rule as runtime.metrics; hard candidate constraint, not a failed delivery state',row,task=task)
        battery=ctx.get('departure_battery_percent');wait_state=ctx.get('wait_state')
        if not finite(battery) or not 0<=battery<=100 or wait_state!='STATIONARY_NOT_CHARGING' or ctx.get('model_parameters')!=MODEL_PARAMETERS or (job.get('charge_seconds',0)>0 and battery!=100):
            check('battery_and_reserve','UNVERIFIED','Distance-only city_delivery battery model',reason='Missing departure battery or unbound waiting state',task=task)
        else:
            consumption=job['distance_m']/1000*DRAIN_PER_KM;remaining=battery-consumption
            row={'drone_id':key,'task_id':task.task_id,'departure_battery_percent':battery,'flight_consumption_percentage_points':consumption,
                'baseline_return_battery_percent':remaining,'candidate_return_battery_percent':remaining,'waiting_consumption_percentage_points':0.0,
                'consumption_change_percentage_points':0.0,'required_reserve_percent':RESERVE,'basis':'Existing distance-only model; stationary non-charging wait has no modeled drain, not zero real power'}
            batteries.append(row);check('battery_and_reserve','PASS' if remaining>=RESERVE-1e-7 else 'FAIL','Full outbound + return distance, existing DRAIN_PER_KM and RESERVE',row,task=task)
        charge=job.get('charge_seconds',0)
        if not finite(charge) or charge<0:check('charging_capacity','UNVERIFIED','Existing earliest_charging_start',reason='Invalid charge duration',task=task)
        elif charge==0:check('charging_capacity','PASS','Existing charging model: this task reserves no charging window',{'occupied_change_seconds':0},task=task)
        else:
            slots=ctx.get('charging_slots');reservations=ctx.get('charging_reservations')
            if type(slots) is not int or not 1<=slots<=16 or not isinstance(reservations,list):check('charging_capacity','UNVERIFIED','Station charging_slots and complete other reservations',reason='Missing/invalid charging capacity evidence',task=task)
            else:
                try:
                    if any(len(r)!=2 or not all(finite(v) for v in r) or r[1]<r[0] for r in reservations):raise ValueError('Invalid charge reservation')
                    if not math.isclose(charge,(100-job['battery_at_charge'])/CHARGE_PER_SECOND) or not math.isclose(job['start'],job['charge_start']+charge):raise ValueError('Charging model timing mismatch')
                    earliest=earliest_charging_start(job['charge_start'],charge,reservations,slots)
                    check('charging_capacity','PASS' if earliest==job['charge_start'] else 'FAIL','Existing half-open charging reservation function',{'planned_charge_start_sim_seconds':job['charge_start'],'earliest_charge_start_sim_seconds':earliest,'charge_seconds':charge,'charging_slots':slots,'occupied_change_seconds':0},task=task)
                except (ValueError,KeyError,TypeError) as error:check('charging_capacity','UNVERIFIED','Existing charging model',reason=str(error),task=task)
        chain=ctx.get('subsequent_jobs');complete=ctx.get('dependency_complete') is True
        if not complete or not isinstance(chain,list):check('subsequent_task_chain','UNVERIFIED','Explicit complete frozen same-UAV task chain',reason='Incomplete dependency data',task=task)
        else:
            previous=job['return_at']+wait;affected=[];failure=False;unknown=False
            for next_job in chain:
                try:
                    ready=next_job['charge_start'] if next_job.get('charge_seconds',0)>0 else next_job['start']
                    if next_job['drone_id']!=key or not all(finite(next_job[k]) for k in ('start','return_at')):raise ValueError('Invalid chain identity/time')
                    if ready<previous:failure=True;affected.append(next_job['id'])
                    previous=next_job['return_at']
                    # A non-overlapping chain still needs energy/charging propagation; do not assume it passes.
                    unknown=True
                except (KeyError,TypeError,ValueError):unknown=True
            dependencies.append({'drone_id':key,'subsequent_task_count':len(chain),'known_overlap_order_ids':affected,'affected_task_count':len(affected) if failure else 0 if not chain else None})
            check('subsequent_task_chain','FAIL' if failure else 'UNVERIFIED' if unknown else 'PASS','No time overlap; nonempty chains require trajectory/energy/charging/dispatch propagation',dependencies[-1],reason='Frozen task overlap' if failure else 'Full dependency replay unavailable' if unknown else None,task=task)
    primary_known=len(orders)==len(tasks)
    chains_known=all(isinstance(contexts.get(t.task_id),dict) and contexts[t.task_id].get('dependency_complete') is True and isinstance(contexts[t.task_id].get('subsequent_jobs'),list) for t in tasks.values())
    future_count=sum(len(contexts[t.task_id]['subsequent_jobs']) for t in tasks.values()) if chains_known else None
    all_known=primary_known and chains_known and future_count==0
    result['metrics']={'orders_with_model_estimates':len(orders),'all_primary_order_times_known':primary_known,'all_order_times_known':all_known,
        'known_subsequent_order_count':future_count,'full_context_order_count':len(tasks)+future_count if future_count is not None else None,
        'on_time_count_change':sum(int(r['candidate_on_time'])-int(r['baseline_on_time']) for r in orders) if all_known else None,
        'primary_order_on_time_count_change':sum(int(r['candidate_on_time'])-int(r['baseline_on_time']) for r in orders) if primary_known else None,
        'verified_subset_on_time_before':sum(r['baseline_on_time'] for r in orders),'verified_subset_on_time_after':sum(r['candidate_on_time'] for r in orders),
        'primary_battery_consumption_change_percentage_points':sum(r['consumption_change_percentage_points'] for r in batteries) if len(batteries)==len(tasks) else None,
        'battery_consumption_change_percentage_points':sum(r['consumption_change_percentage_points'] for r in batteries) if len(batteries)==len(tasks) and chains_known and future_count==0 else None,
        'launch_resource_occupancy_change':None,'full_simulation_delivery_metrics':None}
    result['status']=aggregate(checks)
    return result
