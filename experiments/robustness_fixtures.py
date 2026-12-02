"""Task38 pre-registered synthetic hold-out specifications; not a tuner.

All geometry, clocks and scarce pools are declared before eight-way execution.
Source evidence is computed by the existing source protocol, never treated as
an independent expected answer. Expected controls below come from hand maths.
"""
import copy
from dataclasses import asdict
import math

from algorithms import vertical_separation as vertical
from algorithms.city_delivery import LocalFrame
from algorithms.preflight_speed import canonical
from algorithms.trajectory_conflicts import Config, digest
from backend import unified_deconfliction as unified
from backend import vertical_fixed_plan as vf
from backend import vertical_energy as energy
from experiments.combined_fixtures import load_sources
from experiments.conflict_quality import geographic
from experiments.fixed_plan_p2_fixtures import bind
from experiments.fixed_plan_p3_fixtures import fixture as carrier
from experiments.vertical_energy_fixtures import parameters
from experiments.vertical_fixtures import fixture as source_template, seal_source, seal
from experiments.vertical_fixed_fixtures import seal_execution

VERSION='task38-robustness-validation-v1'
SPECS=(
    {'id':'safe_two','n':2,'half':132,'speed':13.2,'b_start':23,'expect':{'BASELINE':'FEASIBLE'},
     'truth':'B crosses13s later; original perpendicular minH=13*13.2/sqrt(2)=121.34m>10. No intervention required.'},
    {'id':'only_stagger_two','n':2,'half':24,'speed':12,'initial_a':25.35,
     'expect':{'STAGGER_ONLY':'FEASIBLE','SPEED_ONLY':'INFEASIBLE','VERTICAL_ONLY':'INFEASIBLE'},
     'truth':'Roundtrip96m costs0.144pp;25.35-.144>25, extra vertical~.6 fails. Wait minH16.97m; speed first gap.5s insufficient.'},
    {'id':'only_speed_two','n':2,'half':90,'speed':4.5,'initial_a':25.65,
     'expect':{'STAGGER_ONLY':'INFEASIBLE','SPEED_ONLY':'FEASIBLE','VERTICAL_ONLY':'INFEASIBLE'},
     'truth':'Roundtrip360m costs.54pp;25.65-.54>25; extra vertical~.6 fails. Wait minH6.364m<10; slow first gap5s, minH14.056m>10.'},
    {'id':'only_vertical_two','n':2,'half':27,'speed':4.5,
     'expect':{'STAGGER_ONLY':'INFEASIBLE','SPEED_ONLY':'INFEASIBLE','VERTICAL_ONLY':'FEASIBLE'},
     'truth':'Wait minH6.364m; slow first gap1.5s minH4.217m; layer110 versus100 gives ~10m vertical>5, climb completes before crossing.'},
    {'id':'time_combo_two','n':2,'half':45,'speed':4.5,'initial_a':25.7,
     'expect':{'STAGGER_ONLY':'INFEASIBLE','SPEED_ONLY':'INFEASIBLE','VERTICAL_ONLY':'INFEASIBLE','STAGGER_SPEED':'FEASIBLE'},
     'truth':'Roundtrip180m=.27pp; extra vertical~.6 fails25 reserve. Wait first minH6.36; slow first gap2.5s minH7.028; joint gap4.5s minH12.65>10.'},
    {'id':'third_intercept_three','n':3,'half':90,'speed':9,'special':'third',
     'expect':{'COMBINED_ALL':'INFEASIBLE'},
     'truth':'C flies(-111.6,0,110)->(68.4,0,110) in25s from41. At55 Cx=-10.8; ALL A atx~-10.8,h110. Original A h100 separates fromC by10m.'},
    {'id':'deadline_two','n':2,'half':84,'speed':8.4,'deadline_a':97.5,
     'expect':{'SPEED_ONLY':'FEASIBLE','STAGGER_SPEED':'INFEASIBLE','COMBINED_ALL':'INFEASIBLE'},
     'truth':'A delivery baseline91,W93,S96,V~93;WS98>97.5;ALL~100>97.5. Late remains DELIVERED, not failed order.'},
    {'id':'vertical_reserve_five','n':5,'half':75,'speed':7.5,'initial_a':25.7,
     'expect':{'SPEED_ONLY':'FEASIBLE','VERTICAL_ONLY':'INFEASIBLE'},
     'truth':'Roundtrip300m=.45pp;25.7-.45=25.25. Add vertical~.6 ->24.65<25; other3 lanes far away.'},
    {'id':'takeoff_three','n':3,'half':78,'speed':7.8,'parallel':True,'pools':{'T':2},
     'expect':{'BASELINE':'INFEASIBLE'},'truth':'Three simultaneous takeoff claims[40,41), Tcapacity2. Third stable-ID acquisition denied; charging capacity irrelevant.'},
    {'id':'landing_four','n':4,'half':88,'speed':8.8,'parallel':True,'pools':{'L':3},
     'expect':{'BASELINE':'INFEASIBLE'},'truth':'Four unchanged returns111 and landing[111,112), Lcapacity3. Shifts may remove contention but must be reexecuted.'},
    {'id':'waiting_five','n':5,'half':82,'speed':8.2,'parallel':True,'pools':{'W':4},
     'expect_all':'INFEASIBLE','truth':'At0 five waiting occupants versusW4, independent of future delay/flight/height.'},
    {'id':'charging_four','n':4,'half':92,'speed':9.2,'parallel':True,'charge_all':True,'pools':{'C':1},
     'expect_all':'INFEASIBLE','truth':'Each explicitly99.8%, charging[0,1) at.2pp/s; Ccapacity1 denies second same-time claimant. No auto-rebooking.'},
    {'id':'pad_three','n':3,'half':96,'speed':9.6,'parallel':True,'special':'pad','pools':{'PAD':1},
     'expect':{'BASELINE':'FEASIBLE','VERTICAL_ONLY':'INFEASIBLE'},
     'truth':'A airborne41, original landing[111,112); B takeoff[115,116). Vertical A lands[~114.9997,~115.9997), competes withB. C takeoff50 distinct.'},
    {'id':'gap_three','n':3,'half':108,'speed':10.8,'gap':True,
     'expect_all':'UNVERIFIED','truth':'Remove A non-milestone nodes45,47: consecutive43->49 is6s>max_gap5. No interpolation/repair or zero-conflict claim.'},
    {'id':'missing_capacity_three','n':3,'half':112,'speed':11.2,'pools':{'L':None},
     'expect_all':'UNVERIFIED','truth':'Landing capacity explicitlyunknown; no group has complete resource evidence.'},
    {'id':'chain_tight_three','n':3,'half':120,'speed':12,'chain':'A','second_start':117.5,
     'expect':{'STAGGER_ONLY':'FEASIBLE','SPEED_ONLY':'INFEASIBLE','COMBINED_ALL':'INFEASIBLE'},
     'truth':'First READY baseline113,W115,S123,ALL~129; A2 fixed117.5 cannot be silently shifted. Last three fail compile before a full track exists.'},
    {'id':'chain_roomy_five','n':5,'half':132,'speed':13.2,'chain':'A','second_start':143,
     'expect':{'SPEED_ONLY':'FEASIBLE','COMBINED_ALL':'FEASIBLE'},
     'truth':'First ALL READY~129<143. A2 takes off173, airborne174; .8 delivery229, return254, READY256. Battery inherited, no charge reset.'},
    {'id':'remote_twenty','n':20,'half':120,'speed':12,'chain':'ALL','second_start':150,'special':'angle60',
     'expect':{'BASELINE':'INFEASIBLE','SPEED_ONLY':'FEASIBLE'},
     'truth':'Only A/B intersect at60degrees, others remote. First/second center gaps under slow A are2.5s; minH~22.68m>10. 40tasks and190pairs required.'},
    {'id':'dense_twenty','n':20,'half':150,'speed':15,'chain':'ALL','second_start':150,'special':'radial',
     'expect_all':'INFEASIBLE',
     'truth':'Twenty diameters atangles0..171 degrees step9. All passcenter at51/101,191/241. C/D are unmodified under every control and still coincide. All40 tasks still complete.'},
)
NAMES=tuple(s['id'] for s in SPECS)


