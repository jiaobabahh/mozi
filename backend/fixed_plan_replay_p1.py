"""Synthetic-only fixed-time P1 chains. No runtime, scheduler, store or API.

P0 remains byte-for-byte unchanged. Its explicit protocol dispatches to its own
executor; P1 uses one persistent physical/battery state per drone.
"""
import copy
import heapq
import math
import time

from backend import fixed_plan_replay as p0
from algorithms.city_delivery import LocalFrame, DRAIN_PER_KM, RESERVE, CHARGE_PER_SECOND, SERVICE_SECONDS
from algorithms.trajectory_conflicts import Config, Sample, detect, digest, finite, _validate_config
from algorithms.predeparture_delay import _comparison
from experiments.resource_reference import check_resources

VERSION = 'fixed-plan-replay-p1-v1'
FORMAT = 'mozi-fixed-plan-p1-v1'
CANDIDATE_FORMAT = 'mozi-fixed-plan-candidate-p1-v1'
POLICY = 'EXPLICIT_PER_TASK_DELAY_AND_CHARGE_NO_AUTO_PROPAGATION'
require = p0._require


def _index(rows):
    require(isinstance(rows, list) and all(isinstance(r, dict) and isinstance(r.get('id'), str) and r['id'] for r in rows),
            'INPUT_SCHEMA', 'Named object arrays required')
    result = {r['id']: r for r in rows}
    require(len(result) == len(rows), 'PLAN_BINDING_MISMATCH', 'Duplicate identity')
    return result


def _charge_shape(value):
    return value is None or (isinstance(value, dict) and set(value) == {'start','seconds'} and
        finite(value['start']) and value['start'] >= 0 and finite(value['seconds']) and value['seconds'] > 0)


