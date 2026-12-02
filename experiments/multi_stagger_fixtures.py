"""Task40 synthetic inputs and human arithmetic, never computed by replay."""
import copy
import math

from algorithms.city_delivery import LocalFrame
from backend.multi_task_staggering import SearchPolicy
from experiments.fixed_plan_p3_fixtures import fixture as carrier
from experiments.fixed_plan_p2_fixtures import bind

TRUTHS = {
    'two_adjusted': 'Both tasks of A shifted2 and B shifted4: relative gap2s; perpendicular minH=10*2/sqrt(2)=14.142m>10, all four crossings clear.',
    'three_related': 'Three120-degree diameters, speed10; waits0,3,6. Equal-speed crossing min=10*cos(theta/2)*gap >=15m; full return intervals must also be checked.',
    'two_missions': 'A first wait2, second wait4, B unchanged. Crossings gap2/4, minH14.142/28.284m. Starts12/134, deliveries93/215, returns113/235, READY115/237.',
    'tight_chain': 'A2 fixed113, A1 wait2 -> READY115. Reject; do not silently change113.',
    'explicit_chain': 'Same frozen113 start; explicit A1=2,A2=2 -> A2 start115, first READY115, half-open ground handoff legal.',
    'wait_capacity': 'Both drones occupy W at0, Wcap1: deny second acquisition immediately. No future wait can repair initial W2>1.',
    'wait_blocks_takeoff': 'A start10, B start12, Tcap1. Wait A2 aligns both takeoffs42; second request denied; no automatic queue.',
    'third_new': 'C flies x=-50,y=-100..100 at10m/s, start7. A crosses x=-50 at46, C at48; original min14.142m>10. A wait2 crosses at48 and creates A/C proximity. B/C parallel lanes50m apart. Second starts130/127 repeat the same geometry.',
    'late': 'A1 baseline delivered91, deadline92; wait2 delivers93, retain DELIVERED late=true; reject schedule.',
    'low_energy': 'A initial26.1%, two400m missions each .6pp: first25.5, second24.9<25 reserve. No reset or automatic charge.',
    'charge_locked': 'A1 ready113; wait2 ->115, locked A2 charge starts113 -> infeasible. Never rebook.',
    'independent_four': 'A/B crossing near0 and C/D crossing y=2000; no inter-cluster proximity. Delay A and C by2 clears two independent crossing sets in both tasks.',
    'no_improvement': 'Three identical colocated lanes have known simultaneous ground proximity at0 under every nonnegative wait; waiting cannot erase it.',
    'safe': 'Two parallel lanes separated500m: baseline no proximity; search must return NO_CONFIRMED_CONFLICT.',
    'missing_capacity': 'T capacity null -> UNVERIFIED before execution, never infinity.',
}


def fixture(name='two_adjusted'):
    n=3 if name in ('three_related','third_new','no_improvement') else 4 if name=='independent_four' else 2
    p,_,r,l,_=carrier('scale20',fleet_size=n)
    p.update(scenario_id='task40-'+name, scenario_version='task40-hand-truth-v1',
        model_assumption_reference='Task40 explicitly synthetic finite pools and analytic crossing truth')
    frame=LocalFrame(0,0)
    def geo(x,y):
        q=frame.to_geo((x,y),100);return [q['lon'],q['lat'],q['alt']]
    routes={'A':((-100,0),(100,0)),'B':((0,-100),(0,100))}
    if name=='three_related':
        routes={did:((-100*math.cos(i*math.pi/3),-100*math.sin(i*math.pi/3)),
                     (100*math.cos(i*math.pi/3),100*math.sin(i*math.pi/3))) for i,did in enumerate('ABC')}
    if name=='third_new':routes['C']=((-50,-100),(-50,100))
    if name=='independent_four':routes.update(C=((-100,2000),(100,2000)),D=((0,1900),(0,2100)))
    if name=='no_improvement':routes={did:routes['A'] for did in 'ABC'}
    if name=='safe':routes['B']=((-100,500),(100,500))
    for task in p['tasks']:
        home,drop=[geo(*pt) for pt in routes[task['drone_id']]]
        task.update(home_position=home,pickup_position=copy.deepcopy(home),dropoff_position=drop,
            motion_knots=[{'offset_seconds':at,'position':copy.deepcopy(pos)} for at,pos in ((0,home),(20,drop),(50,drop),(70,home))])
        p['station_berths'][task['drone_id']]=home
    by={t['id']:t for t in p['tasks']};orders={o['id']:o for o in p['orders']}
    waits={}
    if name=='two_adjusted':waits={'TA1':2,'TA2':2,'TB1':4,'TB2':4}
    elif name=='three_related':waits={'TB1':3,'TB2':3,'TC1':6,'TC2':6}
    elif name=='two_missions':waits={'TA1':2,'TA2':4}
    elif name in ('tight_chain','explicit_chain'):
        by['TA2']['task_start']=113;waits={'TA1':2,'TA2':2 if name=='explicit_chain' else 0}
    elif name=='wait_blocks_takeoff':
        by['TB1']['task_start']=12;by['TB2']['task_start']=132;r['stations'][0]['pools']['T']=1;waits={'TA1':2,'TA2':2}
    elif name=='wait_capacity':r['stations'][0]['pools']['W']=1;waits={'TA1':2}
    elif name=='third_new':
        for tid in ('TC1','TC2'):by[tid]['task_start']-=3
        waits={'TA1':2,'TA2':2}
    elif name=='late':orders['OA1']['deadline_at']=92;waits={'TA1':2}
    elif name=='low_energy':p['drones'][0]['battery_percent']=26.1
    elif name=='charge_locked':
        p['window']['end']=r['window']['end']=650
        p['drones'][0]['battery_percent']=26.1
        by['TA2'].update(task_start=485.5,charge={'start':113,'seconds':372.5})
        orders['OA2']['deadline_at']=640;waits={'TA1':2}
    elif name=='independent_four':waits={'TA1':2,'TA2':2,'TC1':2,'TC2':2}
    elif name=='missing_capacity':r['stations'][0]['pools']['T']=None
    p,_,r=bind(p,{},r)
    return {'plan':p,'resources':r,'limits':l},waits,TRUTHS[name]


def declaration():
    return {'version':'task40-validation-manifest-v1','source_kind':'SYNTHETIC_TEST',
        'cases':TRUTHS,'dense_source':'logs/stage3-1-4-4-robustness-20261029-01/encoding-corrected-inputs/dense_twenty.json',
        'dense_source_sha256':'cc7353762a71d9b3d0155c4a3457a26d900e7c9f414a0037f722451f61dd617f',
        'policy':{'step_seconds':2,'max_wait_seconds':38,'max_candidates':24,'wall_seconds':180},
        'dense_comparators':{'BASELINE':'no controls','A_ONLY':'archived wait_first mapped by original task map, no speed or height',
            'MULTI_STAGGER':'new bounded explicit wait-vector search, original horizontal motion only'},
        'rules':'Freeze before execution; no change to old parameters or fixtures; any mismatch is retained; no global optimality claim',
        'unknown_guard':'No unknown accepted; no partial execution zero-conflict claim'}
