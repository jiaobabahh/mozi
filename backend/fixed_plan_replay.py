"""P0 fixed-assignment, synthetic-only discrete-event executor.

No DeliveryRun, dispatcher, store, API or clock thread. COMPLETE describes model
execution, not flight safety or the legacy feasibility evaluator's FEASIBLE.
"""
import copy
import heapq
import math
import time

from algorithms.city_delivery import LocalFrame, DRAIN_PER_KM, RESERVE, CHARGE_PER_SECOND, SERVICE_SECONDS
from algorithms.trajectory_conflicts import Config, Sample, detect, digest, finite, to_enu, _validate_config
from algorithms.predeparture_delay import _comparison
from experiments.resource_reference import check_resources

VERSION = 'fixed-plan-replay-p0-v1'
PLAN_FORMAT = 'mozi-fixed-plan-p0-v1'
PARAMETERS = {'drain_percent_per_km': DRAIN_PER_KM, 'reserve_percent': RESERVE,
              'charge_percent_per_second': CHARGE_PER_SECOND, 'service_seconds': SERVICE_SECONDS}
SEMANTICS = {'station_occupation': 'WAITING_POOL_INCLUDES_PICKUP_TURNAROUND_AND_POSTFLIGHT',
             'flight': 'FIXED_ALTITUDE_LINEAR_LEGS_STATIONARY_TAKEOFF_LANDING',
             'membership': 'EXPLICIT_SYNTHETIC_SEPARATED_BERTHS_WITHIN_ONE_VIRTUAL_STATION'}
LIMITS = {'max_sim_seconds': 3600, 'max_events': 10000, 'max_output_points': 10000,
          'wall_seconds': 30}


class Rejection(Exception):
    def __init__(self, code, message, status='UNVERIFIED'):
        super().__init__(message)
        self.code, self.status = code, status


def _require(condition, code, message, status='UNVERIFIED'):
    if not condition:
        raise Rejection(code, message, status)


def _near(a, b):
    return finite(a) and finite(b) and math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-7)


def _position(value, config):
    _require(isinstance(value, list) and len(value) == 3, 'TRAJECTORY_GAP', 'Explicit WGS84 position required')
    try:
        to_enu(value, config)
    except (ValueError, TypeError):
        raise Rejection('TRAJECTORY_GAP', 'Invalid WGS84 position')
    return tuple(value)


