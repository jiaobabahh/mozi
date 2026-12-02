"""Hand-authored P2 geometry, timelines, capacity witnesses and arithmetic.

No executor/detector is called to generate expected answers.
"""
import copy

from algorithms.city_delivery import LocalFrame
from algorithms.trajectory_conflicts import digest
from backend.fixed_plan_replay_p2 import VERSION, FORMAT, CANDIDATE_FORMAT, canonical_inputs
from experiments.fixed_plan_p1_fixtures import fixture as p1_fixture
from experiments.resource_fixtures import station


def bind(plan,candidate,resources):
    plan['assignments']=sorted([{'task_id':t['id'],'drone_id':t['drone_id'],'order_id':t['order_id'],'attempt_id':t['attempt_id']}
        for t in plan['tasks']],key=lambda t:t['task_id'])
    plan['assignment_fingerprint']=digest(plan['assignments'])
    plan['trajectory_fingerprint']=digest({t['id']:t['motion_knots'] for t in sorted(plan['tasks'],key=lambda t:t['id'])})
    p,c,r=canonical_inputs(plan,candidate,resources)
    c.update(parent_plan_fingerprint=digest(p),assignment_fingerprint=p['assignment_fingerprint'],
        trajectory_fingerprint=p['trajectory_fingerprint'],resource_model_fingerprint=digest(r))
    return p,c,r


