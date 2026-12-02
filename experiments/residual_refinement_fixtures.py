"""Small, hand-checkable task41 validation inputs, independent of local search."""
from experiments.multi_stagger_fixtures import fixture as previous
from experiments.fixed_plan_p2_fixtures import bind

TRUTHS={
    'two_clear':'Two perpendicular10m/s routes: delay both A tasks2s gives14.142m minimum, four events disappear, totalwait4s.',
    'third_new':'A+2 removes A/B but creates two A/C outward events: totalwait4s, two events. A+4 gives no proximity: totalwait8s. C crosses x=-50 at48/168, A at46/166 before edits.',
    'late':'A deadline92; first delivered91. Every positive A2s edit delivers93 late; order staysDELIVERED. Do not accept it.',
    'resource':'A/B takeoff40, C/D takeoff42, Tcapacity2. A+2 creates three acquisitions at42 and fails atomically. A+4 does not contend at42.',
    'charge_locked':'A1 READY113; adding2s gives115 but A2 locked charge still starts113. Refuse without rebooking.',
    'no_improvement':'All three start at same physical berth and overlap at0. A timing edit cannot erase observed ground proximity; no global impossibility proof from a finite search.',
    'safe':'Parallel lanes500m apart; return the unchanged seed without trials.',
}


def fixture(name):
    source={'two_clear':'two_missions','third_new':'third_new','late':'late','resource':'independent_four',
            'charge_locked':'charge_locked','no_improvement':'no_improvement','safe':'safe'}[name]
    p,_,_=previous(source)
    if name=='resource':
        for task in p['plan']['tasks']:
            if task['drone_id'] in ('C','D'):task['task_start']+=2
        p['resources']['stations'][0]['pools']['T']=2
        plan,_,resources=bind(p['plan'],{},p['resources']);p.update(plan=plan,resources=resources)
    return p


def declaration():
    return {'version':'task41-local-validation-v1','source_kind':'EXPLICIT_SYNTHETIC_RESEARCH',
        'small_manual_truth':TRUTHS,
        'dense_manual_prediction':{
            'seed_pairs':['A/S','A/T','B/R','B/S'],
            'trial_hand_schedule':{'A':18,'B':14,'C':10,'D':6,'E':2,'F':22,'G':26,'H':30,'I':34,'J':38,
                'K':36,'L':32,'M':28,'N':24,'O':20,'P':16,'Q':12,'R':8,'S':4,'T':0},
            'total_wait_seconds':760,'all_task_waits_same_within_drone':True,
            'same_leg_minimum_rule':'15*abs(cos(angle/2))*abs(wait_i-wait_j); minima must be inside common moving segments',
            'cross_leg_infinite_line_lower_bound_m':'15*sin(4.5deg)*(50-38)=14.1226372306 >10',
            'endpoint_to_other_flight_line_min_m':'150*sin(9deg)=23.465169756 >10',
            'prediction':'No proximity for this hand schedule if complete task/resource/deadline checks pass; not asserted as executor truth',
            'manual_timing':'Delivery91+w /231+w;return111+w/251+w;landing112+w/252+w;READY113+w/253+w; task starts10+w/150+w,37s slack',
            'energy':'50% minus two .8999859pp horizontal drains, unchanged path and no charging; same old synthetic meter, not realWh'},
        'design_policy':'Freeze before local trials. No search step, detection threshold or route tuning from validation outcomes.'}