def _validate(plan, candidate, resource_model, limits):
    _require(isinstance(plan, dict) and isinstance(candidate, dict) and isinstance(resource_model, dict),
             'INPUT_SCHEMA', 'Objects required')
    try:
        plan_hash, candidate_hash, resource_hash = map(digest, (plan, candidate, resource_model))
    except (ValueError, TypeError):
        raise Rejection('INPUT_SCHEMA', 'Finite JSON inputs required')
    _require(plan.get('format') == PLAN_FORMAT and plan.get('execution_version') == VERSION,
             'MODEL_UNSUPPORTED', 'P0 explicit execution protocol required')
    plan_keys = {'format','execution_version','source_kind','model_assumption_reference','scenario_id','seed',
        'scenario_version','coordinate_system','window','model_parameters','waiting_energy_model','environment',
        'manifest_complete','dynamic_orders','faults','station_id','station_berths','detector_config','drones',
        'orders','tasks','task_order','assignments','assignment_fingerprint','trajectory_fingerprint','execution_semantics'}
    _require(set(plan) == plan_keys, 'MODEL_UNSUPPORTED', 'Unknown or incomplete plan fields; no silent task/input truncation')
    _require(set(candidate) == {'format','execution_version','candidate_id','wait_anchor','wait_seconds_by_task',
        'parent_plan_fingerprint','assignment_fingerprint','trajectory_fingerprint','resource_model_fingerprint'} and
        isinstance(candidate.get('candidate_id'),str) and bool(candidate['candidate_id']),
        'MODEL_UNSUPPORTED', 'Unknown or incomplete candidate schema')
    _require(plan.get('source_kind') == 'SYNTHETIC_TEST' and isinstance(plan.get('model_assumption_reference'),str) and plan['model_assumption_reference'],
             'SOURCE_UNVERIFIED', 'Only explicitly declared synthetic plans are supported')
    _require(isinstance(plan.get('scenario_id'), str) and bool(plan['scenario_id']) and
             type(plan.get('seed')) is int and isinstance(plan.get('scenario_version'), str),
             'PLAN_BINDING_MISMATCH', 'Scenario ID, seed and version required')
    _require(plan.get('coordinate_system') == 'WGS84_DEGREES_ELLIPSOID_METERS' and
             plan.get('model_parameters') == PARAMETERS and
             plan.get('waiting_energy_model') == 'DISTANCE_ONLY_NO_STATIONARY_DRAIN' and
             plan.get('execution_semantics') == SEMANTICS,
             'MODEL_UNSUPPORTED', 'Explicit existing distance battery and service model required')
    _require(plan.get('dynamic_orders') == [] and plan.get('faults') == [] and
             plan.get('environment') == {'model': 'UNCONSTRAINED_SYNTHETIC_SPACE', 'obstacles': []},
             'MODEL_UNSUPPORTED', 'P0 supports no dynamic inputs, faults or obstacle planning')
    _require(plan.get('manifest_complete') is True, 'INCOMPLETE_MANIFEST', 'Complete task/order/assignment manifest required')
    try:
        config = Config(**plan['detector_config'])
        _validate_config(config)
    except (KeyError, TypeError, ValueError):
        raise Rejection('DETECTOR_CONFIG', 'Valid explicit detector Config required')
    window = plan.get('window', {})
    _require(window.get('unit') == 'simulation_seconds', 'TIME_UNIT_UNVERIFIED', 'Window units must be explicit simulation seconds')
    start, end = window.get('start'), window.get('end')
    _require(finite(start) and finite(end) and 0 <= start < end, 'UNKNOWN_DURATION', 'Bounded simulation window required')
    _require(start == 0, 'MODEL_UNSUPPORTED', 'P0 simulation origin must be zero; no historical absolute-time coercion')
    _require(end-start <= limits['max_sim_seconds'], 'TIME_LIMIT', 'Simulation window budget', 'ABORTED')
    drones, orders, tasks = (plan.get(k) for k in ('drones', 'orders', 'tasks'))
    _require(all(isinstance(v, list) and len(v) == 2 for v in (drones, orders, tasks)),
             'MODEL_UNSUPPORTED', 'Exactly two drones, two orders and two tasks required')
    def indexed(rows):
        _require(all(isinstance(r, dict) and isinstance(r.get('id'), str) and r['id'] for r in rows),
                 'INPUT_SCHEMA', 'Nonempty unique IDs required')
        values = {r['id']: r for r in rows}
        _require(len(values) == len(rows), 'PLAN_BINDING_MISMATCH', 'Duplicate identity')
        return values
    drones, orders, tasks = map(indexed, (drones, orders, tasks))
    _require(all(t.get('successors') == [] for t in tasks.values()),
             'MODEL_UNSUPPORTED', 'Nonempty or unknown successor chain not supported')
    expected_assignments = sorted([{'task_id': t['id'], 'drone_id': t.get('drone_id'),
        'order_id': t.get('order_id'), 'attempt_id': t.get('attempt_id')} for t in tasks.values()], key=lambda x:x['task_id'])
    _require(plan.get('assignments') == expected_assignments and
             plan.get('assignment_fingerprint') == digest(expected_assignments) and
             candidate.get('assignment_fingerprint') == digest(expected_assignments),
             'PLAN_BINDING_MISMATCH', 'Frozen task/order/drone/attempt binding differs')
    _require(set(t.get('drone_id') for t in tasks.values()) == set(drones) and
             set(t.get('order_id') for t in tasks.values()) == set(orders) and
             len({t.get('attempt_id') for t in tasks.values()}) == 2 and
             all(isinstance(t.get('attempt_id'), str) and t['attempt_id'] for t in tasks.values()),
             'PLAN_BINDING_MISMATCH', 'One unique task/attempt per drone and order required')
    _require(plan.get('task_order') == {t['drone_id']: [t['id']] for t in tasks.values()},
             'MODEL_UNSUPPORTED', 'Complete one-task chains required; no truncation')
    _require(candidate.get('format') == 'mozi-fixed-plan-candidate-p0-v1' and
             candidate.get('execution_version') == VERSION and candidate.get('parent_plan_fingerprint') == plan_hash and
             candidate.get('trajectory_fingerprint') == plan.get('trajectory_fingerprint') and
             candidate.get('resource_model_fingerprint') == resource_hash and
             candidate.get('wait_anchor') == 'TASK_START_BEFORE_PICKUP_SERVICE',
             'PLAN_BINDING_MISMATCH', 'Candidate version, source, geometry, resources or wait semantics differ')
    waits = candidate.get('wait_seconds_by_task')
    _require(isinstance(waits, dict) and set(waits) == set(tasks) and
             all(finite(w) and 0 <= w <= 120 for w in waits.values()),
             'UNKNOWN_DURATION', 'Explicit bounded wait vector for both tasks required')
    stations = resource_model.get('stations')
    _require(isinstance(stations, list) and len(stations) == 1, 'MODEL_UNSUPPORTED', 'Exactly one synthetic resource station required')
    _require(resource_model.get('required_activities') == [] and resource_model.get('reservations') == [],
             'MISSING_RESOURCE_EVIDENCE', 'Resource input is inventory only; supplied expected bookings are not executable truth')
    empty_check = check_resources(resource_model)
    _require(empty_check['status'] == 'PASS' and resource_model.get('window') == window,
             'MISSING_RESOURCE_EVIDENCE', 'Complete task26 resource inventory, provenance, relationships and matching window required')
    sid = stations[0]['id']
    berths = plan.get('station_berths')
    _require(isinstance(berths, dict) and set(berths) == set(drones),
             'MISSING_RESOURCE_EVIDENCE', 'Explicit station membership/holding coordinates for each drone required')
    _require(plan.get('station_id') == sid, 'MISSING_RESOURCE_EVIDENCE', 'Station identity mismatch')
    geometry = {key: value.get('motion_knots') for key, value in sorted(tasks.items())}
    _require(plan.get('trajectory_fingerprint') == digest(geometry), 'PLAN_BINDING_MISMATCH', 'Original motion evidence changed')
    frame = LocalFrame(config.origin_lon, config.origin_lat)
    east, north = frame.scales()
    def distance(a, b):
        return math.hypot((a[0]-b[0])*east, (a[1]-b[1])*north)
    for tid, task in sorted(tasks.items()):
        drone, order = drones[task['drone_id']], orders[task['order_id']]
        _require(set(task) <= {'id','drone_id','order_id','attempt_id','station_id','successors','task_start',
            'home_position','pickup_position','dropoff_position','service_seconds','takeoff_seconds',
            'landing_seconds','turnaround_seconds','charge','motion_knots'},
            'MODEL_UNSUPPORTED', 'Unsupported task properties or motion discontinuities')
        _require(set(drone) == {'id','station_id','speed_mps','payload_kg','battery_percent'} and
                 set(order) == {'id','weight_kg','release_at','deadline_at'},
                 'MODEL_UNSUPPORTED', 'Unsupported drone or order model')
        _require(task.get('station_id') == sid and drone.get('station_id') == sid,
                 'MISSING_RESOURCE_EVIDENCE', 'Unknown home station')
        home = _position(task.get('home_position'), config)
        _require(berths[drone['id']] == list(home) and task.get('pickup_position') == list(home),
                 'MODEL_UNSUPPORTED', 'P0 pickup must be at the declared holding position')
        drop = _position(task.get('dropoff_position'), config)
        _require(home[2] == drop[2], 'MODEL_UNSUPPORTED', 'P0 fixed altitude model only')
        for field in ('takeoff_seconds', 'landing_seconds', 'turnaround_seconds'):
            _require(finite(task.get(field)) and task[field] > 0, 'UNKNOWN_DURATION', 'Explicit positive '+field+' required')
        _require(task.get('service_seconds') == SERVICE_SECONDS, 'MODEL_UNSUPPORTED', 'Existing 30-second pickup and delivery services required')
        _require(finite(task.get('task_start')) and task['task_start'] >= start and
                 finite(drone.get('speed_mps')) and 0 < drone['speed_mps'] <= config.max_speed_mps,
                 'UNKNOWN_DURATION', 'Valid start and speed required')
        _require(finite(drone.get('battery_percent')) and 0 <= drone['battery_percent'] <= 100 and
                 finite(drone.get('payload_kg')) and drone['payload_kg'] > 0 and
                 finite(order.get('weight_kg')) and order['weight_kg'] > 0 and
                 finite(order.get('release_at')) and order['release_at'] == start and
                 finite(order.get('deadline_at')),
                 'INPUT_SCHEMA', 'Explicit battery, payload, release and absolute deadline required')
        travel = distance(home, drop)/drone['speed_mps']
        _require(travel > 0, 'TRAJECTORY_GAP', 'Nonempty outbound and return required')
        expected = [(0, home), (travel, drop), (travel+SERVICE_SECONDS, drop), (2*travel+SERVICE_SECONDS, home)]
        knots = task.get('motion_knots')
        _require(isinstance(knots, list) and len(knots) == 4 and all(isinstance(k, dict) and
                 set(k) == {'offset_seconds','position'} and
                 _near(k.get('offset_seconds'), at) and k.get('position') == list(pos)
                 for k, (at, pos) in zip(knots, expected)),
                 'TRAJECTORY_GAP', 'Full, continuous, speed/service-bound original motion knots required')
        charge = task.get('charge')
        _require('charge' in task, 'MISSING_RESOURCE_EVIDENCE', 'Explicit charge window or null required')
        if charge is not None:
            _require(isinstance(charge, dict) and set(charge) == {'start','seconds'} and finite(charge.get('start')) and finite(charge.get('seconds')) and
                     start <= charge['start'] and charge['seconds'] > 0 and
                     charge['start']+charge['seconds'] <= task['task_start'] and
                     _near(charge['seconds'], (100-drone['battery_percent'])/CHARGE_PER_SECOND),
                     'CHARGING_MODEL', 'Locked pre-task full-charge window must match existing charge rate')
    return config, drones, orders, tasks, plan_hash, candidate_hash, resource_hash


