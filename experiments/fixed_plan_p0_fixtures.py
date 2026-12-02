"""Hand-specified synthetic P0 plans and independent arithmetic expectations.

Does not call the executor to construct expected outcomes. The one station is an
explicit virtual facility with two separated fixed-altitude holding berths.
"""
import copy
from dataclasses import asdict

from algorithms.city_delivery import LocalFrame
from algorithms.trajectory_conflicts import Config, digest
from backend.fixed_plan_replay import VERSION, PLAN_FORMAT, PARAMETERS, SEMANTICS
from experiments.resource_fixtures import document, station


def bind(plan, candidate, resources):
    """Seal newly authored fixtures; a hash is integrity binding, not certification."""
    plan['assignments'] = sorted([{'task_id': t['id'], 'drone_id': t['drone_id'],
        'order_id': t['order_id'], 'attempt_id': t['attempt_id']} for t in plan['tasks']], key=lambda x:x['task_id'])
    plan['assignment_fingerprint'] = digest(plan['assignments'])
    plan['trajectory_fingerprint'] = digest({t['id']:t['motion_knots'] for t in sorted(plan['tasks'], key=lambda t:t['id'])})
    candidate.update(parent_plan_fingerprint=digest(plan), assignment_fingerprint=plan['assignment_fingerprint'],
        trajectory_fingerprint=plan['trajectory_fingerprint'], resource_model_fingerprint=digest(resources))
    return plan, candidate, resources