def _validate(plan, candidate, resources, limits, *, profile=None):
    # Private, versioned research profiles only. Public P1 behavior is unchanged.
    version,plan_format,candidate_format = (VERSION,FORMAT,CANDIDATE_FORMAT) if profile is None else profile['formats']
    require(all(isinstance(x, dict) for x in (plan,candidate,resources)), 'INPUT_SCHEMA', 'Objects required')
    try:
        ph,ch,rh = map(digest, (plan,candidate,resources))
    except (TypeError,ValueError):
        raise p0.Rejection('INPUT_SCHEMA','Finite JSON input required')
    require(plan.get('format') == plan_format and plan.get('execution_version') == version,
            'MODEL_UNSUPPORTED', 'Explicit P1 version required' if profile is None else profile.get('version_error','Explicit P2 version required'))
    keys = {'format','execution_version','source_kind','model_assumption_reference','scenario_id','seed',
        'scenario_version','coordinate_system','window','model_parameters','waiting_energy_model','environment',
        'manifest_complete','dynamic_orders','faults','station_id','station_berths','detector_config','drones',
        'orders','tasks','task_order','assignments','assignment_fingerprint','trajectory_fingerprint','execution_semantics'}
    require(set(plan) == keys and plan.get('source_kind') == 'SYNTHETIC_TEST' and
        isinstance(plan.get('model_assumption_reference'),str) and plan['model_assumption_reference'],
        'SOURCE_UNVERIFIED', 'Complete explicit synthetic plan required')
    require(isinstance(plan.get('scenario_id'),str) and bool(plan['scenario_id']) and
        isinstance(plan.get('scenario_version'),str) and type(plan.get('seed')) is int,
        'PLAN_BINDING_MISMATCH','Scenario identity required')
    require(plan.get('manifest_complete') is True, 'INCOMPLETE_TASK_CHAIN', 'Full manifest assertion required')
    require(plan.get('coordinate_system') == 'WGS84_DEGREES_ELLIPSOID_METERS' and
        plan.get('model_parameters') == p0.PARAMETERS and plan.get('execution_semantics') ==
        (p0.SEMANTICS if profile is None else profile.get('semantics',p0.SEMANTICS)) and
        plan.get('waiting_energy_model') == 'DISTANCE_ONLY_NO_STATIONARY_DRAIN',
        'MODEL_UNSUPPORTED','P0 spatial, service and distance-energy semantics required')
    require(plan.get('dynamic_orders') == [] and plan.get('faults') == [] and
        plan.get('environment') == {'model':'UNCONSTRAINED_SYNTHETIC_SPACE','obstacles':[]},
        'MODEL_UNSUPPORTED','No dynamic input, fault or obstacle planning supported')
    config = Config(**plan['detector_config']); _validate_config(config)
    window = plan['window']
    require(window.get('unit') == 'simulation_seconds' and window.get('start') == 0 and
        finite(window.get('end')) and window['end'] > 0, 'UNKNOWN_DURATION','Explicit zero-origin seconds window required')
    require(window['end'] <= limits['max_sim_seconds'], 'TIME_LIMIT','Simulation budget exceeded','ABORTED')
    drones,orders,tasks = (_index(plan[k]) for k in ('drones','orders','tasks'))
    fleet_ok = len(drones) == 2 if profile is None else profile['min_drones'] <= len(drones) <= profile['max_drones']
    max_tasks = 4 if profile is None else 2*profile['max_drones']
    require(fleet_ok and 2 <= len(tasks) <= max_tasks and 2 <= len(orders) <= max_tasks,
        'MODEL_UNSUPPORTED','P1 bounded two-drone manifest required' if profile is None else profile.get('fleet_error','P2 requires 3-5 drones and at most ten tasks'))
    chains = plan['task_order']
    require(isinstance(chains,dict) and set(chains) == set(drones) and
        all(isinstance(c,list) and 1 <= len(c) <= 2 and all(isinstance(t,str) for t in c) for c in chains.values()),
        'INCOMPLETE_TASK_CHAIN','Explicit full one/two-task order for each drone required')
    flat = [t for did in sorted(chains) for t in chains[did]]
    require(len(flat) == len(set(flat)) and set(flat) == set(tasks),
        'INCOMPLETE_TASK_CHAIN','Missing or duplicated chain tasks; no truncation')
    require((3 <= len(tasks) <= 4 if profile is None else len(drones) <= len(tasks) <= 2*len(drones)) and len(orders) == len(tasks),
        'MODEL_UNSUPPORTED','P1 requires at least one two-task chain and exactly one order per task' if profile is None else profile.get('task_error','P2 requires one or two tasks per drone and one order per task'))
    for did,chain in sorted(chains.items()):
        for i,tid in enumerate(chain):
            task = tasks[tid]
            require(task.get('drone_id') == did and 'predecessor_id' in task and 'successors' in task and
                task['predecessor_id'] == (chain[i-1] if i else None) and task['successors'] == chain[i+1:i+2],
                'INVALID_TASK_DEPENDENCY','Predecessor/successor cycle or chain ownership mismatch')
    assignments = sorted([{'task_id':t['id'],'drone_id':t['drone_id'],'order_id':t.get('order_id'),
        'attempt_id':t.get('attempt_id')} for t in tasks.values()],key=lambda t:t['task_id'])
    require(plan['assignments'] == assignments and plan['assignment_fingerprint'] == digest(assignments),
        'PLAN_BINDING_MISMATCH','Frozen assignment fingerprint mismatch')
    require(set(t.get('order_id') for t in tasks.values()) == set(orders) and
        len({t.get('attempt_id') for t in tasks.values()}) == len(tasks) and
        all(isinstance(t.get('attempt_id'),str) and t['attempt_id'] for t in tasks.values()),
        'PLAN_BINDING_MISMATCH','Orders and attempts must be unique and fully covered')
    require(set(candidate) == {'format','execution_version','candidate_id','wait_anchor','wait_seconds_by_task',
        'parent_plan_fingerprint','assignment_fingerprint','trajectory_fingerprint','resource_model_fingerprint',
        'timing_policy','charge_windows_by_task','change_reasons_by_task'}, 'INPUT_SCHEMA','Explicit P1 candidate required')
    require(candidate['format'] == candidate_format and candidate['execution_version'] == version and
        isinstance(candidate['candidate_id'],str) and candidate['candidate_id'] and
        candidate['parent_plan_fingerprint'] == ph and candidate['assignment_fingerprint'] == digest(assignments) and
        candidate['trajectory_fingerprint'] == plan['trajectory_fingerprint'] and candidate['resource_model_fingerprint'] == rh and
        candidate['wait_anchor'] == 'TASK_START_BEFORE_PICKUP_SERVICE' and candidate['timing_policy'] == POLICY,
        'PLAN_BINDING_MISMATCH','Candidate source, assignment, geometry, resources or timing policy differs')
    for field in ('wait_seconds_by_task','charge_windows_by_task','change_reasons_by_task'):
        require(isinstance(candidate[field],dict) and set(candidate[field]) == set(tasks),
                'INCOMPLETE_TASK_CHAIN','Full candidate vector required: '+field)
    require(all(finite(v) and 0 <= v <= 120 for v in candidate['wait_seconds_by_task'].values()) and
        all(_charge_shape(v) for v in candidate['charge_windows_by_task'].values()) and
        all(isinstance(v,str) and v.strip() for v in candidate['change_reasons_by_task'].values()),
        'UNKNOWN_DURATION','Bounded explicit delays, charge windows and reasons required')
    require(isinstance(resources.get('stations'),list) and len(resources['stations']) == 1 and
        resources.get('required_activities') == [] and resources.get('reservations') == [] and resources.get('window') == window,
        'MISSING_RESOURCE_EVIDENCE','One complete inventory, no supplied expected bookings')
    require(check_resources(resources)['status'] == 'PASS', 'MISSING_RESOURCE_EVIDENCE','Task26 inventory not verifiable')
    sid = resources['stations'][0]['id']
    require(plan['station_id'] == sid and isinstance(plan['station_berths'],dict) and set(plan['station_berths']) == set(drones),
        'MISSING_RESOURCE_EVIDENCE','Explicit common station and fixed berth per drone required')
    require(plan['trajectory_fingerprint'] == digest({tid:t.get('motion_knots') for tid,t in sorted(tasks.items())}),
        'PLAN_BINDING_MISMATCH','Original motion knots differ')
    frame = LocalFrame(config.origin_lon,config.origin_lat); east,north = frame.scales()
    for did,drone in sorted(drones.items()):
        require(set(drone) == {'id','station_id','speed_mps','payload_kg','battery_percent'} and drone['station_id'] == sid and
            finite(drone['speed_mps']) and 0 < drone['speed_mps'] <= config.max_speed_mps and
            finite(drone['payload_kg']) and drone['payload_kg'] > 0 and finite(drone['battery_percent']) and 0 <= drone['battery_percent'] <= 100,
            'INPUT_SCHEMA','Single initial drone energy, speed and payload required')
        p0._position(plan['station_berths'][did],config)
    for tid,task in sorted(tasks.items()):
        require(set(task) == {'id','drone_id','order_id','attempt_id','station_id','successors','predecessor_id','task_start',
            'home_position','pickup_position','dropoff_position','service_seconds','takeoff_seconds','landing_seconds',
            'turnaround_seconds','charge','motion_knots'}, 'INPUT_SCHEMA','Complete P1 task evidence required')
        drone,order = drones[task['drone_id']],orders[task['order_id']]
        home,drop = p0._position(task['home_position'],config),p0._position(task['dropoff_position'],config)
        require(task['station_id'] == sid and list(home) == plan['station_berths'][task['drone_id']] and
            list(home) == task['pickup_position'] and (home[2] == drop[2] or
            (profile is not None and profile.get('geometry_source')=='VERSIONED_VERTICAL_SOURCE_EVIDENCE')),
            'MODEL_UNSUPPORTED','Fixed station berth/pickup and altitude required')
        require(all(finite(task[k]) and task[k] > 0 for k in ('takeoff_seconds','landing_seconds','turnaround_seconds')) and
            finite(task['task_start']) and task['task_start'] >= 0 and task['service_seconds'] == SERVICE_SECONDS and _charge_shape(task['charge']),
            'UNKNOWN_DURATION','Complete service, operation durations and charging declaration required')
        require(set(order) == {'id','weight_kg','release_at','deadline_at'} and finite(order['weight_kg']) and order['weight_kg'] > 0 and
            finite(order['release_at']) and 0 <= order['release_at'] <= window['end'] and finite(order['deadline_at']),
            'INPUT_SCHEMA','Explicit static order release/weight/deadline required')
        travel = math.hypot((drop[0]-home[0])*east,(drop[1]-home[1])*north)/drone['speed_mps']
        expected = [(0,home),(travel,drop),(travel+SERVICE_SECONDS,drop),(2*travel+SERVICE_SECONDS,home)]
        require(travel > 0 and isinstance(task['motion_knots'],list) and len(task['motion_knots']) == 4 and
            all(isinstance(k,dict) and set(k) == {'offset_seconds','position'} and p0._near(k['offset_seconds'],at) and k['position'] == list(pos)
                for k,(at,pos) in zip(task['motion_knots'],expected)), 'TRAJECTORY_GAP','Complete continuous speed-bound knots required')
    return config,drones,orders,tasks,ph,ch,rh