def _compile(plan, tasks, waits):
    """Derive actions from task semantics, never from expected reservation tables."""
    actions, milestones = [], {}
    start, end = plan['window']['start'], plan['window']['end']
    for tid, task in sorted(tasks.items()):
        at = task['task_start'] + waits[tid]
        takeoff = at + SERVICE_SECONDS
        air = takeoff + task['takeoff_seconds']
        drop = air + task['motion_knots'][1]['offset_seconds']
        delivered = drop + SERVICE_SECONDS
        returned = air + task['motion_knots'][-1]['offset_seconds']
        landed = returned + task['landing_seconds']
        ready = landed + task['turnaround_seconds']
        _require(ready <= end, 'TIME_LIMIT', 'Task, landing and turnaround extend beyond declared window', 'ABORTED')
        milestones[tid] = {'task_start': at, 'pickup_complete': takeoff, 'takeoff_start': takeoff,
            'first_airborne_motion': air, 'dropoff_arrival': drop, 'delivered_at': delivered,
            'station_arrival': returned, 'landing_complete': landed, 'turnaround_complete': ready, 'ready_at': ready}
        def action(suffix, kind, a, b):
            if a == b:
                return
            actions.append({'id': tid+':'+suffix, 'task_id': tid, 'drone_id': task['drone_id'],
                'station_id': task['station_id'], 'action': kind, 'start': a, 'end': b})
        charge = task['charge']
        if charge:
            action('initial-wait', 'waiting', start, charge['start'])
            action('charge', 'charging', charge['start'], charge['start']+charge['seconds'])
            initial_wait = charge['start']+charge['seconds']
        else:
            initial_wait = start
        action('preflight-wait', 'waiting', initial_wait, takeoff)
        action('takeoff', 'takeoff', takeoff, air)
        action('landing', 'landing', returned, landed)
        # Turnaround occupies the declared ordinary ground pool, then stays there
        # through the analysis horizon; no unmodeled disappearance after READY.
        action('postflight-wait', 'waiting', landed, end)
    return actions, milestones


