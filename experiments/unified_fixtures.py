"""Predeclared development/held-out synthetic cases, never a historical edit."""
import copy
import math
from pathlib import Path

from algorithms import vertical_separation as v
from algorithms.preflight_speed import canonical
from algorithms.trajectory_conflicts import digest, Config
from algorithms.city_delivery import LocalFrame
from backend import unified_deconfliction as u
from backend import vertical_fixed_plan as vf
from experiments.combined_fixtures import load_sources
from experiments.vertical_energy_fixtures import load, parameters, PREVIOUS
from experiments.vertical_fixtures import seal_source, seal
from experiments.vertical_fixed_fixtures import seal_execution
from experiments.fixed_plan_p2_fixtures import bind
from experiments.conflict_quality import geographic

DEVELOPMENT = ('already_safe','stagger_wins','speed_wins','vertical_wins','pair_combo',
               'still_conflict','third_new','deadline','waiting_capacity','low_energy',
               'gap','chain','chain_early','charge_execute','unknown_motion','bad_fingerprint',
               'event_budget','twenty_forty')
# Fixed before executing any new eight-way study. No parameter search or tuning.
VALIDATION = ('heldout_cross120','heldout_safe120','heldout_chain120')
EXTENSION = ('only_stagger_reserve','only_speed_reserve','only_speed_reserve_corrected')
DECLARATION = {
    'scope':'SYNTHETIC_TEST_ONLY', 'development':list(DEVELOPMENT),'held_out':list(VALIDATION),
    'controls':{'wait_source':'Task30 pinned TA1=2 seconds','speed_source':'Task33 pinned TA1/TA2=0.8',
                'vertical_source':'Task35 bound A primary, layer110m, climb/descent10m/s'},
    'energy_parameters':parameters(), 'no_tuning_after_validation':True,
    'heldout_geometry':{'half_length_m':120,'horizontal_speed_mps':10,
                        'safe_B_pickup_start':17,'second_task_start':145},
    'truth_basis':'Hand analytic crossing/half-open resource table, not executor classifications',
    'manual_rules':{
        'clear':'Original crossing centers51,101; 0.8 speed adds5s delivery/10s return; wait adds2s once.',
        'stagger_wins':'half20/v10: 2s wait gives min horizontal14.142m; slowdown alone gives <10m outbound.',
        'speed_wins':'half100/v5: 2s wait gives7.071m<10, 0.8 yields center-time gap5s and min15.617m>10.',
        'vertical_wins':'half20/v5: wait gap2s and slowdown gap1s both insufficient;110m layer vs100m gives ~10m>5 vertical.',
        'pair_combo':'half40/v5: wait alone2s and slowdown alone2s insufficient; combined gap4s gives12.494m>10 outbound.',
        'deadline':'Clear baseline delivered91; slowdown96; wait+slow98; deadline97 unchanged.',
        'waiting_capacity':'At0 all2 aircraft occupy waiting poolW, capacity1 -> DENIED independent of energy.',
        'chain_early':'A2 fixed116; originalA1 READY113; wait+speed READY125; never auto-reschedule.',
        'low_energy':'Initial25.3 less than25 reserve+~0.6 horizontal pp, fails even without vertical.',
        'heldout_cross120':'Centers53,107; delivery95, return119, ready121. 0.8 => delivery101, return131, ready133.',
        'heldout_safe120':'B starts7s afterA. Baseline minH49.497m>10. Interventions need full recheck, no tuning.',
        'heldout_chain120':'A2 fixed145 > baseline121 and even all-method READY~138.9995. Full chain still screened.'}
}


def _geometry(original, half, speed, *, safe=False, chain=False):
    """Authored synthetic source, not a transformed historical archive."""
    p,c,r = original['plan'],original['candidate'],original['resources']
    bundle=original['source_bundle']; inp=bundle['input']; sp=inp['plan']; travel=2*half/speed
    labels=('start','pickup_start','pickup_complete','airborne','dropoff_arrival','delivered_at','station_arrival','landing_complete','ready_at')
    for m in sp['missions']:
        did=m['drone_id'];home,drop=((-half,0,100),(half,0,100)) if did=='A' else ((0,-half,100),(0,half,100))
        wait=17 if safe and did=='B' else 10
        actions=[('WAIT',wait,home,home),('PICKUP_SERVICE',30,home,home),('TAKEOFF',1,home,home),
                 ('FLIGHT',travel,home,drop),('DELIVERY_SERVICE',30,drop,drop),('FLIGHT',travel,drop,home),
                 ('LANDING',1,home,home),('TURNAROUND',1,home,home)]
        nodes=[];segments=[];marks={};clock=0
        def point(at,xyz):
            node={'id':f'{did}-N{len(nodes):03}','time':at,'position':list(geographic(*xyz)),
                  'continuity_known':True,'incoming_break':False,'faulted':False}
            nodes.append(node);return node['id']
        last=point(0,home);marks['start']=last
        for i,(kind,seconds,a,b) in enumerate(actions):
            first=last
            for offset in [*range(2,math.ceil(seconds),2),seconds]:
                if offset>seconds:continue
                last=point(clock+offset,tuple(x+(y-x)*offset/seconds for x,y in zip(a,b)))
            clock+=seconds;marks[labels[i+1]]=last
            segments.append({'kind':kind,'from':first,'to':last,
                             'continuity':'EXPLICIT_LINEAR' if kind=='FLIGHT' else 'EXPLICIT_STATIONARY'})
        m.update(nodes=nodes,segments=segments,milestones=marks,base_speed_mps=speed,deadline_at=190)
        m['terminal_hold']['position']=copy.deepcopy(nodes[-1]['position'])
    candidate=inp['candidate'];a=sp['missions'][0]
    candidate['plans_by_task']['T-A']['flight_sections']=[{'segment_index':i,'climb_anchor_id':a['segments'][i]['from'],
                                                         'cruise_height_m':110} for i in (3,5)]
    seal_source(sp);candidate.update(parent_plan_fingerprint=digest(canonical(sp)),
        assignment_fingerprint=sp['assignment_fingerprint'],trajectory_fingerprint=sp['trajectory_fingerprint']);seal(candidate)
    bundle['result']=v.study(sp,Config(**inp['detector_config']),candidate)
    bundle['provenance']={'kind':'TASK37_NEW_SYNTHETIC','reference':'Declared geometry, not a modified stored historical record'}
    frame=LocalFrame(0,0)
    for m in sp['missions']:
        ns={n['id']:n for n in m['nodes']};mk={k:ns[i]['time'] for k,i in m['milestones'].items()}
        home=copy.deepcopy(ns[m['milestones']['start']]['position']);drop=copy.deepcopy(ns[m['milestones']['dropoff_arrival']]['position'])
        drone=next(d for d in p['drones'] if d['id']==m['drone_id']);sx,sy=frame.scales()
        drone['speed_mps']=math.hypot((drop[0]-home[0])*sx,(drop[1]-home[1])*sy)/travel
        p['station_berths'][m['drone_id']]=home
        for t in p['tasks']:
            if t['drone_id']!=m['drone_id']:continue
            t.update(home_position=home,pickup_position=copy.deepcopy(home),dropoff_position=drop,
                     motion_knots=[{'offset_seconds':at,'position':copy.deepcopy(pos)} for at,pos in
                                   ((0,home),(travel,drop),(travel+30,drop),(travel*2+30,home))])
            t['task_start']=145 if t['predecessor_id'] else mk['pickup_start']
        next(o for o in p['orders'] if o['id']==m['order_id'])['deadline_at']=190


