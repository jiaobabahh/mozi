"""New frozen synthetic experiments; controls read from pinned OLD artefacts.

Only fixture construction seals a NEW target plan/request. Runtime adapters
never repair a supplied binding or infer new authorized control parameters.
"""
import copy
import hashlib
import json
import math
from pathlib import Path
from algorithms.city_delivery import LocalFrame
from algorithms.trajectory_conflicts import digest
from backend.combined_deconfliction import CATALOG,FORMAT,VERSION,TRANSFER,request_fingerprint
from backend.speed_fixed_plan import validation_witness,canonical
from experiments.fixed_plan_p2_fixtures import bind
from experiments.fixed_plan_p3_fixtures import fixture as p3_fixture

ROOT=Path(__file__).resolve().parents[1]


def load_sources():
    result={}
    for identity,entry in CATALOG.items():
        data=(ROOT/entry['path']).read_bytes()
        assert hashlib.sha256(data).hexdigest()==entry['sha256'],'Existing source file changed: '+identity
        content=json.loads(data);assert digest(content)==entry['content']
        result[identity]={'file_sha256':entry['sha256'],'artifact':content}
    return result


def seal(request):
    request['request_fingerprint']=request_fingerprint(request)
    return request


def fixture(name='both_effective'):
    sources=load_sources()
    if name=='twenty':
        original=sources['speed']['artifact'];p,r,l=copy.deepcopy((original['plan'],original['resource_model'],original['limits']))
    elif name=='five':
        p,_,r,l,_=p3_fixture('single20',fleet_size=5)
    else:
        filename='third_new' if name=='third_party' else 'charge_locked' if name=='charge_locked' else 'chain' if name in ('chain_ok','chain_combo_fail') else 'two_clear'
        original=json.loads((ROOT/f'logs/task33-speed-fixed-plan-20261029-01/study/{filename}-input.json').read_bytes())
        p,r,l=copy.deepcopy((original['plan'],original['resource_model'],original['limits']))
    if name!='twenty':
        p['scenario_id']='combined-'+name;p['scenario_version']='task34-synthetic-frozen-v1'
        p['model_assumption_reference']='Task34 hand-defined geometry and fixed resource/time witnesses'
        r['source']['reference']='Task34 explicit synthetic finite resources, not real station evidence'
    tasks={t['id']:t for t in p['tasks']};orders={o['id']:o for o in p['orders']};drones={d['id']:d for d in p['drones']}
    frame=LocalFrame(0,0)
    def geo(x,y):
        v=frame.to_geo((x,y),100);return [v['lon'],v['lat'],v['alt']]
    def route(did,a,b,speed_value=10):
        home,drop=geo(*a),geo(*b);drones[did]['speed_mps']=speed_value
        travel=math.dist(a,b)/speed_value;p['station_berths'][did]=home
        for t in p['tasks']:
            if t['drone_id']==did:
                t.update(home_position=copy.deepcopy(home),pickup_position=copy.deepcopy(home),dropoff_position=copy.deepcopy(drop),
                    motion_knots=[{'offset_seconds':at,'position':copy.deepcopy(pos)} for at,pos in ((0,home),(travel,drop),(travel+30,drop),(2*travel+30,home))])
    geometry={'stagger_wins':(20,10),'speed_wins':(100,5),'combo_only':(40,5),'still_conflict':(20,5)}
    if name in geometry:
        half,v=geometry[name];route('A',(-half,0),(half,0),v);route('B',(0,-half),(0,half),v)
    if name=='five':route('B',(0,-100),(0,100))
    if name in ('landing_conflict','pad_conflict','wait_capacity'):
        route('B',(-100,500),(100,500))
        if name=='landing_conflict':tasks['TB1']['task_start']=22;r['stations'][0]['pools']['L']=1
        if name=='pad_conflict':tasks['TB1']['task_start']=93;r['stations'][0]['pools']['PAD']=1
        if name=='wait_capacity':r['stations'][0]['pools']['W']=1
    if name=='deadline':orders['OA1']['deadline_at']=97
    if name=='already_safe':tasks['TB1']['task_start']=15
    if name=='chain_combo_fail':tasks['TA2']['task_start']=124
    if name=='gap':tasks['TA1']['motion_knots'].pop(1)
    if name=='speed_evidence':del drones['A']['speed_mps']
    if name=='unknown_growth':
        tasks['TB1']['task_start']=17+5e-10;tasks['TB1']['turnaround_seconds']=.3
    if name=='event_budget':l['max_events']=5
    # Seal a newly authored experiment, not a modified old archived input.
    p,_,r=bind(p,validation_witness(p,r),r)
    request={'format':FORMAT,'version':VERSION,'experiment_id':'task34-'+name,
        'parent_plan_fingerprint':digest(p),'resource_fingerprint':digest(r),
        'assignment_fingerprint':p['assignment_fingerprint'],'trajectory_fingerprint':p['trajectory_fingerprint'],
        'source_ids':{'STAGGER':'wait_first' if name in ('chain_ok','chain_combo_fail','charge_locked') else 'wait_both','SPEED':'speed'},
        'task_map':{t['id']:t['id'] for t in p['tasks']},'transfer_scope':TRANSFER,
        'authorization_reference':'Task34 NEW synthetic experiment; reuse only exact archived 2s/0.8 control parameters; revalidate all target constraints',
        'composition_order':['STAGGER','SPEED'],'already_applied_components':[]}
    if name=='duplicate':request['composition_order']=['STAGGER','STAGGER','SPEED']
    if name=='wrong_order':request['composition_order']=['SPEED','STAGGER']
    if name=='bad_fingerprint':request['parent_plan_fingerprint']='wrong'
    seal(request)
    return p,r,request,sources,l


