"""Explicit continuous synthetic geometry and independent arithmetic, no P3 edits."""
import copy
import math
from algorithms.preflight_speed import FORMAT as SOURCE_FORMAT,bindings,canonical
from algorithms.vertical_separation import FORMAT,VERSION,candidate_fingerprint
from algorithms.trajectory_conflicts import Config,digest
from experiments.conflict_quality import geographic

CONFIG=Config(0,0,10,5,5,200)


def seal_source(plan):
    plan['assignment_fingerprint'],plan['trajectory_fingerprint']=bindings(plan)
    return plan


def seal(candidate):
    candidate['payload_fingerprint']=candidate_fingerprint(candidate)
    return candidate


def fixture(name='clear'):
    n=20 if name=='twenty' else 5 if name=='five' else 3 if name in ('third_party','climb_intercept') else 2
    plan={'format':SOURCE_FORMAT,'source_kind':'SYNTHETIC_TEST','coordinate_system':'WGS84_DEGREES_ELLIPSOID_METERS',
          'assumption_reference':'Task35 explicit kinematic synthetic trajectories; not hardware or surveyed airspace',
          'scenario_id':'vertical-'+name,'seed':42,'window':{'start':0,'end':200,'unit':'simulation_seconds'},'manifest_complete':True,'missions':[]}
    for i in range(n):
        did=chr(65+i);wait=10
        home,drop=((-100,0,100),(100,0,100)) if i==0 else ((0,-100,100),(0,100,100)) if i==1 else ((i*500,1000,100),(i*500+200,1000,100))
        if name=='third_party' and did=='C':home,drop=(-110,0,110),(90,0,110)
        if name=='climb_intercept' and did=='C':home,drop=(-100,0,107.5),(-100,200,107.5);wait=50
        if name=='already_safe' and did=='B':wait=15
        labels=('start','pickup_start','pickup_complete','airborne','dropoff_arrival','delivered_at','station_arrival','landing_complete','ready_at')
        actions=[('WAIT',wait,home,home),('PICKUP_SERVICE',30,home,home),('TAKEOFF',1,home,home),('FLIGHT',20,home,drop),
                 ('DELIVERY_SERVICE',30,drop,drop),('FLIGHT',20,drop,home),('LANDING',1,home,home),('TURNAROUND',1,home,home)]
        nodes=[];segments=[];marks={};clock=0
        def point(at,xyz):
            node={'id':f'{did}-N{len(nodes):03}','time':at,'position':list(geographic(*xyz)),
                  'continuity_known':True,'incoming_break':False,'faulted':False};nodes.append(node);return node['id']
        last=point(0,home);marks['start']=last
        for index,(kind,duration,a,b) in enumerate(actions):
            first=last
            for offset in [*range(2,duration,2),duration]:
                last=point(clock+offset,tuple(x+(y-x)*offset/duration for x,y in zip(a,b)))
            clock+=duration;marks[labels[index+1]]=last
            segments.append({'kind':kind,'from':first,'to':last,'continuity':'EXPLICIT_LINEAR' if kind=='FLIGHT' else 'EXPLICIT_STATIONARY'})
        mission={'drone_id':did,'task_id':'T-'+did,'order_id':'O-'+did,'attempt_id':'ATT-'+did,'base_speed_mps':10.,
            'release_at':0,'deadline_at':190,'nodes':nodes,'segments':segments,'milestones':marks,'dependent_tasks':[],
            'terminal_hold':{'position':copy.deepcopy(nodes[-1]['position']),'until':200,'evidence_reference':'Synthetic stationary berth certified only to analysis boundary'}}
        plan['missions'].append(mission)
    a=plan['missions'][0]
    if name=='deadline':a['deadline_at']=92
    if name=='dependency':a['dependent_tasks']=[{'task_id':'T-A2','fixed_start_at':116}]
    if name=='gap':a['nodes']=[n for n in a['nodes'] if n['time'] not in (45,47)]
    if name=='break':next(n for n in a['nodes'] if n['time']==45)['incoming_break']=True
    if name=='speed_change':next(n for n in a['nodes'] if n['time']==45)['time']=44.5
    if name=='height_jump':next(n for n in a['nodes'] if n['time']==45)['position'][2]+=20
    if name=='missing_height':a['nodes'][0]['position'][2]=None
    if name=='window':
        plan['window']['end']=115
        for m in plan['missions']:m['terminal_hold']['until']=115
    seal_source(plan)
    sections={m['task_id']:{'drone_id':m['drone_id'],'flight_sections':[]} for m in plan['missions']}
    for index in (3,5):
        leg=a['segments'][index]
        anchor=next(n['id'] for n in a['nodes'] if n['time']==51) if name=='late_climb' and index==3 else leg['from']
        sections['T-A']['flight_sections'].append({'segment_index':index,'climb_anchor_id':anchor,
            'cruise_height_m':103 if name=='insufficient' else 150 if name=='out_of_bounds' else 139 if name=='uncertified_bounds' else 110})
    candidate={'format':FORMAT,'version':VERSION,'candidate_id':name,'parent_plan_fingerprint':digest(canonical(plan)),
        'assignment_fingerprint':plan['assignment_fingerprint'],'trajectory_fingerprint':plan['trajectory_fingerprint'],
        'plans_by_task':sections,'vertical_model':{'source_kind':'SYNTHETIC_MODEL_ASSUMPTION',
            'reference':'Task35 explicit assumed speeds/bounds, not real UAV performance or legal flight limits',
            'climb_mps':10.,'descent_mps':10.,'max_vertical_mps':20.,'min_height_m':80.,'max_height_m':140.,'sample_seconds':1.},
        'energy_evidence':None}
    if name=='missing_vertical_speed':candidate['vertical_model']['climb_mps']=None
    if name=='zero_vertical_speed':candidate['vertical_model']['descent_mps']=0
    if name=='missing_bounds':candidate['vertical_model']['max_height_m']=None
    seal(candidate)
    if name=='bad_fingerprint':candidate['payload_fingerprint']='bad'
    return plan,candidate,CONFIG


