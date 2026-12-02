"""P3 synthetic truth: fixed hand timelines, lanes and explicit finite capacities."""
import copy
from algorithms.city_delivery import LocalFrame
from backend.fixed_plan_replay_p3 import VERSION, FORMAT, CANDIDATE_FORMAT
from experiments.fixed_plan_p2_fixtures import fixture as p2_fixture, bind
from backend.fixed_plan_replay import LIMITS


def fixture(name='scale20',*,fleet_size=None):
    n=fleet_size if fleet_size is not None else {'scale5':5,'scale10':10,'scale16':16}.get(name,20)
    single=name=='single20';p,c,r,_=p2_fixture('three_chain')
    template=copy.deepcopy(p['tasks'][0]);p.update(format=FORMAT,execution_version=VERSION,scenario_id='p3-'+name,
        scenario_version='synthetic-p3-v1',model_assumption_reference='task30-hand-authored-fixed-time-finite-resource-model')
    if name in ('too_early','explicit_fix'):p['scenario_id']='p3-boundary-frozen'
    c.update(format=CANDIDATE_FORMAT,execution_version=VERSION,candidate_id=name)
    p['drones']=[];p['orders']=[];p['tasks']=[];p['task_order']={};p['station_berths']={}
    p['window']['end']=r['window']['end']=280
    r['source']['reference']='task30-synthetic-capacities-not-production-charging-slots'
    for key in r['stations'][0]['pools']:r['stations'][0]['pools'][key]=n
    frame=LocalFrame(0,0)
    def pos(x,y):
        g=frame.to_geo((x,y),100);return [g['lon'],g['lat'],g['alt']]
    def geometry(task,a,b):
        home,drop=pos(*a),pos(*b);task.update(home_position=home,pickup_position=home,dropoff_position=drop,
            motion_knots=[{'offset_seconds':t,'position':v} for t,v in [(0,home),(20,drop),(50,drop),(70,home)]])
        p['station_berths'][task['drone_id']]=home
    for i in range(n):
        did=chr(65+i);p['drones'].append({'id':did,'station_id':'S','speed_mps':10,'payload_kg':2,'battery_percent':50})
        chain=[f'T{did}{j}' for j in range(1,2 if single else 3)];p['task_order'][did]=chain
        for j,tid in enumerate(chain):
            task=copy.deepcopy(template);task.update(id=tid,drone_id=did,order_id=f'O{did}{j+1}',attempt_id=f'ATT{did}{j+1}',
                task_start=10 if j==0 else 130,charge=None,predecessor_id=chain[j-1] if j else None,successors=chain[j+1:j+2])
            geometry(task,(-100,i*500),(100,i*500));p['tasks'].append(task)
            p['orders'].append({'id':task['order_id'],'weight_kg':1,'release_at':0,'deadline_at':270})
    tasks={t['id']:t for t in p['tasks']};orders={o['id']:o for o in p['orders']}
    c['wait_seconds_by_task']={t['id']:2 if t['id']=='TA1' else 0 for t in p['tasks']}
    truth={'status':'COMPLETE','fleet_size':n,'task_count':len(tasks),'pair_count':n*(n-1)//2,
        'baseline_conflicts':0,'candidate_conflicts':0,'new_conflicts':0,'unknown_pair_seconds':0,
        'expected_final_percent':{d['id']:49.4 if single else 48.8 for d in p['drones']},
        'manual_basis':'Parallel 500m-spaced lanes, H=10m/V=5m. Per mission: 400m, drain0.6pp, delivery=start+81, return=start+101, landing=start+102, ready=start+103. '
            'First start10; second130. A1 delay2; successors fixed. One initialization50%, then49.4%, then48.8%. Finite T/L/W/C/PAD capacities explicitly equal fleet size.'}
    limits=copy.deepcopy(LIMITS)
    if name in ('crossing_baseline','crossing_clear','third_new_conflict'):
        for j in (1,2):
            geometry(tasks[f'TA{j}'],(-100,0),(100,0));geometry(tasks[f'TB{j}'],(0,-100),(0,100))
            if name=='third_new_conflict':geometry(tasks[f'TC{j}'],(-120,-8),(80,-8))
            c['wait_seconds_by_task'][f'TA{j}']=0 if name=='crossing_baseline' else 2
        truth.update(baseline_conflicts=4,candidate_conflicts=4 if name=='crossing_baseline' else 2 if name=='third_new_conflict' else 0,
            new_conflicts=2 if name=='third_new_conflict' else 0,
            manual_basis='Two identical geometric cycles separated120s. A/B cross near51,101,171,221 in baseline. 2s A delays separate by~14.14m. '
                'C when present is20m behind A with8m y offset; baseline A/C~21.54m, delayed A/C8m on outbound: new windows~[42.4,61.6] and[162.4,181.6]. Other lanes >=1500m north.')
    elif name in ('takeoff_capacity','waiting_capacity'):
        c['wait_seconds_by_task']={tid:0 for tid in tasks}
        pool='T' if name=='takeoff_capacity' else 'W';r['stations'][0]['pools'][pool]=n-1
        truth.update(status='FAILED',reason='CAPACITY_OR_MUTEX',failure_time=40 if pool=='T' else 0,
            witness={'pool_id':pool,'start':40 if pool=='T' else 0,'end':41 if pool=='T' else 40,'occupied_units':n,'capacity_units':n-1})
    elif name=='shared_ground':
        p['drones'][0]['battery_percent']=99.8;tasks['TA1']['charge']={'start':0,'seconds':1}
        r['stations'][0]['pools']['GROUND']=n-1
        for action in ('waiting','charging'):r['stations'][0]['action_claims'][action].append({'pool_id':'GROUND','units':1})
        for relation in r['stations'][0]['action_relationships']:
            if {relation['a'],relation['b']}=={'waiting','charging'}:relation.update(mode='shared',shared_pool_ids=['GROUND'])
        truth.update(status='FAILED',reason='CAPACITY_OR_MUTEX',failure_time=0,
            witness={'pool_id':'GROUND','start':0,'end':1,'occupied_units':n,'capacity_units':n-1})
    elif name in ('charging','charge_contention'):
        p['window']['end']=r['window']['end']=650
        charge_ids=('A','B') if name=='charge_contention' else ('A',)
        for did in charge_ids:
            next(d for d in p['drones'] if d['id']==did)['battery_percent']=26.1
            tasks[f'T{did}2'].update(task_start=485.5,charge={'start':113,'seconds':372.5})
            orders[f'O{did}2']['deadline_at']=640;truth['expected_final_percent'][did]=99.4
        if name=='charging':c['wait_seconds_by_task']['TA2']=2
        else:
            c['wait_seconds_by_task']={tid:0 for tid in tasks};r['stations'][0]['pools']['C']=1
            truth.update(status='FAILED',reason='CAPACITY_OR_MUTEX',failure_time=113,
                witness={'pool_id':'C','start':113,'end':160,'occupied_units':2,'capacity_units':1})
    elif name in ('landing_pad','half_open'):
        # Serial PAD windows for the other18 drones avoid an earlier accidental
        # overload. Only the deliberate A-landing/B-launch boundary competes.
        p['window']['end']=r['window']['end']=700;r['stations'][0]['pools']['PAD']=1
        c['wait_seconds_by_task']={tid:0 for tid in tasks}
        for t in p['tasks']:
            did=t['drone_id'];index=ord(did)-67
            if did=='A':t['task_start']=10 if t['id'].endswith('1') else 400
            elif did=='B':t['task_start']=(82 if name=='half_open' else 81) if t['id'].endswith('1') else 403
            else:t['task_start']=(200 if t['id'].endswith('1') else 500)+3*index
            orders[t['order_id']]['deadline_at']=690
        if name=='landing_pad':truth.update(status='FAILED',reason='CAPACITY_OR_MUTEX',failure_time=111,
            witness={'pool_id':'PAD','start':111,'end':112,'occupied_units':2,'capacity_units':1})
    elif name in ('too_early','explicit_fix'):
        tasks['TA2']['task_start']=113
        if name=='explicit_fix':c['wait_seconds_by_task']['TA2']=2
        else:truth.update(status='FAILED',reason='DEPENDENCY_NOT_READY')
    elif name=='low_battery':
        p['drones'][0]['battery_percent']=26.1;truth.update(status='FAILED',reason='ENERGY_RESERVE_BREACH',failure_time=160)
    elif name=='deadline':
        orders['OA2']['deadline_at']=212;c['wait_seconds_by_task']['TA2']=2
        truth.update(status='FAILED',reason='DEADLINE_MISSED',on_time_before=len(tasks),on_time_after=len(tasks)-1)
    elif name=='missing_evidence':
        r['stations'][0]['pools']['W']=None;truth.update(status='UNVERIFIED',reason='MISSING_RESOURCE_EVIDENCE')
    elif name=='unknown':
        p['detector_config']['max_speed_mps']=10
        truth.update(status='UNVERIFIED',reason='TRAJECTORY_UNKNOWN',unknown_pair_seconds=None)
    elif name=='aborted':
        limits['max_output_points']=100;truth.update(status='ABORTED',reason='POINT_LIMIT')
    elif name not in ('scale5','scale10','scale16','scale20','single20'):raise ValueError(name)
    c['charge_windows_by_task']={tid:copy.deepcopy(t['charge']) for tid,t in tasks.items()}
    if name=='charging':c['charge_windows_by_task']['TA2']['start']=115
    c['change_reasons_by_task']={tid:'AUTHOR DECLARED DELAY/CHARGE CHANGE' if c['wait_seconds_by_task'][tid] else 'UNCHANGED' for tid in tasks}
    if truth['status']!='COMPLETE' and name not in ('deadline','unknown'):
        for key in ('baseline_conflicts','candidate_conflicts','new_conflicts','unknown_pair_seconds'):truth[key]=None
        truth.pop('expected_final_percent',None)
    return (*bind(p,c,r),limits,truth)


NAMES=('scale5','scale10','scale16','scale20','single20','crossing_baseline','crossing_clear','third_new_conflict',
       'takeoff_capacity','waiting_capacity','shared_ground','charge_contention','charging','landing_pad','half_open','too_early',
       'explicit_fix','low_battery','deadline','missing_evidence','unknown','aborted')