NAMES=('stagger_wins','speed_wins','both_effective','combo_only','still_conflict','third_party','deadline',
       'landing_conflict','pad_conflict','wait_capacity','chain_ok','chain_combo_fail','charge_locked','gap',
       'speed_evidence','bad_fingerprint','duplicate','wrong_order','unknown_growth','already_safe','five','twenty','event_budget')

TRUTH={'source':'HAND_ANALYTIC_GEOMETRY_AND_RESOURCE_CLOCKS_NOT_TESTED_ALGORITHM_OUTPUT',
 'geometry':'For crossing half-distance L, speed v, A delay w and scale f: outbound min separation=abs(L*(1-f)+v*f*w)/sqrt(1+f*f). Check full return separately.',
 'expected_trajectory_clearance':{'stagger_wins':{'L':20,'v':10,'stagger_min':20/math.sqrt(2),'speed_min':4/math.sqrt(1.64)},
   'speed_wins':{'L':100,'v':5,'stagger_min':10/math.sqrt(2),'speed_min':20/math.sqrt(1.64)},
   'combo_only':{'L':40,'v':5,'stagger_min':10/math.sqrt(2),'speed_min':8/math.sqrt(1.64),'combined_min':16/math.sqrt(1.64)},
   'still_conflict':{'L':20,'v':5,'combined_min':12/math.sqrt(1.64)}},
 'milestones_100m10mps':{'baseline_delivery':91,'stagger_delivery':93,'speed_delivery':96,'combined_delivery':98,
   'baseline_return':111,'stagger_return':113,'speed_return':121,'combined_return':123,'combined_ready':125},
 'resource_witness':{'landing_conflict':{'at':123,'pool':'L','capacity':1},'pad_conflict':{'at':123,'pool':'PAD','capacity':1},
   'wait_capacity':{'at':0,'pool':'W','capacity':1}},
 'chain_combo_fail':'A2 fixed124: baseline READY113, stagger115, speed123 fit; combo125 does not. Source wait_first authorizes onlyA1+2.',
 'unknown_growth':'B start17+5e-10, turnaround0.3. Combo A arrival68 and B arrival68+5e-10 form sub-tolerance cells. Do not round/ignore them.',
 'already_safe':'B starts15: baseline A/B passes differ5s; stagger differs3s, speed2.5s; combo0.5s and min about3.1235m, a new event.',
 'valid_order':'Local relative flight retiming and task-start translation commute:41+2+20/0.8=68. Absolute scaling or scaling wait gives a different, invalid model.'}