def _compile(plan,tasks,waits,charges):
    # Reuse P0's pure service/flight/landing/turnaround timing calculation ONLY.
    # P0's per-task end-of-window ground bookings are deliberately not executed.
    _, milestones = p0._compile(plan,tasks,waits)
    # Validate the complete fixed timetable before producing gap occupations;
    # a malformed predecessor window is never normalized or silently truncated.
    for did,chain in sorted(plan['task_order'].items()):
        for i,tid in enumerate(chain):
            m,charge=milestones[tid],charges[tid]
            prior=milestones[chain[i-1]] if i else None
            physical_ready=prior['turnaround_complete'] if prior else 0
            require(m['task_start'] >= physical_ready,'DEPENDENCY_NOT_READY',
                f'{tid} fixed start {m["task_start"]} precedes landing/turnaround {physical_ready}','FAILED')
            if charge:
                require(charge['start'] >= physical_ready and charge['start']+charge['seconds'] <= m['task_start'],
                    'CHARGING_DEPENDENCY_NOT_READY',f'{tid} locked charge does not fit after turnaround and before task start','FAILED')
            if prior:prior['ready_at']=charge['start']+charge['seconds'] if charge else physical_ready
    actions = []
    def add(tid,suffix,action,a,b):
        require(a <= b,'DEPENDENCY_NOT_READY','Negative chain ground occupation','FAILED')
        if a == b:return
        t=tasks[tid]
        actions.append({'id':tid+':'+suffix,'task_id':tid,'drone_id':t['drone_id'],'station_id':t['station_id'],
            'action':action,'start':a,'end':b})
    for did,chain in sorted(plan['task_order'].items()):
        for i,tid in enumerate(chain):
            task,m,charge=tasks[tid],milestones[tid],charges[tid]
            if i == 0:
                cursor=0
                if charge:
                    add(tid,'initial-wait','waiting',0,charge['start'])
                    cursor=charge['start']+charge['seconds']
                add(tid,'preflight-wait','waiting',cursor,m['takeoff_start'])
            elif charge:
                add(tid,'preflight-wait','waiting',charge['start']+charge['seconds'],m['takeoff_start'])
            if charge:add(tid,'charge','charging',charge['start'],charge['start']+charge['seconds'])
            add(tid,'takeoff','takeoff',m['takeoff_start'],m['first_airborne_motion'])
            add(tid,'landing','landing',m['station_arrival'],m['landing_complete'])
            nxt=chain[i+1] if i+1<len(chain) else None
            until=(charges[nxt]['start'] if charges[nxt] else milestones[nxt]['takeoff_start']) if nxt else plan['window']['end']
            add(tid,'postflight-wait','waiting',m['landing_complete'],until)
    return actions,milestones