def fixture(name='vertical_wins'):
    archive={'already_safe':'already_safe','third_new':'third_new','deadline':'clear',
             'waiting_capacity':'waiting_capacity','low_energy':'low_energy','gap':'gap',
             'chain':'chain','chain_early':'chain_early','charge_execute':'charge_execute',
             'unknown_motion':'unknown_motion','twenty_forty':'twenty_forty',
             'heldout_chain120':'chain'}.get(name,'clear')
    original=load(PREVIOUS/(archive+'-input.json'))
    p,c,r=original['plan'],original['candidate'],original['resources']
    geometry={'stagger_wins':(20,10),'speed_wins':(100,5),'vertical_wins':(20,5),
              'only_stagger_reserve':(20,10),'only_speed_reserve':(100,5),
              'only_speed_reserve_corrected':(100,5),
              'pair_combo':(40,5),'still_conflict':(20,5)}
    if name in geometry:_geometry(original,*geometry[name])
    # Additional development controls: manual reserve distinguishes single rules.
    # These do not change the already frozen held-out input or model parameters.
    if name=='only_stagger_reserve':p['drones'][0]['battery_percent']=25.3
    if name=='only_speed_reserve':p['drones'][0]['battery_percent']=26.3
    if name=='only_speed_reserve_corrected':p['drones'][0]['battery_percent']=25.7
    if name in VALIDATION:_geometry(original,120,10,safe=name=='heldout_safe120',chain=name=='heldout_chain120')
    if name=='still_conflict':
        inp=original['source_bundle']['input']
        for section in inp['candidate']['plans_by_task']['T-A']['flight_sections']:section['cruise_height_m']=103
        seal(inp['candidate']);original['source_bundle']['result']=v.study(inp['plan'],Config(**inp['detector_config']),inp['candidate'])
    if name=='deadline':
        p['orders'][0]['deadline_at']=97
        inp=original['source_bundle']['input'];inp['plan']['missions'][0]['deadline_at']=97
        seal_source(inp['plan']);vc=inp['candidate'];vc.update(parent_plan_fingerprint=digest(canonical(inp['plan'])),
            assignment_fingerprint=inp['plan']['assignment_fingerprint'],trajectory_fingerprint=inp['plan']['trajectory_fingerprint'])
        seal(vc);original['source_bundle']['result']=v.study(inp['plan'],Config(**inp['detector_config']),vc)
    if name=='event_budget':original['limits']['max_events']=5
    p['scenario_id']='unified-synthetic-'+name
    p['scenario_version']='unified-fixed-source-v1'
    p,c,r=bind(p,c,r);original.update(plan=p,candidate=c,resources=r)
    c.update(source_input_fingerprint=digest(original['source_bundle']['input']),
             source_result_fingerprint=digest(original['source_bundle']['result']))
    seal_execution(c)
    sources=load_sources();old_order=sources['speed']['artifact']['plan']['task_order']
    mapping={tid:old_order[did][i] for did,ids in p['task_order'].items() for i,tid in enumerate(ids)}
    request={'format':u.FORMAT,'version':u.VERSION,'parent_input_fingerprint':digest(u.energy.canonical_original(original)),
        'energy_model':parameters(),'source_ids':{'STAGGER':'wait_first','SPEED':'speed'},'task_map':mapping,
        'transfer_scope':'EXPLICIT_SYNTHETIC_CONTROL_PARAMETER_TRANSFER_ONLY',
        'authorization_reference':'Task37 new synthetic source-bound experiment; only pinned controls transfer, never prior PASS',
        'composition_order':copy.deepcopy(u.ORDER),'already_applied_components':[]}
    request['payload_fingerprint']=u.fingerprint(request)
    if name=='bad_fingerprint':request['parent_input_fingerprint']='mismatch';request['payload_fingerprint']=u.fingerprint(request)
    return original,request,sources