def _motion(task, m, at, drone):
    home = task['home_position']
    knots = task['motion_knots']
    elapsed = at-m['first_airborne_motion']
    if elapsed <= 0:
        pos, flown = home, 0.0
    else:
        flown = 0.0
        pos = home
        for left, right in zip(knots, knots[1:]):
            duration = right['offset_seconds']-left['offset_seconds']
            fraction = max(0.0, min(1.0, (elapsed-left['offset_seconds'])/duration))
            if left['position'] != right['position']:
                flown += duration*fraction*drone['speed_mps']
            if elapsed >= left['offset_seconds']:
                pos = [a+(b-a)*fraction for a, b in zip(left['position'], right['position'])]
    battery = drone['battery_percent']
    charge = task['charge']
    if charge:
        battery += max(0, min(charge['seconds'], at-charge['start']))*CHARGE_PER_SECOND
    return tuple(pos), battery-flown/1000*DRAIN_PER_KM, flown


def _execute(plan, drones, orders, tasks, resource_model, waits, config, limits, deadline):
    result = {'execution_status': 'UNVERIFIED', 'reasons': [], 'events': [], 'resource_ledger': [],
        'executed_reservations': [], 'trajectories': {}, 'order_results': [], 'milestones': {},
        'unreleased_resources': [], 'conflict_analysis': None, 'resource_reference': None,
        'energy_checks': [], 'service_checks': [],
        'scope': 'COMPLETE_ONLY_WITHIN_EXPLICIT_SYNTHETIC_P0_MODEL_NOT_REAL_SAFETY'}
    def fail(code, message, status='FAILED', **details):
        result['reasons'].append({'code': code, 'message': message, **details})
        result['execution_status'] = status
    try:
        actions, milestones = _compile(plan, tasks, waits)
    except Rejection as error:
        fail(error.code, str(error), error.status)
        return result
    result['milestones'] = milestones
    template = copy.deepcopy(resource_model)
    template['required_activities'] = copy.deepcopy(actions)
    template['reservations'] = copy.deepcopy(actions)
    # Independent full intended-table result, not an execution oracle.
    result['resource_reference'] = check_resources(template)
    if result['resource_reference']['status'] == 'UNVERIFIED':
        fail('MISSING_RESOURCE_EVIDENCE', 'Compiled activity evidence not verifiable', 'UNVERIFIED')
        return result
    heap, serial = [], 0
    def push(at, priority, tid, kind, payload=None):
        nonlocal serial
        serial += 1
        heapq.heappush(heap, (at, priority, tid, serial, kind, payload))
    for action in actions:
        push(action['start'], 20, action['task_id'], 'ACQUIRE', action)
        push(action['end'], 0, action['task_id'], 'RELEASE', action)
    business = [('task_start', 'PICKUP_SERVICE_START'), ('pickup_complete', 'PICKUP_SERVICE_COMPLETE'),
        ('takeoff_start', 'TAKEOFF_START'), ('first_airborne_motion', 'AIRBORNE'),
        ('dropoff_arrival', 'DROPOFF_SERVICE_START'), ('delivered_at', 'DELIVERED'),
        ('station_arrival', 'STATION_ARRIVAL'), ('landing_complete', 'LANDING_COMPLETE'),
        ('turnaround_complete', 'TURNAROUND_COMPLETE'), ('ready_at', 'READY')]
    for tid, task in sorted(tasks.items()):
        for index, (milestone, kind) in enumerate(business):
            push(milestones[tid][milestone], 30+index, tid, kind)
        if task['charge']:
            push(task['charge']['start'], 25, tid, 'CHARGING_START')
            push(task['charge']['start']+task['charge']['seconds'], 10, tid, 'CHARGING_COMPLETE')
    start, end = plan['window']['start'], plan['window']['end']
    times = {start, end, *[e[0] for e in heap]}
    step = min(5.0, config.max_gap_s)
    _require((end-start)/step <= limits['max_output_points']/2, 'POINT_LIMIT', 'Sampling output budget', 'ABORTED')
    t = start
    while t < end:
        times.add(t)
        t = min(end, t+step)
    _require(len(times)*2 <= limits['max_output_points'], 'POINT_LIMIT', 'Sampling/checkpoint output budget', 'ABORTED')
    for t in sorted(times):
        push(t, 100, '', 'SAMPLE')
    station = resource_model['stations'][0]
    claims, pools = station['action_claims'], station['pools']
    occupancy = {key: 0 for key in pools}
    active, body = {}, {}
    phase = {key: 'WAITING' for key in drones}
    order_states = {key: 'ASSIGNED' for key in orders}
    delivered, ready, traces = set(), set(), {key: [] for key in drones}
    result['execution_status'] = 'COMPLETE'
    processed = 0
    while heap:
        if processed >= limits['max_events'] or time.perf_counter() > deadline:
            fail('EXECUTION_BUDGET', 'Event or wall-time budget exhausted', 'ABORTED')
            break
        at, priority, tid, _, kind, payload = heapq.heappop(heap)
        processed += 1
        task = tasks.get(tid)
        did = task['drone_id'] if task else None
        eid = 'E'+str(processed).zfill(5)
        result['events'].append({'id': eid, 'time': at, 'kind': kind, 'priority': priority,
            'task_id': tid or None, 'drone_id': did, 'order_id': task['order_id'] if task else None,
            'attempt_id': task['attempt_id'] if task else None})
        if kind in ('ACQUIRE', 'RELEASE'):
            action = payload
            requested = claims[action['action']]
            acquire = kind == 'ACQUIRE'
            valid = (did not in body and all(occupancy[c['pool_id']]+c['units'] <= pools[c['pool_id']] for c in requested)) if acquire else action['id'] in active
            for claim in sorted(requested, key=lambda c:c['pool_id']):
                pid, units = claim['pool_id'], claim['units']
                before = occupancy[pid]
                after = before+(units if acquire else -units) if valid else before
                result['resource_ledger'].append({'time': at, 'event_id': eid, 'reservation_id': action['id'],
                    'station_id': station['id'], 'pool_id': pid, 'drone_id': did, 'task_id': tid,
                    'action': action['action'], 'operation': kind, 'units': units,
                    'occupied_before': before, 'occupied_after': after, 'capacity': pools[pid],
                    'status': 'SUCCESS' if valid else 'DENIED'})
                if valid:
                    occupancy[pid] = after
            if not valid:
                fail('CAPACITY_OR_MUTEX' if acquire else 'RESOURCE_RELEASE_UNRESOLVED',
                     'Atomic multi-pool request failed; no shift or reassignment', task_id=tid, time=at)
                break
            if acquire:
                body[did] = action['id']
                active[action['id']] = action
                result['executed_reservations'].append(copy.deepcopy(action))
            else:
                del active[action['id']]
                del body[did]
        elif kind == 'SAMPLE':
            for key in sorted(tasks):
                current = tasks[key]
                drone = drones[current['drone_id']]
                pos, battery, distance = _motion(current, milestones[key], at, drone)
                traces[drone['id']].append({'time': at, 'position': list(pos), 'battery_percent': battery,
                    'distance_m': distance, 'phase': phase[drone['id']], 'task_id': key,
                    'order_id': current['order_id'], 'order_state': order_states[current['order_id']],
                    'attempt_id': current['attempt_id'], 'continuity': 'EXPLICIT_P0_PIECEWISE_LINEAR_MODEL'})
        else:
            m, drone, order = milestones[tid], drones[did], orders[task['order_id']]
            expected_phase = {'PICKUP_SERVICE_START':'WAITING','PICKUP_SERVICE_COMPLETE':'PICKUP_SERVICE',
                'TAKEOFF_START':'PICKUP_COMPLETE','AIRBORNE':'TAKEOFF','DROPOFF_SERVICE_START':'OUTBOUND',
                'DELIVERED':'DELIVERY_SERVICE','STATION_ARRIVAL':'RETURNING','LANDING_COMPLETE':'LANDING',
                'TURNAROUND_COMPLETE':'TURNAROUND','READY':'TURNAROUND_COMPLETE',
                'CHARGING_START':'WAITING','CHARGING_COMPLETE':'CHARGING'}[kind]
            if phase[did] != expected_phase:
                fail('EVENT_SEQUENCE_INVALID', 'Required phase not reached', task_id=tid,
                     expected_phase=expected_phase, actual_phase=phase[did], event=kind)
                break
            required_action = {'PICKUP_SERVICE_START':'waiting','TAKEOFF_START':'takeoff',
                'STATION_ARRIVAL':'landing','LANDING_COMPLETE':'waiting',
                'TURNAROUND_COMPLETE':'waiting','READY':'waiting','CHARGING_START':'charging'}.get(kind)
            if required_action and (did not in body or active[body[did]]['action'] != required_action):
                fail('STATE_MUTEX_VIOLATION', 'Required station occupation not acquired', task_id=tid, event=kind)
                break
            if kind == 'PICKUP_SERVICE_START':
                if at < order['release_at']:
                    fail('ORDER_NOT_RELEASED', 'Fixed task begins before order release', task_id=tid)
                    break
                if order['weight_kg'] > drone['payload_kg']:
                    fail('PAYLOAD_EXCEEDED', 'Frozen drone cannot carry this order', task_id=tid)
                    break
                phase[did], order_states[order['id']] = 'PICKUP_SERVICE', 'PICKUP_SERVICE'
            elif kind == 'PICKUP_SERVICE_COMPLETE':
                result['service_checks'].append({'task_id':tid,'service':'PICKUP','start':m['task_start'],
                    'end':at,'seconds':at-m['task_start'],'required_seconds':SERVICE_SECONDS,'status':'PASS'})
                phase[did] = 'PICKUP_COMPLETE'
            elif kind == 'TAKEOFF_START':
                _, battery, _ = _motion(task, m, at, drone)
                required = (task['motion_knots'][-1]['offset_seconds']-SERVICE_SECONDS)*drone['speed_mps']/1000*DRAIN_PER_KM
                result['energy_checks'].append({'task_id':tid,'distance_m':required/DRAIN_PER_KM*1000,
                    'departure_battery_percent':battery,'flight_drain_percentage_points':required,
                    'predicted_return_percent':battery-required,'reserve_percent':RESERVE,
                    'stationary_drain_percentage_points':0.0,'charge_gain_percentage_points':battery-drone['battery_percent'],
                    'status':'PASS' if battery-required >= RESERVE-1e-7 else 'FAIL',
                    'basis':'Existing distance-only percentage-point model, not Wh or real standby power'})
                if battery-required < RESERVE-1e-7:
                    fail('ENERGY_RESERVE_BREACH', 'Full round-trip reserve unavailable; no automatic charging',
                         task_id=tid, departure_battery_percent=battery, required_drain_percentage_points=required,
                         predicted_return_percent=battery-required, reserve_percent=RESERVE)
                    break
                phase[did], order_states[order['id']] = 'TAKEOFF', 'CARRIED'
            elif kind == 'AIRBORNE':
                if did in body:
                    fail('STATE_MUTEX_VIOLATION', 'Airborne while station resource still held', task_id=tid)
                    break
                phase[did] = 'OUTBOUND'
            elif kind == 'DROPOFF_SERVICE_START':
                phase[did] = 'DELIVERY_SERVICE'
            elif kind == 'DELIVERED':
                _require(order['id'] not in delivered, 'DUPLICATE_DELIVERY', 'Duplicate delivery', 'FAILED')
                delivered.add(order['id'])
                result['service_checks'].append({'task_id':tid,'service':'DELIVERY','start':m['dropoff_arrival'],
                    'end':at,'seconds':at-m['dropoff_arrival'],'required_seconds':SERVICE_SECONDS,'status':'PASS'})
                late = at > order['deadline_at']
                result['order_results'].append({'order_id': order['id'], 'task_id': tid, 'drone_id': did,
                    'attempt_id': task['attempt_id'], 'state': 'DELIVERED', 'delivered_at': at,
                    'deadline_at': order['deadline_at'], 'late_delivered': late})
                phase[did], order_states[order['id']] = 'RETURNING', 'DELIVERED'
                if late:
                    # Lateness violates candidate acceptance, never falsifies a delivered order as FAILED.
                    fail('DEADLINE_MISSED', 'Delivered late; continue return/landing for complete evidence', task_id=tid)
            elif kind == 'STATION_ARRIVAL':
                phase[did] = 'LANDING'
                _, battery, distance = _motion(task, m, at, drone)
                result['energy_checks'].append({'task_id':tid,'checkpoint':'STATION_ARRIVAL',
                    'actual_return_percent':battery,'distance_m':distance,'reserve_percent':RESERVE,
                    'status':'PASS' if battery >= RESERVE-1e-7 else 'FAIL'})
                if battery < RESERVE-1e-7:
                    fail('ENERGY_RESERVE_BREACH', 'Executed return violates reserve', task_id=tid)
            elif kind == 'LANDING_COMPLETE':
                phase[did] = 'TURNAROUND'
            elif kind == 'READY':
                phase[did] = 'READY'
                ready.add(did)
            elif kind == 'TURNAROUND_COMPLETE':
                phase[did] = 'TURNAROUND_COMPLETE'
            elif kind == 'CHARGING_START':
                phase[did] = 'CHARGING'
            elif kind == 'CHARGING_COMPLETE':
                phase[did] = 'WAITING'
    result['processed_events'] = processed
    result['unreleased_resources'] = [active[key] for key in sorted(active)]
    result['simulation_time'] = result['events'][-1]['time'] if result['events'] else start
    result['trajectories'] = traces
    for tid, task in sorted(tasks.items()):
        if task['order_id'] not in delivered:
            result['order_results'].append({'order_id': task['order_id'], 'task_id': tid, 'drone_id': task['drone_id'],
                'attempt_id': task['attempt_id'], 'state': order_states[task['order_id']], 'delivered_at': None,
                'deadline_at': orders[task['order_id']]['deadline_at'], 'late_delivered': False})
    if not heap and (active or len(ready) != 2 or len(delivered) != 2):
        fail('INCOMPLETE_EXECUTION', 'Work or resources remain unresolved')
    if not heap and not active and len(ready) == 2:
        observed = copy.deepcopy(template)
        observed['reservations'] = copy.deepcopy(result['executed_reservations'])
        result['executed_resource_reference'] = check_resources(observed)
        if result['executed_resource_reference']['status'] != 'PASS':
            fail('REFERENCE_MISMATCH', 'Executed ledger differs from independent reference')
        tracks = {did: [Sample(row['time'], i+1, tuple(row['position']), 'P0_KINEMATIC_CONTINUOUS',
            'SYNTHETIC_REPLAY', row['order_id'], row['attempt_id'], battery_percent=row['battery_percent'])
            for i, row in enumerate(rows)] for did, rows in traces.items()}
        result['conflict_analysis'] = detect(tracks, config, start=start, end=end, prefilter=False)
        if result['conflict_analysis']['unknown']:
            fail('TRAJECTORY_UNKNOWN', 'Conflict detector reports indeterminate intervals', 'UNVERIFIED')
    result['declared_model_constraints_satisfied'] = (result['execution_status'] == 'COMPLETE' and
        result['conflict_analysis'] is not None and not result['conflict_analysis']['events'] and
        not result['conflict_analysis']['unknown'])
    result['frozen_assignments'] = copy.deepcopy(plan['assignments'])
    return result