NAMES=('clear','late_climb','third_party','climb_intercept','insufficient','out_of_bounds','uncertified_bounds',
       'missing_height','deadline','dependency','missing_vertical_speed','zero_vertical_speed','missing_bounds',
       'energy_unknown','gap','break','speed_change','height_jump','already_safe','bad_fingerprint','window','five','twenty')

# Independent equatorial ellipsoid arithmetic, not a call to the retimer.
HOME_HEIGHT=math.hypot(6378137+100,100)-6378137
TRANSITION_SECONDS=(110-HOME_HEIGHT)/10
TRUTH={'origin':'Independent hand time table and planar geometry, no vertical strategy or detector invoked',
    'source_crossing_times':[51,101],'source_events':2,'source_home_ellipsoid_height_m':HOME_HEIGHT,
    'clear':{'climb_end':41+TRANSITION_SECONDS,'outbound_cruise_end':61+TRANSITION_SECONDS,
        'delivered_at':91+2*TRANSITION_SECONDS,'return_at':111+4*TRANSITION_SECONDS,
        'ready_at':113+4*TRANSITION_SECONDS,'height_conversion_count':4,
        'vertical_distance_m':4*(110-HOME_HEIGHT),'flight_delta_seconds':4*TRANSITION_SECONDS,
        'near_cross_horizontal_ideal_m':10*TRANSITION_SECONDS/math.sqrt(2),'near_cross_vertical_m_approximately':10},
    'late_climb':'At51 A/B already co-located atENU100 when A only begins climbing; layer cannot retroactively clear that contact.',
    'climb_intercept':'C waits above A berth atENU107.5. A rising100->110 enters vertical threshold5 while still climbing; original vertical7.5 is outside.',
    'third_party':'C outbound x=-110+10u,z110, A high outbound aboutx=-110+10u,z110: new A/C event after full-layer assignment.',
    'insufficient':'Layer103: near crossing horizontal about2.12m and vertical about3m, both below H10/V5.',
    'deadline':'Original delivered91<=92, candidate about93>92.',
    'dependency':'Original ready113<=116, candidate about117>116; future task is not shifted or filled in.',
    'height_certificate':'Fixed lon/lat transitions exact; other ENU/ECEF chords use conservative 1-Lipschitz endpointheight +/- half chord length.'}

# Declared before the experiment: these are manual model expectations, not
# classifications obtained by calling the implementation under test.
EXPECTATIONS={
    'clear':('TRAJECTORY_ACCEPTABLE','UNVERIFIED'),
    'late_climb':('TRAJECTORY_REJECTED','REJECTED'),
    'third_party':('TRAJECTORY_REJECTED','REJECTED'),
    'climb_intercept':('TRAJECTORY_REJECTED','REJECTED'),
    'insufficient':('TRAJECTORY_REJECTED','REJECTED'),
    'out_of_bounds':('TRAJECTORY_REJECTED','REJECTED'),
    'uncertified_bounds':('UNVERIFIED','UNVERIFIED'),
    'missing_height':('UNVERIFIED','UNVERIFIED'),
    'deadline':('TRAJECTORY_ACCEPTABLE','REJECTED'),
    'dependency':('UNVERIFIED','REJECTED'),
    'missing_vertical_speed':('UNVERIFIED','UNVERIFIED'),
    'zero_vertical_speed':('UNVERIFIED','UNVERIFIED'),
    'missing_bounds':('UNVERIFIED','UNVERIFIED'),
    'energy_unknown':('TRAJECTORY_ACCEPTABLE','UNVERIFIED'),
    'gap':('UNVERIFIED','UNVERIFIED'),
    'break':('UNVERIFIED','UNVERIFIED'),
    'speed_change':('TRAJECTORY_REJECTED','REJECTED'),
    'height_jump':('TRAJECTORY_REJECTED','REJECTED'),
    'already_safe':('TRAJECTORY_ACCEPTABLE','UNVERIFIED'),
    'bad_fingerprint':('UNVERIFIED','UNVERIFIED'),
    'window':('TRAJECTORY_REJECTED','REJECTED'),
    'five':('TRAJECTORY_ACCEPTABLE','UNVERIFIED'),
    'twenty':('TRAJECTORY_ACCEPTABLE','UNVERIFIED'),
}