def fixture(name='three_single'):
    n=5 if name=='five_double' else 4 if name=='four_double' else 3
    doubles=set('ABCDE'[:n]) if name in ('five_double','four_double') else {'A'} if name in (
        'three_chain','charging','charge_contention','turnaround_handoff','too_early','explicit_fix','low_battery','deadline',
        'unreleased','missing_task','wrong_owner') else set()
    if name=='charge_contention':doubles.add('B')
    p,c,r,_=p1_fixture('chain')
    p.update(format=FORMAT,execution_version=VERSION,scenario_id='p2-'+name,scenario_version='synthetic-p2-v1',
        model_assumption_reference='task29-explicit-virtual-station-and-manual-truth')
    if name in ('too_early','explicit_fix'):p['scenario_id']='p2-boundary-same-frozen-input'
    c.update(format=CANDIDATE_FORMAT,execution_version=VERSION,candidate_id=name)
    p['window']['end']=r['window']['end']=280
    template=copy.deepcopy(p['tasks'][0]);p['drones']=[];p['orders']=[];p['tasks']=[];p['task_order']={};p['station_berths']={}
    r['source']['reference']='task29-declared-capacities-not-real-measurements'
    r['stations']=[station(shared=True,waiting=n,charging=n)];r['stations'][0]['pools'].update(T=n,L=n,PAD=n)
    frame=LocalFrame(0,0)
    def pos(x,y):
        g=frame.to_geo((x,y),100);return [g['lon'],g['lat'],g['alt']]
    def geometry(tid,a,b):
        t=next(t for t in p['tasks'] if t['id']==tid)
        home,drop=pos(*a),pos(*b);t.update(home_position=home,pickup_position=home,dropoff_position=drop,
            motion_knots=[{'offset_seconds':at,'position':point} for at,point in [(0,home),(20,drop),(50,drop),(70,home)]])
        p['station_berths'][t['drone_id']]=home
    for i,did in enumerate('ABCDE'[:n]):
        p['drones'].append({'id':did,'station_id':'S','speed_mps':10,'payload_kg':2,'battery_percent':50})
        chain=[f'T{did}{j}' for j in range(1,3 if did in doubles else 2)];p['task_order'][did]=chain
        for j,tid in enumerate(chain):
            t=copy.deepcopy(template);t.update(id=tid,drone_id=did,order_id=f'O{did}{j+1}',attempt_id=f'ATT{did}{j+1}',
                task_start=10 if j==0 else 130,charge=None,predecessor_id=chain[j-1] if j else None,successors=chain[j+1:j+2])
            p['tasks'].append(t);geometry(tid,(-100,i*1000),(100,i*1000))
            p['orders'].append({'id':t['order_id'],'weight_kg':1,'release_at':0,'deadline_at':270})
    c['wait_seconds_by_task']={t['id']:2 if t['id']=='TA1' else 0 for t in p['tasks']}
    truth={'status':'COMPLETE','baseline_conflicts':0,'candidate_conflicts':0,'new_conflicts':0,'unknown_pair_seconds':0,
        'fleet_size':n,'task_count':len(p['tasks']),'pair_count':n*(n-1)//2,
        'final_battery_percent':{d:48.8 if d in doubles else 49.4 for d in 'ABCDE'[:n]},
        'manual_basis':'Each 200m leg / 10m/s =20s; 30s pickup, 1s launch, 30s delivery, 1s landing, 1s turnaround. '
            'Delivery=start+81, return=start+101, landed=start+102, ready=start+103. Each roundtrip400m drains0.6pp. '
            'Parallel lanes separated1000m exceed horizontal threshold10m for every pair. Fixed A1 delay2; successors stay130 unless explicitly changed.'}
    tasks={t['id']:t for t in p['tasks']};orders={o['id']:o for o in p['orders']}
    pools=r['stations'][0]['pools']
    if name in ('crossing_clear','third_new_conflict'):
        geometry('TA1',(-100,0),(100,0));geometry('TB1',(0,-100),(0,100))
        if name=='third_new_conflict':geometry('TC1',(-120,-8),(80,-8))
        truth.update(baseline_conflicts=2,candidate_conflicts=1 if name=='third_new_conflict' else 0,
                     new_conflicts=1 if name=='third_new_conflict' else 0)
        truth['manual_basis']='A/B simultaneous crossing at51 and101; A delay2 separates A/B by~14.14m. C (when near) is20m behind A and8m offset: baseline~21.54m; delayed A/C align8m apart on outbound, creating one new event roughly[42.4,61.6]. B/C closest~19.8m.'
    elif name in ('takeoff_capacity','waiting_capacity','landing_pad','half_open'):
        c['wait_seconds_by_task']={k:0 for k in c['wait_seconds_by_task']}
        if name=='takeoff_capacity':
            pools['T']=1;truth.update(status='FAILED',reason='CAPACITY_OR_MUTEX',failure_time=40,
                witness={'pool_id':'T','start':40,'end':41,'occupied_units':3,'capacity_units':1})
        elif name=='waiting_capacity':
            pools['W']=2;truth.update(status='FAILED',reason='CAPACITY_OR_MUTEX',failure_time=0,
                witness={'pool_id':'W','start':0,'end':40,'occupied_units':3,'capacity_units':2})
        else:
            tasks['TB1']['task_start']=82 if name=='half_open' else 81;tasks['TC1']['task_start']=20;pools['PAD']=1
            if name=='landing_pad':truth.update(status='FAILED',reason='CAPACITY_OR_MUTEX',failure_time=111,
                witness={'pool_id':'PAD','start':111,'end':112,'occupied_units':2,'capacity_units':1})
    elif name=='shared_ground':
        p['drones'][0]['battery_percent']=99.8;tasks['TA1']['charge']={'start':0,'seconds':1}
        pools['GROUND']=1
        for action in ('waiting','charging'):r['stations'][0]['action_claims'][action].append({'pool_id':'GROUND','units':1})
        for rel in r['stations'][0]['action_relationships']:
            if {rel['a'],rel['b']}=={'waiting','charging'}:rel.update(mode='shared',shared_pool_ids=['GROUND'])
        truth.update(status='FAILED',reason='CAPACITY_OR_MUTEX',failure_time=0,
            witness={'pool_id':'GROUND','start':0,'end':1,'occupied_units':3,'capacity_units':1})
    elif name in ('charging','charge_contention','turnaround_handoff'):
        p['window']['end']=r['window']['end']=650;p['drones'][0]['battery_percent']=26.1
        tasks['TA2'].update(charge={'start':113,'seconds':372.5},task_start=485.5);orders['OA2']['deadline_at']=640
        c['wait_seconds_by_task']['TA2']=2
        truth['final_battery_percent']['A']=99.4
        if name=='charge_contention':
            pools['C']=1;p['drones'][1]['battery_percent']=26.1
            tasks['TB2'].update(charge={'start':113,'seconds':372.5},task_start=485.5);orders['OB2']['deadline_at']=640
            c['wait_seconds_by_task']={k:0 for k in c['wait_seconds_by_task']}
            truth.update(status='FAILED',reason='CAPACITY_OR_MUTEX',failure_time=113,
                witness={'pool_id':'C','start':113,'end':485.5,'occupied_units':2,'capacity_units':1})
        elif name=='turnaround_handoff':
            # B releases the sole charger at113; A finishes turnaround at113
            # and acquires it. W is handed from A to B at the same boundary.
            pools['C']=1;p['drones'][1]['battery_percent']=99.8
            tasks['TB1'].update(task_start=113,charge={'start':112,'seconds':1})
            c['wait_seconds_by_task']={k:0 for k in c['wait_seconds_by_task']}
            truth['final_battery_percent']['B']=99.4
    elif name in ('too_early','explicit_fix'):
        tasks['TA2']['task_start']=113
        if name=='explicit_fix':c['wait_seconds_by_task']['TA2']=2
        else:truth.update(status='FAILED',reason='DEPENDENCY_NOT_READY')
    elif name=='low_battery':
        p['drones'][0]['battery_percent']=26.1;truth.update(status='FAILED',reason='ENERGY_RESERVE_BREACH',failure_time=160)
    elif name=='deadline':
        orders['OA2']['deadline_at']=212;c['wait_seconds_by_task']['TA2']=2
        truth.update(status='FAILED',reason='DEADLINE_MISSED',on_time_before=4,on_time_after=3)
    elif name=='unreleased':
        orders['OA2']['release_at']=140;truth.update(status='FAILED',reason='ORDER_NOT_RELEASED',failure_time=130)
    elif name=='unknown':
        p['detector_config']['max_speed_mps']=10
        truth.update(status='UNVERIFIED',reason='TRAJECTORY_UNKNOWN',unknown_pair_seconds=None,
            manual_basis='At fixed height100m, ENU chord speed slightly exceeds local-planar10m/s. Tight unchanged guard must produce unknown, never safe.')
    elif name=='missing_task':
        p['tasks'].remove(tasks['TA2']);truth.update(status='UNVERIFIED',reason='INCOMPLETE_TASK_CHAIN')
    elif name=='wrong_owner':
        tasks['TA2']['drone_id']='B';truth.update(status='UNVERIFIED',reason='INVALID_TASK_DEPENDENCY')
    elif name not in ('three_single','three_chain','four_double','five_double'):raise ValueError(name)
    c['charge_windows_by_task']={t['id']:copy.deepcopy(t['charge']) for t in p['tasks']}
    if name=='charging':c['charge_windows_by_task']['TA2']['start']=115
    c['change_reasons_by_task']={t['id']:'EXPLICIT AUTHOR DELAY/CHARGE REVISION' if c['wait_seconds_by_task'].get(t['id']) else 'UNCHANGED' for t in p['tasks']}
    if name=='missing_task':c['wait_seconds_by_task'].pop('TA2')
    if truth['status']!='COMPLETE' and name not in ('deadline','unknown'):
        # A rejected or interrupted execution has no complete-flight observation.
        # Do not leave the nominal safe-lane defaults as fake zero-conflict truth.
        for key in ('baseline_conflicts','candidate_conflicts','new_conflicts','unknown_pair_seconds'):
            truth[key]=None
        truth.pop('final_battery_percent',None)
    return (*bind(p,c,r),truth)


NAMES=('three_single','three_chain','four_double','five_double','crossing_clear','takeoff_capacity','landing_pad',
       'waiting_capacity','shared_ground','half_open','charging','charge_contention','turnaround_handoff','too_early','explicit_fix',
       'low_battery','deadline','unreleased','third_new_conflict','unknown','missing_task','wrong_owner')