def evaluate_fixed_plan(plan, candidate, resource_model, limits=None):
    """Compare baseline and one declared delay vector; never search or redispatch.

    COMPLETE may still contain detected proximity. Consult the separate model-
    acceptance flag; no real historical feasibility record is modified.
    """
    output = {'schema_version': 1, 'execution_version': VERSION, 'status': 'UNVERIFIED',
        'reasons': [], 'baseline': None, 'candidate': None, 'comparison': None,
        'full_delivery_runtime_resimulation': False, 'synthetic_p0_execution': True}
    try:
        limits = LIMITS.copy() if limits is None else dict(limits)
        _require(set(limits) == set(LIMITS) and all(finite(v) and v > 0 for v in limits.values()) and
                 all(type(limits[k]) is int for k in ('max_events', 'max_output_points')) and
                 all(limits[k] <= LIMITS[k] for k in LIMITS), 'INVALID_LIMITS', 'Explicit positive limits within P0 hard budgets required')
        deadline = time.perf_counter()+limits['wall_seconds']
        config, drones, orders, tasks, ph, ch, rh = _validate(plan, candidate, resource_model, limits)
        output.update(plan_fingerprint=ph, candidate_fingerprint=ch, resource_fingerprint=rh,
            assignment_fingerprint=plan['assignment_fingerprint'], trajectory_fingerprint=plan['trajectory_fingerprint'],
            scenario_id=plan['scenario_id'], seed=plan['seed'], scenario_version=plan['scenario_version'],
            trial_id=digest({'plan': ph, 'candidate': ch, 'resources': rh, 'limits': limits, 'version': VERSION}))
        output['baseline'] = _execute(plan, drones, orders, tasks, resource_model, {key: 0 for key in tasks}, config, limits, deadline)
        output['candidate'] = _execute(plan, drones, orders, tasks, resource_model, candidate['wait_seconds_by_task'], config, limits, deadline)
        output['status'] = output['candidate']['execution_status']
        output['reasons'] = output['candidate']['reasons']
        if all(output[key]['conflict_analysis'] is not None for key in ('baseline', 'candidate')):
            output['comparison'] = _comparison(output['baseline']['conflict_analysis'], output['candidate']['conflict_analysis'])
            output['comparison']['baseline_resource_status'] = output['baseline']['resource_reference']['status']
            output['comparison']['candidate_resource_status'] = output['candidate']['resource_reference']['status']
            output['comparison']['resource_comparable'] = all(output[key]['resource_reference']['status'] == 'PASS' for key in ('baseline', 'candidate'))
            output['comparison']['wait_seconds_by_task'] = copy.deepcopy(candidate['wait_seconds_by_task'])
            output['comparison']['total_wait_seconds'] = sum(candidate['wait_seconds_by_task'].values())
            output['comparison']['on_time_before'] = sum(not r['late_delivered'] for r in output['baseline']['order_results'] if r['state']=='DELIVERED')
            output['comparison']['on_time_after'] = sum(not r['late_delivered'] for r in output['candidate']['order_results'] if r['state']=='DELIVERED')
            output['comparison']['order_denominator'] = 2
    except Rejection as error:
        output['status'] = error.status
        output['reasons'] = [{'code': error.code, 'message': str(error)}]
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError) as error:
        output['status'] = 'UNVERIFIED'
        output['reasons'] = [{'code': 'INPUT_SCHEMA', 'message': str(error)}]
    return output