def _execute(plan,drones,orders,tasks,resources,waits,charges,config,limits,deadline, *, scope=None, measurements=None, research_motion=None):
    # Only versioned research adapters supply this pure model. Legacy public
    # P0/P1/P2/P3 entry points never pass it; their validation/results stay intact.
    compile_actions = _compile if research_motion is None else research_motion.compile
    motion = p0._motion if research_motion is None else research_motion.motion
    energy_model = None if research_motion is None else getattr(research_motion,'energy_model',None)
    out={'execution_status':'UNVERIFIED','reasons':[],'events':[],'resource_ledger':[],'executed_reservations':[],
        'trajectories':{did:[] for did in sorted(drones)},'order_results':[],'energy_checks':[], 'service_checks':[],
        'dependency_checks':[],'milestones':{},'resource_reference':None,'conflict_analysis':None,
        'unreleased_resources':[],'declared_model_constraints_satisfied':False,
        'constraint_summary':{'time_and_deadlines':'UNVERIFIED','energy_reserve':'UNVERIFIED',
            'station_resources':'UNVERIFIED','full_trajectory_coverage':'UNVERIFIED','fixed_assignments':'PASS',
            'proximity':'UNVERIFIED','unknown_pair_seconds':None,
            'delivered_orders':0,'all_orders':len(orders)},
        'scope':scope or 'EXPLICIT_SYNTHETIC_P1_ONLY_NOT_REAL_HISTORY_FEASIBILITY_OR_FLIGHT_SAFETY',
        'frozen_assignments':copy.deepcopy(plan['assignments']),'task_order':copy.deepcopy(plan['task_order'])}
    def fail(code,message,status='FAILED',**details):
        out['execution_status']=status;out['reasons'].append({'code':code,'message':message,**details})
        if code in ('DEPENDENCY_NOT_READY','CHARGING_DEPENDENCY_NOT_READY','DEADLINE_MISSED','ORDER_NOT_RELEASED'):
            out['constraint_summary']['time_and_deadlines']='FAIL'
        if code in ('ENERGY_RESERVE_BREACH','CHARGING_MODEL_BREACH'):out['constraint_summary']['energy_reserve']='FAIL'
        if code in ('CAPACITY_OR_MUTEX','STATE_MUTEX_VIOLATION','RESOURCE_RELEASE_UNRESOLVED'):out['constraint_summary']['station_resources']='FAIL'
    stage_started=time.perf_counter() if measurements is not None else None
    try: actions,ms=compile_actions(plan,tasks,waits,charges)
    except p0.Rejection as e:
        if measurements is not None:measurements['compile_seconds']=time.perf_counter()-stage_started
        fail(e.code,str(e),e.status,failure_stage='FIXED_TIMETABLE_PRECHECK');return out
    if measurements is not None:measurements['compile_seconds']=time.perf_counter()-stage_started
    out['milestones']=ms
    template=copy.deepcopy(resources);template['required_activities']=copy.deepcopy(actions);template['reservations']=copy.deepcopy(actions)
    stage_started=time.perf_counter() if measurements is not None else None
    out['resource_reference']=check_resources(template)
    if measurements is not None:measurements['intended_reference_seconds']=time.perf_counter()-stage_started
    if out['resource_reference']['status']=='UNVERIFIED':
        fail('MISSING_RESOURCE_EVIDENCE','Compiled resource calendar not verifiable','UNVERIFIED');return out
    heap=[];serial=0
    def push(at,priority,tid,kind,payload=None):
        nonlocal serial
        serial+=1;heapq.heappush(heap,(at,priority,tid,serial,kind,payload))
    for a in actions:push(a['start'],20,a['task_id'],'ACQUIRE',a);push(a['end'],0,a['task_id'],'RELEASE',a)
    for oid,order in sorted(orders.items()):push(order['release_at'],8,'','ORDER_RELEASE',oid)
    for did,chain in sorted(plan['task_order'].items()):
        first=chain[0];charge=charges[first]
        push(charge['start']+charge['seconds'] if charge else 0,12,first,'INITIAL_READY')
    for tid in sorted(tasks):
        for field,priority,kind in [('task_start',40,'TASK_START'),('pickup_complete',41,'PICKUP_COMPLETE'),
            ('takeoff_start',42,'TAKEOFF'),('first_airborne_motion',43,'AIRBORNE'),('dropoff_arrival',44,'DELIVERY_SERVICE'),
            ('delivered_at',45,'DELIVERED'),('station_arrival',46,'STATION_ARRIVAL'),('landing_complete',25,'LANDING_COMPLETE'),
            ('turnaround_complete',5,'TURNAROUND_COMPLETE'),('ready_at',12,'READY')]:push(ms[tid][field],priority,tid,kind)
        if charges[tid]:
            push(charges[tid]['start'],30,tid,'CHARGING_START')
            push(charges[tid]['start']+charges[tid]['seconds'],10,tid,'CHARGING_COMPLETE')
    # Optional metadata/checkpoints for independently validated research motion.
    # Legacy models expose no hook: their event/sample clocks remain unchanged.
    if research_motion is not None and hasattr(research_motion,'checkpoints'):
        for at,tid,evidence in research_motion.checkpoints():
            push(at,60,tid,'RESEARCH_MOTION',evidence)
    end=plan['window']['end'];step=min(5.0,config.max_gap_s)
    require(end/step <= limits['max_output_points']/len(drones),'POINT_LIMIT','Output budget','ABORTED')
    times={0,end,*[row[0] for row in heap]}
    times.update(min(end,i*step) for i in range(math.ceil(end/step)+1))
    require(len(times)*len(drones) <= limits['max_output_points'],'POINT_LIMIT','Checkpoint output budget','ABORTED')
    for at in sorted(times):push(at,100,'','SAMPLE')
    station=resources['stations'][0];pools=station['pools'];claims=station['action_claims']
    used={pid:0 for pid in pools};active={};body={};completed=set();returned=set();landed=set();delivered=set();charged=set()
    states={did:{'phase':'WAITING','battery':d['battery_percent'],'position':tuple(plan['station_berths'][did]),
        'active_task':None,'context_task':None,'task_distance':0.0,'distance':0.0,'drain':0.0,'gain':0.0,'charging':None}
        for did,d in sorted(drones.items())}
    order_states={oid:'NOT_RELEASED' for oid in orders};clock=0;processed=0
    energy_cursor={did:0.0 for did in drones} if energy_model is not None else None
    kinematics={tid:{**t,'charge':None} for tid,t in tasks.items()}
    out['execution_status']='COMPLETE'
    event_started=time.perf_counter() if measurements is not None else None
    while heap:
        if processed>=limits['max_events'] or time.perf_counter()>deadline:
            fail('EXECUTION_BUDGET','Event or wall budget exhausted','ABORTED');break
        at,priority,tid,_,kind,payload=heapq.heappop(heap)
        # Advance each physical drone ONCE, carrying real modeled energy across
        # task boundaries. No per-task initialization or use of future batteries.
        for did,st in states.items():
            if st['active_task']:
                current=st['active_task']
                pos,_,distance=motion(kinematics[current],ms[current],at,drones[did])
                delta=distance-st['task_distance'];st['task_distance']=distance;st['distance']+=delta
                drain=delta/1000*DRAIN_PER_KM
                if energy_model is not None:
                    cumulative=energy_model.at(current,at)['total_pp']
                    drain=cumulative-energy_cursor[did];energy_cursor[did]=cumulative
                st['position']=pos;st['battery']-=drain;st['drain']+=drain
            if st['charging']:
                gain=(at-clock)*CHARGE_PER_SECOND;st['battery']+=gain;st['gain']+=gain
        clock=at;processed+=1;eid=f'E{processed:05}'
        task=tasks.get(tid);did=task['drone_id'] if task else None;st=states.get(did)
        out['events'].append({'id':eid,'time':at,'priority':priority,'kind':kind,'task_id':tid or None,'drone_id':did,
            'order_id':task['order_id'] if task else payload if kind=='ORDER_RELEASE' else None,
            'attempt_id':task['attempt_id'] if task else None})
        if kind in ('ACQUIRE','RELEASE'):
            a=payload;req=claims[a['action']];acquire=kind=='ACQUIRE'
            valid=(did not in body and all(used[c['pool_id']]+c['units']<=pools[c['pool_id']] for c in req)) if acquire else a['id'] in active
            for c in sorted(req,key=lambda c:c['pool_id']):
                pid,u=c['pool_id'],c['units'];before=used[pid];after=before+(u if acquire else -u) if valid else before
                out['resource_ledger'].append({'time':at,'event_id':eid,'reservation_id':a['id'],'station_id':station['id'],
                    'pool_id':pid,'task_id':tid,'drone_id':did,'action':a['action'],'operation':kind,'units':u,
                    'occupied_before':before,'occupied_after':after,'capacity':pools[pid],'status':'SUCCESS' if valid else 'DENIED'})
                if valid:used[pid]=after
            if not valid:
                fail('CAPACITY_OR_MUTEX' if acquire else 'RESOURCE_RELEASE_UNRESOLVED','Atomic fixed-window resource request failed',time=at,task_id=tid);break
            if acquire:active[a['id']]=a;body[did]=a['id'];out['executed_reservations'].append(copy.deepcopy(a))
            else:del active[a['id']];del body[did]
            continue
        if kind=='ORDER_RELEASE':order_states[payload]='PENDING';continue
        if kind=='RESEARCH_MOTION':
            out['events'][-1]['motion_evidence']=copy.deepcopy(payload)
            out['events'][-1]['observed_position']=list(st['position'])
            continue
        if kind=='SAMPLE':
            for key,s in states.items():
                current=tasks.get(s['context_task']);oid=current['order_id'] if current else None
                out['trajectories'][key].append({'time':at,'position':list(s['position']),'battery_percent':s['battery'],
                    'distance_m':s['distance'],'phase':s['phase'],'task_id':s['context_task'],'order_id':oid,
                    'attempt_id':current['attempt_id'] if current else None,'order_state':order_states.get(oid),
                    'order_states':dict(sorted(order_states.items())),'continuity':'EXPLICIT_P1_FULL_CHAIN_KINEMATIC_MODEL'})
                if research_motion is not None and hasattr(research_motion,'trace_fields'):
                    out['trajectories'][key][-1]['research_motion']=research_motion.trace_fields(key,at)
                if research_motion is not None and hasattr(research_motion,'sample_energy'):
                    out['trajectories'][key][-1].update(research_motion.sample_energy(key,s['battery']))
            continue
        m=ms[tid];pred=task['predecessor_id'];order=orders[task['order_id']]
        def occupying(action):return did in body and active[body[did]]['action']==action
        def phase_is(value):
            require(st['phase']==value,'EVENT_SEQUENCE_INVALID',f'{tid} {kind} requires {value}, got {st["phase"]}','FAILED')
        try:
            if kind=='CHARGING_START':
                require((pred is None and st['phase']=='WAITING') or (pred in completed and st['phase']=='TURNAROUND_COMPLETE'),
                    'DEPENDENCY_NOT_READY','Charge requires completed predecessor turnaround','FAILED')
                require(occupying('charging'),'STATE_MUTEX_VIOLATION','Charging body resource missing','FAILED')
                duration=(100-st['battery'])/CHARGE_PER_SECOND
                out['energy_checks'].append({'task_id':tid,'checkpoint':'CHARGING_START','battery_percent':st['battery'],
                    'planned_seconds':charges[tid]['seconds'],'required_full_charge_seconds':duration})
                require(p0._near(duration,charges[tid]['seconds']),'CHARGING_MODEL_BREACH','Locked duration differs from actual inherited battery full-charge time','FAILED')
                st['charging']=tid;st['context_task']=tid;st['phase']='CHARGING'
            elif kind=='CHARGING_COMPLETE':
                phase_is('CHARGING');require(st['charging']==tid and p0._near(st['battery'],100),
                    'CHARGING_MODEL_BREACH','Charge completion energy not conserved','FAILED')
                st['charging']=None;st['phase']='CHARGING_COMPLETE';charged.add(tid)
                out['energy_checks'].append({'task_id':tid,'checkpoint':'CHARGING_COMPLETE','battery_percent':st['battery']})
            elif kind=='INITIAL_READY':
                phase_is('CHARGING_COMPLETE' if charges[tid] else 'WAITING');st['phase']='READY'
            elif kind=='TASK_START':
                evidence={'task_id':tid,'predecessor_id':pred,'time':at,'predecessor_completed':pred in completed if pred else True,
                    'returned':pred in returned if pred else True,'landed':pred in landed if pred else True,
                    'charge_complete':tid in charged if charges[tid] else True,'actual_phase':st['phase'],'battery_percent':st['battery']}
                out['dependency_checks'].append(evidence)
                require(all(evidence[k] for k in ('predecessor_completed','returned','landed','charge_complete')),
                    'DEPENDENCY_NOT_READY','Actual predecessor/charging events not complete','FAILED')
                phase_is('READY');require(occupying('waiting'),'STATE_MUTEX_VIOLATION','Pickup waiting occupation missing','FAILED')
                require(at>=order['release_at'] and order_states[order['id']]=='PENDING','ORDER_NOT_RELEASED','Frozen order not released at fixed start','FAILED')
                require(order['weight_kg']<=drones[did]['payload_kg'],'PAYLOAD_EXCEEDED','Frozen drone payload exceeded','FAILED')
                require(tuple(task['home_position'])==st['position'],'TRAJECTORY_GAP','Task boundary is not continuous at berth')
                st.update(active_task=tid,context_task=tid,task_distance=0.0,phase='PICKUP_SERVICE')
                if energy_cursor is not None:energy_cursor[did]=0.0
                order_states[order['id']]='PICKUP_SERVICE'
            elif kind=='PICKUP_COMPLETE':
                phase_is('PICKUP_SERVICE');st['phase']='PICKUP_COMPLETE'
                out['service_checks'].append({'task_id':tid,'service':'PICKUP','seconds':at-m['task_start'],'required_seconds':SERVICE_SECONDS})
            elif kind=='TAKEOFF':
                phase_is('PICKUP_COMPLETE');require(occupying('takeoff'),'STATE_MUTEX_VIOLATION','Takeoff resources missing','FAILED')
                distance=((task['motion_knots'][-1]['offset_seconds']-SERVICE_SECONDS)*drones[did]['speed_mps']
                          if research_motion is None else research_motion.flight_distance(tid))
                drain=distance/1000*DRAIN_PER_KM
                if energy_model is not None:drain=energy_model.total(tid)['total_pp']
                out['energy_checks'].append({'task_id':tid,'checkpoint':'TAKEOFF','battery_percent':st['battery'],
                    'distance_m':distance,'flight_drain_percentage_points':drain,'predicted_return_percent':st['battery']-drain,'reserve_percent':RESERVE})
                if energy_model is not None:out['energy_checks'][-1]['synthetic_energy_components']=energy_model.total(tid)
                require(st['battery']-drain>=RESERVE-1e-7,'ENERGY_RESERVE_BREACH','Inherited battery cannot support full return reserve','FAILED')
                st['phase']='TAKEOFF';order_states[order['id']]='CARRIED'
            elif kind=='AIRBORNE':
                phase_is('TAKEOFF');require(did not in body,'STATE_MUTEX_VIOLATION','Airborne with station occupation','FAILED');st['phase']='OUTBOUND'
            elif kind=='DELIVERY_SERVICE':phase_is('OUTBOUND');st['phase']='DELIVERY_SERVICE'
            elif kind=='DELIVERED':
                phase_is('DELIVERY_SERVICE');require(order['id'] not in delivered,'DUPLICATE_DELIVERY','Order delivered twice','FAILED')
                delivered.add(order['id']);late=at>order['deadline_at'];order_states[order['id']]='DELIVERED';st['phase']='RETURNING'
                out['order_results'].append({'order_id':order['id'],'task_id':tid,'drone_id':did,'attempt_id':task['attempt_id'],
                    'state':'DELIVERED','delivered_at':at,'deadline_at':order['deadline_at'],'late_delivered':late})
                out['service_checks'].append({'task_id':tid,'service':'DELIVERY','seconds':at-m['dropoff_arrival'],'required_seconds':SERVICE_SECONDS})
                if late:fail('DEADLINE_MISSED','Delivered late; keep actual delivery and continue return',task_id=tid,time=at)
            elif kind=='STATION_ARRIVAL':
                phase_is('RETURNING');require(occupying('landing'),'STATE_MUTEX_VIOLATION','Landing occupation missing','FAILED')
                returned.add(tid);st['phase']='LANDING'
                out['energy_checks'].append({'task_id':tid,'checkpoint':'RETURN','battery_percent':st['battery'],'reserve_percent':RESERVE})
                require(st['battery']>=RESERVE-1e-7,'ENERGY_RESERVE_BREACH','Actual return below reserve','FAILED')
            elif kind=='LANDING_COMPLETE':
                phase_is('LANDING');require(occupying('waiting'),'STATE_MUTEX_VIOLATION','Post-landing ground occupation missing','FAILED')
                landed.add(tid);st['phase']='TURNAROUND'
            elif kind=='TURNAROUND_COMPLETE':
                phase_is('TURNAROUND');completed.add(tid);st['phase']='TURNAROUND_COMPLETE'
            elif kind=='READY':
                nxt=task['successors'][0] if task['successors'] else None
                phase_is('CHARGING_COMPLETE' if nxt and charges[nxt] else 'TURNAROUND_COMPLETE');st['phase']='READY'
        except p0.Rejection as e:
            fail(e.code,str(e),e.status,task_id=tid,time=at);break
    if measurements is not None:measurements['event_seconds']=time.perf_counter()-event_started
    out['simulation_time']=clock;out['processed_events']=processed
    out['final_drone_states']=copy.deepcopy(states)
    out['unreleased_resources']=[active[k] for k in sorted(active)]
    for tid,t in sorted(tasks.items()):
        if t['order_id'] not in delivered:
            out['order_results'].append({'order_id':t['order_id'],'task_id':tid,'drone_id':t['drone_id'],'attempt_id':t['attempt_id'],
                'state':order_states[t['order_id']],'delivered_at':None,'deadline_at':orders[t['order_id']]['deadline_at'],'late_delivered':False})
    out['energy_balance']={did:{'initial_percent':drones[did]['battery_percent'],'charged_percentage_points':s['gain'],
        'flight_drain_percentage_points':s['drain'],'final_percent':s['battery'],'distance_m':s['distance'],
        'conservation_error_percentage_points':drones[did]['battery_percent']+s['gain']-s['drain']-s['battery']} for did,s in states.items()}
    full=not heap and not active and len(completed)==len(tasks) and len(delivered)==len(orders) and all(s['phase']=='READY' for s in states.values())
    if not heap and not full:fail('INCOMPLETE_EXECUTION','Unresolved chain, orders, physical state or resources')
    if full:
        observed=copy.deepcopy(template);observed['reservations']=copy.deepcopy(out['executed_reservations'])
        stage_started=time.perf_counter() if measurements is not None else None
        out['executed_resource_reference']=check_resources(observed)
        if measurements is not None:measurements['executed_reference_seconds']=time.perf_counter()-stage_started
        if out['executed_resource_reference']['status']!='PASS':fail('REFERENCE_MISMATCH','Actual ledger not bound to full activity manifest')
        # Analytical continuity is proven across each common-berth boundary by
        # this synthetic state model. Task/order changes remain in raw samples;
        # they are not artificial flight discontinuities in this derived track.
        tracks={did:[Sample(row['time'],i+1,tuple(row['position']),'P0_KINEMATIC_CONTINUOUS','SYNTHETIC_REPLAY',
            battery_percent=row['battery_percent']) for i,row in enumerate(rows)] for did,rows in out['trajectories'].items()}
        detection_start=time.perf_counter() if measurements is not None else None
        out['conflict_analysis']=detect(tracks,config,start=0,end=end,prefilter=False)
        if measurements is not None:measurements['detector_seconds']=time.perf_counter()-detection_start
        if out['conflict_analysis']['unknown']:fail('TRAJECTORY_UNKNOWN','Full-chain detector has indeterminate intervals','UNVERIFIED')
    out['constraint_summary']={'time_and_deadlines':'FAIL' if out['constraint_summary']['time_and_deadlines']=='FAIL' else 'PASS' if full else 'UNVERIFIED',
        'energy_reserve':'FAIL' if out['constraint_summary']['energy_reserve']=='FAIL' else 'PASS' if full and all(abs(v['conservation_error_percentage_points'])<1e-7 for v in out['energy_balance'].values()) else 'UNVERIFIED',
        'station_resources':'FAIL' if out['constraint_summary']['station_resources']=='FAIL' else out.get('executed_resource_reference',{}).get('status','UNVERIFIED'),
        'full_trajectory_coverage':'PASS' if full and not out['conflict_analysis']['unknown'] else 'UNVERIFIED',
        'proximity':'UNVERIFIED' if not full or out['conflict_analysis']['unknown'] else 'FAIL' if out['conflict_analysis']['events'] else 'PASS',
        'unknown_pair_seconds':out['conflict_analysis']['stats']['unknown_pair_seconds'] if full else None,
        'fixed_assignments':'PASS','delivered_orders':len(delivered),'all_orders':len(orders)}
    out['declared_model_constraints_satisfied']=out['execution_status']=='COMPLETE' and full and not out['conflict_analysis']['events'] and not out['conflict_analysis']['unknown']
    return out


