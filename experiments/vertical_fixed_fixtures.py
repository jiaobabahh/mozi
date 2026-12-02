"""Explicit new synthetic fixed plans, bound to immutable Task35 evidence."""
import copy
from dataclasses import asdict
from fractions import Fraction
import json
import math
from pathlib import Path

from algorithms.city_delivery import LocalFrame
from algorithms import vertical_separation as vertical
from algorithms.preflight_speed import canonical
from algorithms.trajectory_conflicts import digest,Config
from backend.vertical_fixed_plan import VERSION,FORMAT,CANDIDATE_FORMAT,SEMANTICS,RESOURCE_RULES,candidate_fingerprint
from experiments.fixed_plan_p3_fixtures import fixture as p3_fixture
from experiments.fixed_plan_p2_fixtures import bind
from experiments.vertical_fixtures import seal_source,seal,TRUTH as VTRUTH

SOURCE=Path('logs/task35-vertical-study-20261029-01/study')
F=lambda x:Fraction(str(x))


def load(path):return json.loads(path.read_text(encoding='utf8'))


def _source(name):
    case={'clear':'clear','deadline':'deadline','third_new':'third_party','climb_contact':'climb_intercept',
        'height_bounds':'out_of_bounds','height_certificate':'uncertified_bounds','missing_speed':'missing_vertical_speed',
        'gap':'gap','height_jump':'height_jump','already_safe':'already_safe','five':'five',
        'twenty':'twenty','twenty_forty':'twenty'}.get(name,'clear')
    inp=load(SOURCE/(case+'-input.json'));result=load(SOURCE/(case+'-result.json'))
    changed=False
    if name in ('landing_capacity','pad_capacity','pad_boundary'):
        wait=14 if name=='landing_capacity' else 85 if name=='pad_capacity' else float(F(VTRUTH['clear']['return_at'])+1-30)
        mission=inp['plan']['missions'][1];delta=F(wait)-10
        for n in mission['nodes']:
            if n['time']>=10:n['time']=float(F(n['time'])+delta)
        for t in range(10,math.ceil(wait),2):
            if t>=wait:continue
            mission['nodes'].append({'id':f'B-Task36-WAIT-{t}','time':t,'position':copy.deepcopy(mission['nodes'][0]['position']),
                'continuity_known':True,'incoming_break':False,'faulted':False})
        mission['nodes'].sort(key=lambda n:n['time']);changed=True
    if name=='unknown_motion':
        inp['detector_config']['max_speed_mps']=10
        inp['candidate']['vertical_model']['max_vertical_mps']=10;changed=True
    if changed:
        inp['plan']['scenario_id']='task36-new-synthetic-'+name
        seal_source(inp['plan']);inp['candidate']['parent_plan_fingerprint']=digest(canonical(inp['plan']))
        inp['candidate']['assignment_fingerprint']=inp['plan']['assignment_fingerprint'];inp['candidate']['trajectory_fingerprint']=inp['plan']['trajectory_fingerprint']
        seal(inp['candidate']);result=vertical.study(inp['plan'],Config(**inp['detector_config']),inp['candidate'])
    return {'input':inp,'result':result,'provenance':{'kind':'TASK36_NEW_SYNTHETIC' if changed else 'TASK35_ARCHIVED',
        'base_input_path':str(SOURCE/(case+'-input.json')),'base_input_fingerprint':digest(load(SOURCE/(case+'-input.json'))),
        'note':'New synthetic wait/model variant' if changed else 'Exact original Task35 JSON content, not modified'}}


def seal_execution(c):c['payload_fingerprint']=candidate_fingerprint(c);return c