def declaration():
    return {'version':VERSION,'split':'INDEPENDENT_SYNTHETIC_VALIDATION_NO_TUNING',
        'cases':copy.deepcopy(SPECS),'energy_parameters':parameters(),
        'fixed_controls':{'wait_seconds':2,'speed_scale':.8,'layer_height_m':110,
                          'climb_mps':10,'descent_mps':10,'H_m':10,'V_m':5,'max_gap_s':5},
        'scope':'Synthetic kinematics and finite abstract station pools, not real UAV data',
        'validation_policy':'Freeze all19 input bodies and human expectations before any eight-way call. Never tune after validation; retain deviations.'}


def fixture(name, *, encoder_revision='v1-arithmetic'):
    if encoder_revision not in ('v1-arithmetic','v2-exact-declared-endpoint'):
        raise ValueError('Unknown research fixture encoder')
    spec=next(copy.deepcopy(s) for s in SPECS if s['id']==name);n=spec['n'];h=spec['half'];speed=spec['speed'];travel=2*h/speed
    p,_,r,limits,_=carrier('single20',fleet_size=n);template=copy.deepcopy(p['tasks'][0])
    sp,vc,cfg=source_template('clear');sp['missions']=[]
    end=320 if spec.get('chain') else 230
    sp.update(scenario_id='task38-'+name,seed=38000+NAMES.index(name),window={'start':0,'end':end,'unit':'simulation_seconds'},
              assumption_reference='Task38 predeclared independent synthetic geometry and explicit clocks, no measured hardware values')
    p.update(format=vf.FORMAT,execution_version=vf.VERSION,execution_semantics=copy.deepcopy(vf.SEMANTICS),
             scenario_id=sp['scenario_id'],scenario_version=VERSION,seed=sp['seed'],
             model_assumption_reference='Task38 declared synthetic ground pools/source-bound geometry; not an archived real run',
             detector_config=asdict(cfg))
    p['window']['end']=r['window']['end']=end
    p['drones']=[];p['tasks']=[];p['orders']=[];p['task_order']={};p['station_berths']={}
    r['source']['reference']='Task38 explicit synthetic capacities; never inferred from charging_slots'
    r['stations'][0]['pools'].update(spec.get('pools',{}))
    frame=LocalFrame(0,0)
    for i in range(n):
        did=chr(65+i);wait=spec.get('b_start',10) if i==1 else 10
        home,drop=((-h,0,100),(h,0,100)) if i==0 else ((0,-h,100),(0,h,100)) if i==1 else ((i*500,1200,100),(i*500+2*h,1200,100))
        duration=travel
        if spec.get('parallel') and i>0:home,drop=(-h,i*600,100),(h,i*600,100)
        if spec.get('special')=='third' and i==2:home,drop=(-111.6,0,110),(68.4,0,110);duration=25
        if spec.get('special')=='pad':wait=85 if i==1 else 20 if i==2 else 10
        if spec.get('special')=='angle60' and i==1:
            home=(-h*.5,-h*math.sqrt(3)/2,100);drop=tuple(-v if j<2 else v for j,v in enumerate(home))
        if spec.get('special')=='radial':
            theta=math.pi*i/n;home=(-h*math.cos(theta),-h*math.sin(theta),100);drop=(-home[0],-home[1],100)
        actions=[('WAIT',wait,home,home),('PICKUP_SERVICE',30,home,home),('TAKEOFF',1,home,home),
                 ('FLIGHT',duration,home,drop),('DELIVERY_SERVICE',30,drop,drop),('FLIGHT',duration,drop,home),
                 ('LANDING',1,home,home),('TURNAROUND',1,home,home)]
        nodes=[];segments=[];marks={};clock=0
        labels=('start','pickup_start','pickup_complete','airborne','dropoff_arrival','delivered_at','station_arrival','landing_complete','ready_at')
        def point(at,xyz):
            nd={'id':f'{did}-N{len(nodes):03}','time':at,'position':list(geographic(*xyz)),
                'continuity_known':True,'incoming_break':False,'faulted':False}
            nodes.append(nd);return nd['id']
        last=point(0,home);marks['start']=last
        for j,(kind,seconds,a,b) in enumerate(actions):
            first=last
            for offset in [*range(2,math.ceil(seconds),2),seconds]:
                if offset>seconds:continue
                xyz=tuple(x+(y-x)*offset/seconds for x,y in zip(a,b))
                if encoder_revision=='v2-exact-declared-endpoint':
                    xyz=b if offset==seconds else a if kind!='FLIGHT' else xyz
                last=point(clock+offset,xyz)
            clock+=seconds;marks[labels[j+1]]=last
            segments.append({'kind':kind,'from':first,'to':last,'continuity':'EXPLICIT_LINEAR' if kind=='FLIGHT' else 'EXPLICIT_STATIONARY'})
        tid='T-'+did;chain=spec.get('chain')=='ALL' or spec.get('chain')==did
        m={'drone_id':did,'task_id':tid,'order_id':'O-'+did,'attempt_id':'ATT-'+did,
           'base_speed_mps':math.dist(home,drop)/duration,'release_at':0,
           'deadline_at':spec.get('deadline_a',end-10) if i==0 else end-10,'nodes':nodes,'segments':segments,'milestones':marks,
           'dependent_tasks':[{'task_id':tid+'2','fixed_start_at':spec['second_start']}] if chain else [],
           'terminal_hold':{'position':copy.deepcopy(nodes[-1]['position']),'until':end,'evidence_reference':'Explicit synthetic berth hold until full analysis boundary'}}
        if spec.get('gap') and i==0:m['nodes']=[nd for nd in nodes if nd['time'] not in (45,47)]
        sp['missions'].append(m)
        by={nd['id']:nd for nd in nodes};home_geo=copy.deepcopy(by[marks['start']]['position']);drop_geo=copy.deepcopy(by[marks['dropoff_arrival']]['position'])
        sx,sy=frame.scales();nominal=math.hypot((drop_geo[0]-home_geo[0])*sx,(drop_geo[1]-home_geo[1])*sy)/duration
        battery=99.8 if spec.get('charge_all') else spec.get('initial_a',50) if i==0 else 50
        p['drones'].append({'id':did,'station_id':'S','speed_mps':nominal,'payload_kg':2,'battery_percent':battery})
        p['station_berths'][did]=home_geo;p['task_order'][did]=[tid]
        task=copy.deepcopy(template);task.update(id=tid,drone_id=did,order_id=m['order_id'],attempt_id=m['attempt_id'],
            predecessor_id=None,successors=[],task_start=wait,home_position=home_geo,pickup_position=copy.deepcopy(home_geo),
            dropoff_position=drop_geo,takeoff_seconds=1,landing_seconds=1,turnaround_seconds=1,
            charge={'start':0,'seconds':1} if spec.get('charge_all') else None,
            motion_knots=[{'offset_seconds':at,'position':copy.deepcopy(pos)} for at,pos in
                          ((0,home_geo),(duration,drop_geo),(duration+30,drop_geo),(2*duration+30,home_geo))])
        p['tasks'].append(task);p['orders'].append({'id':m['order_id'],'weight_kg':1,'release_at':0,'deadline_at':m['deadline_at']})
        if chain:
            t2=copy.deepcopy(task);t2.update(id=tid+'2',order_id=m['order_id']+'2',attempt_id=m['attempt_id']+'2',
                predecessor_id=tid,task_start=spec['second_start'],charge=None)
            task['successors']=[t2['id']];p['task_order'][did].append(t2['id']);p['tasks'].append(t2)
            p['orders'].append({'id':t2['order_id'],'weight_kg':1,'release_at':0,'deadline_at':end-10})
    seal_source(sp)
    vc.update(candidate_id='task38-'+name,parent_plan_fingerprint=digest(canonical(sp)),
              assignment_fingerprint=sp['assignment_fingerprint'],trajectory_fingerprint=sp['trajectory_fingerprint'],
              plans_by_task={m['task_id']:{'drone_id':m['drone_id'],'flight_sections':[]} for m in sp['missions']})
    a=sp['missions'][0]
    vc['plans_by_task']['T-A']['flight_sections']=[{'segment_index':i,'climb_anchor_id':a['segments'][i]['from'],'cruise_height_m':110} for i in (3,5)]
    seal(vc)
    raw={'plan':sp,'candidate':vc,'detector_config':asdict(cfg),'wall_seconds':30}
    source_result=vertical.study(sp,cfg,vc)
    bundle={'input':raw,'result':source_result,'provenance':{'kind':'TASK38_INDEPENDENT_SYNTHETIC_VALIDATION','specification_fingerprint':digest(spec)}}
    p,_,r=bind(p,{},r)
    c={'format':vf.CANDIDATE_FORMAT,'execution_version':vf.VERSION,'candidate_id':'task38-'+name,
       'parent_plan_fingerprint':digest(p),'assignment_fingerprint':p['assignment_fingerprint'],
       'trajectory_fingerprint':p['trajectory_fingerprint'],'resource_model_fingerprint':digest(r),
       'source_input_fingerprint':digest(raw),'source_result_fingerprint':digest(source_result),
       'task_sources':{t['id']:{'kind':'TASK35_PRIMARY' if t['predecessor_id'] is None else 'UNCHANGED_FIXED_SUCCESSOR','drone_id':t['drone_id']} for t in p['tasks']},
       'resource_semantics':{'source_kind':'SYNTHETIC_MODEL_ASSUMPTION','reference':'Task38 same frozen finite pools in all methods; airborne vertical not ground PAD',
                             'rules':copy.deepcopy(vf.RESOURCE_RULES)}}
    seal_execution(c)
    original={'plan':p,'candidate':c,'resources':r,'source_bundle':bundle,'limits':limits}
    sources=load_sources();old=sources['speed']['artifact']['plan']['task_order']
    request={'format':unified.FORMAT,'version':unified.VERSION,'parent_input_fingerprint':digest(energy.canonical_original(original)),
        'energy_model':parameters(),'source_ids':{'STAGGER':'wait_first','SPEED':'speed'},
        'task_map':{tid:old[did][i] for did,chain in p['task_order'].items() for i,tid in enumerate(chain)},
        'transfer_scope':'EXPLICIT_SYNTHETIC_CONTROL_PARAMETER_TRANSFER_ONLY',
        'authorization_reference':'Task38 pre-registered independent synthetic parameter-transfer validation, not historical PASS transfer',
        'composition_order':copy.deepcopy(unified.ORDER),'already_applied_components':[]}
    request['payload_fingerprint']=unified.fingerprint(request)
    return {'original':original,'request':request,'sources':sources,'split':'INDEPENDENT_SYNTHETIC_VALIDATION_NO_TUNING',
            'human_expectation':spec,'specification_fingerprint':digest(spec)}