def evaluate_fixed_plan(plan,candidate,resource_model,limits=None):
    """Protocol-version dispatch preserves P0 results, P1 never auto-propagates."""
    if isinstance(plan,dict) and plan.get('format')==p0.PLAN_FORMAT:
        return p0.evaluate_fixed_plan(plan,candidate,resource_model,limits)
    out={'schema_version':1,'execution_version':VERSION,'status':'UNVERIFIED','reasons':[],
        'baseline':None,'candidate':None,'comparison':None,'synthetic_p1_execution':True,'full_delivery_runtime_resimulation':False}
    try:
        limits=copy.deepcopy(p0.LIMITS) if limits is None else dict(limits)
        require(set(limits)==set(p0.LIMITS) and all(finite(v) and 0<v<=p0.LIMITS[k] for k,v in limits.items()) and
            all(type(limits[k]) is int for k in ('max_events','max_output_points')),'INVALID_LIMITS','P0 bounded budgets required')
        deadline=time.perf_counter()+limits['wall_seconds']
        config,drones,orders,tasks,ph,ch,rh=_validate(plan,candidate,resource_model,limits)
        out.update(plan_fingerprint=ph,candidate_fingerprint=ch,resource_fingerprint=rh,scenario_id=plan['scenario_id'],seed=plan['seed'],
            assignment_fingerprint=plan['assignment_fingerprint'],trajectory_fingerprint=plan['trajectory_fingerprint'],
            trial_id=digest({'plan':ph,'candidate':ch,'resources':rh,'limits':limits,'version':VERSION}))
        out['baseline']=_execute(plan,drones,orders,tasks,resource_model,{tid:0 for tid in tasks},
            {tid:t['charge'] for tid,t in tasks.items()},config,limits,deadline)
        out['candidate']=_execute(plan,drones,orders,tasks,resource_model,candidate['wait_seconds_by_task'],candidate['charge_windows_by_task'],config,limits,deadline)
        out['status']=out['candidate']['execution_status'];out['reasons']=out['candidate']['reasons']
        out['declared_schedule_changes']=[{'task_id':tid,'baseline_start':tasks[tid]['task_start'],
            'candidate_start':tasks[tid]['task_start']+candidate['wait_seconds_by_task'][tid],
            'baseline_charge':copy.deepcopy(tasks[tid]['charge']),'candidate_charge':copy.deepcopy(candidate['charge_windows_by_task'][tid]),
            'reason':candidate['change_reasons_by_task'][tid]} for tid in sorted(tasks)]
        if all(out[k]['conflict_analysis'] is not None for k in ('baseline','candidate')):
            out['comparison']=_comparison(out['baseline']['conflict_analysis'],out['candidate']['conflict_analysis'])
            out['comparison'].update(resource_comparable=all(out[k]['resource_reference']['status']=='PASS' for k in ('baseline','candidate')),
                order_denominator=len(orders),total_declared_delay_seconds=sum(candidate['wait_seconds_by_task'].values()),
                on_time_before=sum(r['state']=='DELIVERED' and not r['late_delivered'] for r in out['baseline']['order_results']),
                on_time_after=sum(r['state']=='DELIVERED' and not r['late_delivered'] for r in out['candidate']['order_results']))
    except p0.Rejection as e:out['status']=e.status;out['reasons']=[{'code':e.code,'message':str(e)}]
    except (KeyError,ValueError,TypeError,IndexError,AttributeError,OverflowError) as e:
        out['status']='UNVERIFIED';out['reasons']=[{'code':'INPUT_SCHEMA','message':str(e)}]
    return out