def fixture(name='clear'):
    bundle=_source(name);inp=bundle['input'];sp=inp['plan'];n=len(sp['missions'])
    chain=name in ('chain','chain_early','charge_locked','charge_execute','charge_capacity','twenty_forty','missing_chain')
    p,_,r,limits,_=p3_fixture('single20',fleet_size=n);template=copy.deepcopy(p['tasks'][0]);frame=LocalFrame(0,0)
    p.update(format=FORMAT,execution_version=VERSION,scenario_id='vertical-execution-'+name,
        scenario_version='task36-synthetic-source-clock-v1',seed=sp['seed'],execution_semantics=copy.deepcopy(SEMANTICS),
        model_assumption_reference='Task36 exact primary source nodes + explicit new finite resource/unchanged successor assumptions',
        detector_config=copy.deepcopy(inp['detector_config']))
    p['window']['end']=r['window']['end']=700 if name in ('charge_execute','charge_capacity') else 280 if chain else 200
    p['drones']=[];p['orders']=[];p['tasks']=[];p['task_order']={};p['station_berths']={}
    r['source']['reference']='Task36 explicit synthetic ground pools; not charging_slots or real station measurements'
    for m in sp['missions']:
        did,tid=m['drone_id'],m['task_id'];nodes={v['id']:v for v in m['nodes']}
        marks={key:nodes[value]['time'] for key,value in m['milestones'].items()}
        home=copy.deepcopy(nodes[m['milestones']['start']]['position']);drop=copy.deepcopy(nodes[m['milestones']['dropoff_arrival']]['position'])
        east,north=frame.scales();travel=marks['dropoff_arrival']-marks['airborne']
        nominal=math.hypot((drop[0]-home[0])*east,(drop[1]-home[1])*north)/travel
        p['drones'].append({'id':did,'station_id':'S','speed_mps':nominal,'payload_kg':2,'battery_percent':50})
        p['station_berths'][did]=home;p['task_order'][did]=[tid]
        task=copy.deepcopy(template);task.update(id=tid,drone_id=did,order_id=m['order_id'],attempt_id=m['attempt_id'],
            predecessor_id=None,successors=[],task_start=marks['pickup_start'],home_position=home,pickup_position=copy.deepcopy(home),
            dropoff_position=drop,takeoff_seconds=marks['airborne']-marks['pickup_complete'],landing_seconds=marks['landing_complete']-marks['station_arrival'],
            turnaround_seconds=marks['ready_at']-marks['landing_complete'],charge=None,
            motion_knots=[{'offset_seconds':t,'position':copy.deepcopy(v)} for t,v in ((0,home),(travel,drop),(travel+30,drop),(2*travel+30,home))])
        p['tasks'].append(task);p['orders'].append({'id':m['order_id'],'weight_kg':1,'release_at':m['release_at'],'deadline_at':m['deadline_at']})
        if chain and (did=='A' or name=='twenty_forty'):
            second=copy.deepcopy(task);second.update(id=tid+'2',order_id=m['order_id']+'2',attempt_id=m['attempt_id']+'2',
                predecessor_id=tid,successors=[],task_start=116 if name=='chain_early' else 500 if name in ('charge_execute','charge_capacity') else 130)
            task['successors']=[second['id']];p['tasks'].append(second);p['task_order'][did].append(second['id'])
            p['orders'].append({'id':second['order_id'],'weight_kg':1,'release_at':0,'deadline_at':690 if name in ('charge_execute','charge_capacity') else 270})
            if name in ('charge_locked','charge_execute','charge_capacity'):
                p['drones'][-1]['battery_percent']=26.1
                seconds=(100-26.1+2*travel*nominal/1000*1.5)/.2
                second['charge']={'start':113 if name=='charge_locked' else 120,'seconds':seconds}
                if name=='charge_locked':
                    second['task_start']=600;p['window']['end']=r['window']['end']=750;p['orders'][-1]['deadline_at']=740
    if name=='low_energy':p['drones'][0]['battery_percent']=25.3
    pool={'takeoff_capacity':'T','landing_capacity':'L','waiting_capacity':'W','charge_capacity':'C','pad_capacity':'PAD','pad_boundary':'PAD'}.get(name)
    if pool:r['stations'][0]['pools'][pool]=0 if name=='charge_capacity' else 1
    if name=='missing_resources':r['stations'][0]['pools']['L']=None
    if name=='missing_energy':del p['drones'][0]['battery_percent']
    if name=='missing_chain':p['task_order']['A']=[p['task_order']['A'][0]]
    p,_,r=bind(p,{},r)
    c={'format':CANDIDATE_FORMAT,'execution_version':VERSION,'candidate_id':name,
        'parent_plan_fingerprint':digest(p),'assignment_fingerprint':p['assignment_fingerprint'],
        'trajectory_fingerprint':p['trajectory_fingerprint'],'resource_model_fingerprint':digest(r),
        'source_input_fingerprint':digest(bundle['input']),'source_result_fingerprint':digest(bundle['result']),
        'task_sources':{t['id']:{'kind':'TASK35_PRIMARY' if t['predecessor_id'] is None else 'UNCHANGED_FIXED_SUCCESSOR','drone_id':t['drone_id']} for t in p['tasks']},
        'resource_semantics':{'source_kind':'SYNTHETIC_MODEL_ASSUMPTION','reference':'Task36 explicit airborne volume/ground occupation boundary, no real-site evidence','rules':copy.deepcopy(RESOURCE_RULES)}}
    if name=='missing_policy':c['resource_semantics']=None
    if name=='event_budget':limits['max_events']=5
    if name=='point_budget':limits['max_output_points']=50
    seal_execution(c)
    if name=='bad_fingerprint':c['payload_fingerprint']='bad'
    return p,c,r,bundle,limits


