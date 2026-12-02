"""Hand-authored P3 source plans and explicitly sealed new speed candidates."""
import copy
from algorithms.city_delivery import LocalFrame
from algorithms.trajectory_conflicts import digest
from backend.speed_fixed_plan import VERSION, FORMAT, POLICY, canonical, candidate_fingerprint
from experiments.fixed_plan_p3_fixtures import fixture as p3_fixture
from experiments.fixed_plan_p2_fixtures import bind


def seal(candidate):
    candidate['payload_fingerprint']=candidate_fingerprint(candidate)
    return candidate


def fixture(name='two_clear'):
    n=20 if name=='twenty' else 3 if name=='third_new' else 2
    single=name not in ('chain','chain_early','chain_explicit','charge_locked','charge_explicit','charge_capacity','low_energy','twenty')
    p,old,r,limits,_=p3_fixture('single20' if single else 'scale20',fleet_size=n)
    p['scenario_id']='speed-execution-'+('chain-boundary' if name in ('chain_early','chain_explicit') else name)
    p['scenario_version']='task33-hand-fixed-source-v1'
    p['model_assumption_reference']='Task33 synthetic task/resource clocks; not real history'
    r['source']['reference']='Task33 explicit finite shared-resource assumptions'
    tasks={t['id']:t for t in p['tasks']};orders={o['id']:o for o in p['orders']}
    cross=name in ('two_clear','identity','deadline','third_new','twenty')
    frame=LocalFrame(0,0)
    def geo(x,y):
        v=frame.to_geo((x,y),100);return [v['lon'],v['lat'],v['alt']]
    def route(did,a,b):
        home,drop=geo(*a),geo(*b);p['station_berths'][did]=home
        for task in p['tasks']:
            if task['drone_id']==did:
                task.update(home_position=copy.deepcopy(home),pickup_position=copy.deepcopy(home),dropoff_position=copy.deepcopy(drop),
                    motion_knots=[{'offset_seconds':at,'position':copy.deepcopy(pos)} for at,pos in ((0,home),(20,drop),(50,drop),(70,home))])
    if cross:
        route('A',(-100,0),(100,0));route('B',(0,-100),(0,100))
    if name=='third_new':route('C',(-125,8),(75,8))
    if name=='deadline':orders['OA1']['deadline_at']=94
    if name in ('chain_early','chain_explicit'):tasks['TA2']['task_start']=120
    if name in ('landing_capacity','pad_capacity','pad_boundary'):
        tasks['TB1']['task_start']=20 if name=='landing_capacity' else 92 if name=='pad_boundary' else 91
        r['stations'][0]['pools']['L' if name=='landing_capacity' else 'PAD']=1
    if name in ('takeoff_capacity','waiting_capacity'):
        r['stations'][0]['pools']['T' if name=='takeoff_capacity' else 'W']=1
    if name in ('charge_locked','charge_explicit','charge_capacity','low_energy'):
        p['drones'][0]['battery_percent']=26.1
        if name!='low_energy':
            p['window']['end']=r['window']['end']=650
            tasks['TA2'].update(task_start=485.5,charge={'start':113,'seconds':372.5});orders['OA2']['deadline_at']=640
        if name=='charge_capacity':
            p['drones'][1]['battery_percent']=26.1
            tasks['TB2'].update(task_start=485.5,charge={'start':113,'seconds':372.5});orders['OB2']['deadline_at']=640
            r['stations'][0]['pools']['C']=1
    if name=='unknown':p['detector_config']['max_speed_mps']=10
    if name=='missing_energy':del p['drones'][0]['battery_percent']
    if name=='missing_chain':p['task_order']['A']=[]
    if name=='gap':tasks['TA1']['motion_knots'].pop(1)
    if name=='unsupported':p['source_kind']='REAL_HISTORY'
    p,_,r=bind(p,old,r)
    c={'format':FORMAT,'execution_version':VERSION,'candidate_id':name,'timing_policy':POLICY,
       'parent_plan_fingerprint':digest(p),'assignment_fingerprint':p['assignment_fingerprint'],
       'trajectory_fingerprint':p['trajectory_fingerprint'],'resource_model_fingerprint':digest(r),
       'speed_by_task':{t['id']:{'drone_id':t['drone_id'],'scale':.8 if t['drone_id']=='A' else 1} for t in p['tasks']},
       'start_offsets_by_task':{t['id']:0 for t in p['tasks']},
       'charge_windows_by_task':{t['id']:copy.deepcopy(t['charge']) for t in p['tasks']},
       'change_reasons_by_task':{t['id']:'EXPLICIT PREFLIGHT SPEED; FIXED START AND CHARGE UNCHANGED' for t in p['tasks']},
       'source_trajectory_study':'Task32 crossing/linear-time synthetic truth; P3 LocalFrame coordinate realization, not byte-identical raw study tracks'}
    if name=='identity':
        for v in c['speed_by_task'].values():v['scale']=1
    if name=='chain_explicit':
        c['start_offsets_by_task']['TA2']=3;c['change_reasons_by_task']['TA2']='AUTHOR explicit successor120->123 after slowed predecessor'
    if name in ('charge_explicit','charge_capacity'):
        c['charge_windows_by_task']['TA2']['start']=123;c['start_offsets_by_task']['TA2']=10
        c['speed_by_task']['TA2']['scale']=1
        c['change_reasons_by_task']['TA2']='AUTHOR explicit charge123..495.5 and start495.5; no auto propagation'
    if name=='event_budget':limits['max_events']=5
    if name=='point_budget':limits['max_output_points']=100
    seal(c)
    if name=='bad_fingerprint':c['payload_fingerprint']='bad'
    return p,c,r,limits


NAMES=('two_clear','identity','deadline','third_new','chain','chain_early','chain_explicit','charge_locked','charge_explicit',
       'charge_capacity','low_energy','takeoff_capacity','landing_capacity','pad_capacity','pad_boundary','waiting_capacity',
       'unknown','missing_energy','missing_chain','gap','unsupported','bad_fingerprint','event_budget','point_budget','twenty')

TRUTH={'provenance':'Hand arithmetic and Task26/P3 resource assumptions; never executor-generated',
       'speed08':{'task_start':10,'takeoff_start':40,'first_airborne_motion':41,'dropoff_arrival':66,'delivered_at':96,
                  'station_arrival':121,'landing_complete':122,'turnaround_complete':123},
       'distance_per_task_m':400,'drain_per_task_percentage_points':.6,'pickup_delivery_seconds':30,
       'chain':{'second_start':130,'second_delivered':216,'second_return':241,'second_ready':243,'final_battery_percent':48.8},
       'charge_explicit':{'predecessor_turnaround':123,'charge_start':123,'charge_end':495.5,'charge_seconds':372.5,
                          'second_start':495.5,'second_delivered':576.5,'second_ready':598.5,'final_battery_percent':99.4},
       'resource_failures':{'takeoff_capacity':40,'waiting_capacity':0,'landing_capacity':121,'pad_capacity':121,'charge_capacity':123},
       'third_geometry':'C starts25m behind A at y8. Slowed A/C proximity includes53.5 and62.875; original A/B proximity removed.',
       'twenty':{'orders':40,'pairs':190,'reservations':140,'baseline_events':4,'candidate_events':0,'final_battery_percent':48.8}}