def fixture(name='delay_two'):
    geo = LocalFrame(0, 0)
    def point(x, y):
        p = geo.to_geo((x, y), 100)
        return [p['lon'], p['lat'], p['alt']]
    plan = {'format': PLAN_FORMAT, 'execution_version': VERSION, 'source_kind':'SYNTHETIC_TEST',
        'model_assumption_reference':'task27-hand-authored-not-real-station-measurements',
        'scenario_id':'p0-'+name, 'seed':42, 'scenario_version':'synthetic-p0-v1',
        'coordinate_system':'WGS84_DEGREES_ELLIPSOID_METERS', 'window':{'start':0, 'end':150, 'unit':'simulation_seconds'},
        'model_parameters':copy.deepcopy(PARAMETERS), 'waiting_energy_model':'DISTANCE_ONLY_NO_STATIONARY_DRAIN',
        'execution_semantics':copy.deepcopy(SEMANTICS),
        'environment':{'model':'UNCONSTRAINED_SYNTHETIC_SPACE','obstacles':[]},
        'manifest_complete':True, 'dynamic_orders':[], 'faults':[], 'station_id':'S', 'station_berths':{},
        'detector_config':asdict(Config(0, 0, 10, 5, 5, 200)), 'drones':[], 'orders':[], 'tasks':[], 'task_order':{}}
    for did, a, b in [('A',(-100,0),(100,0)), ('B',(0,-100),(0,100))]:
        home, drop = point(*a), point(*b)
        plan['station_berths'][did] = home
        plan['drones'].append({'id':did,'station_id':'S','speed_mps':10,'payload_kg':2,'battery_percent':50})
        plan['orders'].append({'id':'O'+did,'weight_kg':1,'release_at':0,'deadline_at':120})
        plan['tasks'].append({'id':'T'+did,'drone_id':did,'order_id':'O'+did,'attempt_id':'ATT'+did,
            'station_id':'S','successors':[], 'task_start':10,'home_position':home,'pickup_position':home,
            'dropoff_position':drop,'service_seconds':30,'takeoff_seconds':1,'landing_seconds':1,
            'turnaround_seconds':1,'charge':None,
            'motion_knots':[{'offset_seconds':at,'position':pos} for at,pos in [(0,home),(20,drop),(50,drop),(70,home)]]})
        plan['task_order'][did] = ['T'+did]
    resources = document('task27-'+name,[station(shared=True,waiting=2,charging=2)])
    # Baseline and candidate BOTH have legal simultaneous launch/landing capacity.
    resources['stations'][0]['pools'].update(T=2,L=2,PAD=2)
    resources['window'] = copy.deepcopy(plan['window'])
    candidate = {'format':'mozi-fixed-plan-candidate-p0-v1','execution_version':VERSION,
        'candidate_id':name, 'wait_anchor':'TASK_START_BEFORE_PICKUP_SERVICE',
        'wait_seconds_by_task':{'TA':2,'TB':0}}
    expected = {'status':'COMPLETE','baseline_resource_status':'PASS','candidate_resource_status':'PASS',
        'baseline_events':2,'candidate_events':0,'unknown_pair_seconds':0,
        'A_delivery':93,'B_delivery':91,'A_return':113,'A_landed':114,'A_ready':115,
        'distance_m_each':400,'drain_percentage_points_each':0.6,'return_battery_percent':49.4,
        'manual_basis':'Each 200m leg takes 20s at 10m/s; two 30s services; 1s takeoff, 1s landing, 1s turnaround. '
            'Baseline moves at 41, delivers91, arrives111, lands112, ready113. A delay2 shifts these by2. '
            'Crossing at t51/t101; delay2 yields closest horizontal separation approximately sqrt(2)*10m >10m.'}
    if name == 'baseline':
        candidate['wait_seconds_by_task']['TA'] = 0
        expected.update(candidate_events=2,A_delivery=91,A_return=111,A_landed=112,A_ready=113)
    elif name == 'late':
        plan['orders'][0]['deadline_at'] = 92
        expected.update(status='FAILED',reason='DEADLINE_MISSED')
    elif name in ('takeoff_capacity','charge_not_takeoff'):
        candidate['wait_seconds_by_task']['TA'] = 0
        resources['stations'][0]['pools']['T'] = 1
        if name == 'charge_not_takeoff':
            resources['stations'][0]['pools']['C'] = 4
            for d,t in zip(plan['drones'],plan['tasks']):
                d['battery_percent'] = 99.8
                t['charge'] = {'start':0,'seconds':1}
        expected.update(status='FAILED',reason='CAPACITY_OR_MUTEX',baseline_resource_status='FAIL',candidate_resource_status='FAIL')
    elif name == 'waiting_capacity':
        resources['stations'][0]['pools']['W'] = 1
        expected.update(status='FAILED',reason='CAPACITY_OR_MUTEX',baseline_resource_status='FAIL',candidate_resource_status='FAIL')
    elif name in ('pad_competition','independent_landing','half_open'):
        # A returns111 and occupies L[111,112); B takes off [111,112),
        # or exactly [112,113) in the half-open case. Long analysis window.
        plan['window']['end'] = resources['window']['end'] = 230
        plan['orders'][1]['deadline_at'] = 220
        plan['tasks'][1]['task_start'] = 82 if name == 'half_open' else 81
        candidate['wait_seconds_by_task']['TA'] = 0
        resources['stations'][0]['pools']['PAD'] = 1
        if name == 'independent_landing':
            resources['stations'] = [station(shared=False,waiting=2)]
        expected.update(status='FAILED' if name == 'pad_competition' else 'COMPLETE',
                        reason='CAPACITY_OR_MUTEX' if name == 'pad_competition' else None)
    elif name == 'low_battery':
        plan['drones'][0]['battery_percent'] = 25.5
        expected.update(status='FAILED',reason='ENERGY_RESERVE_BREACH')
    elif name == 'charging':
        for d,t in zip(plan['drones'],plan['tasks']):
            d['battery_percent'] = 99.8
            t['charge'] = {'start':0,'seconds':1}
        expected.update(return_battery_percent=99.4)
    elif name == 'missing_duration':
        plan['tasks'][0].pop('landing_seconds')
        expected.update(status='UNVERIFIED',reason='UNKNOWN_DURATION')
    elif name == 'successor':
        plan['tasks'][0]['successors'] = ['SECOND_TASK_NOT_EXECUTED']
        plan['task_order']['A'].append('SECOND_TASK_NOT_EXECUTED')
        expected.update(status='UNVERIFIED',reason='MODEL_UNSUPPORTED')
    elif name != 'delay_two':
        raise ValueError(name)
    return (*bind(plan,candidate,resources),expected)


NAMES = ('baseline','delay_two','late','takeoff_capacity','pad_competition','independent_landing',
         'waiting_capacity','half_open','charge_not_takeoff','low_battery','charging','missing_duration','successor')