NAMES=('clear','climb_contact','deadline','third_new','height_bounds','height_certificate','missing_speed','gap','height_jump',
    'already_safe','chain','chain_early','charge_locked','charge_execute','charge_capacity','low_energy','takeoff_capacity',
    'landing_capacity','waiting_capacity','pad_capacity','pad_boundary','missing_resources','missing_policy','missing_energy',
    'missing_chain','unknown_motion','bad_fingerprint','event_budget','point_budget','five','twenty','twenty_forty')

TRUTH={'origin':'Independent Task35 equatorial arithmetic and manually scheduled resource intervals; not executor-generated expected answers',
    'clear':copy.deepcopy(VTRUTH['clear']),
    'deadline':'A delivered approximately92.999843 > deadline92, remains DELIVERED and returns; execution clock complete, constraint FAIL.',
    'chain_early':'A1 baseline READY113 fits fixedA2 start116, candidate READY116.999686 does not. No task-start modification.',
    'chain':'A2 fixed130, takeoff160, airborne161, delivery211, return231, landing232, READY233; distance-component energy inherited, vertical additional null.',
    'landing_capacity':{'A_candidate_interval':[VTRUTH['clear']['return_at'],VTRUTH['clear']['return_at']+1],'B_interval':[115,116],'capacity':1,'failure_time':115},
    'pad_capacity':{'A_candidate_landing':[VTRUTH['clear']['return_at'],VTRUTH['clear']['return_at']+1],'B_takeoff':[115,116],'capacity':1,'failure_time':115},
    'pad_boundary':'B starts PAD occupancy exactly at A candidate landing end; [start,end) release precedes acquire.',
    'takeoff_capacity':{'time':40,'simultaneous':2,'capacity':1},'waiting_capacity':{'time':0,'simultaneous':2,'capacity':1},
    'charge_locked':'Original charge starts113 after baseline turnaround113, but before candidate turnaround116.999686. No silent rebooking.',
    'twenty_forty':{'tasks':40,'pairs':190,'baseline_events':4,'candidate_events':2,
        'reason':'Only archived primary A is authorized for height change; unchanged A2/B2 cross at171 and221. Not a successful all-chain clearance.'}}

EXPECTED={name:('EXECUTION_COMPLETE','UNVERIFIED') for name in ('clear','height_certificate','already_safe','chain','charge_execute','pad_boundary','unknown_motion','five','twenty')}
EXPECTED.update({name:('EXECUTION_COMPLETE','INFEASIBLE') for name in ('climb_contact','deadline','third_new','twenty_forty')})
EXPECTED.update({name:('FAILED','INFEASIBLE') for name in ('chain_early','charge_locked','charge_capacity','low_energy','takeoff_capacity','landing_capacity','waiting_capacity','pad_capacity')})
EXPECTED.update({name:('UNVERIFIED','UNVERIFIED') for name in ('missing_speed','gap','height_jump','missing_resources','missing_policy','missing_energy','missing_chain','bad_fingerprint')})
EXPECTED['height_bounds']=('UNVERIFIED','INFEASIBLE')
EXPECTED.update({name:('ABORTED','ABORTED') for name in ('event_budget','point_budget')})
