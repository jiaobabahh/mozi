"""Independent arithmetic for P1 synthetic chains; never executes a plan."""
import copy

from backend.fixed_plan_replay_p1 import VERSION, FORMAT, CANDIDATE_FORMAT, POLICY
from experiments.fixed_plan_p0_fixtures import fixture as p0_fixture, bind


def fixture(name='chain'):
    plan,candidate,resources,_=p0_fixture('delay_two')
    plan.update(format=FORMAT,execution_version=VERSION,scenario_id='p1-'+name,scenario_version='synthetic-p1-v1',
        model_assumption_reference='task28-independent-synthetic-time-and-energy-table')
    if name in ('fixed_too_early','explicit_successor'):
        # Two candidate versions of the SAME frozen scenario, not different
        # baselines disguised as candidate propagation.
        plan['scenario_id']='p1-boundary-frozen'
    plan['window']['end']=resources['window']['end']=280
    for task in plan['tasks']:task['predecessor_id']=None
    def second(did,start):
        first=next(t for t in plan['tasks'] if t['drone_id']==did)
        task=copy.deepcopy(first);task.update(id='T'+did+'2',order_id='O'+did+'2',attempt_id='ATT'+did+'2',
            task_start=start,predecessor_id=first['id'],successors=[])
        first['successors']=[task['id']];plan['tasks'].append(task)
        order=copy.deepcopy(next(o for o in plan['orders'] if o['id']==first['order_id']))
        order.update(id=task['order_id'],deadline_at=270);plan['orders'].append(order)
        plan['task_order'][did].append(task['id'])
        return task,order
    a2,oa2=second('A',130)
    candidate.update(format=CANDIDATE_FORMAT,execution_version=VERSION,candidate_id=name,timing_policy=POLICY)
    candidate['wait_seconds_by_task']={'TA':2,'TB':0,'TA2':0}
    expected={'status':'COMPLETE','baseline_events':2,'candidate_events':0,'unknown_pair_seconds':0,
        'A1_departure_percent':50,'A1_return_percent':49.4,'A2_departure_percent':49.4,'A2_return_percent':48.8,
        'A2_start':130,'A2_delivery':211,'A2_return':231,'A2_landed':232,'A2_ready':233,
        'order_count':3,'on_time_before':3,'on_time_after':3,
        'manual_basis':'400m/mission * 1.5pp/km = 0.6pp each. A 50->49.4->48.8; no reset. '
            'Task start+30 pickup+1 takeoff+20 outward+30 delivery = start+81 delivered; '
            '+20 return+1 landing+1 turnaround = start+103 ready. A1 baseline ready113, delay2 ready115. '
            'A2 fixed130 has 15s slack after delayed A1. B has no second task.'}
    if name in ('fixed_too_early','explicit_successor','new_second_conflict','half_open','landing_not_clear'):
        a2['task_start']=113
        expected.update(A2_start=113,A2_delivery=194,A2_return=214,A2_landed=215,A2_ready=216)
    if name=='fixed_too_early':
        expected.update(status='FAILED',reason='DEPENDENCY_NOT_READY')
    elif name in ('explicit_successor','new_second_conflict'):
        candidate['wait_seconds_by_task']['TA2']=2
        expected.update(A2_start=115,A2_delivery=196,A2_return=216,A2_landed=217,A2_ready=218)
        if name=='new_second_conflict':
            second('B',115);candidate['wait_seconds_by_task']['TB2']=0
            expected.update(candidate_events=2,order_count=4,on_time_before=4,on_time_after=4)
    elif name=='half_open':
        candidate['wait_seconds_by_task']['TA']=0
        expected.update(candidate_events=2)
    elif name=='landing_not_clear':
        a2['task_start']=111;candidate['wait_seconds_by_task']['TA']=0
        expected.update(status='FAILED',reason='DEPENDENCY_NOT_READY')
    elif name=='second_low_battery':
        plan['drones'][0]['battery_percent']=26.1
        expected.update(status='FAILED',reason='ENERGY_RESERVE_BREACH')
    elif name in ('charging','charge_contention','charge_too_early','bad_charge_duration'):
        plan['window']['end']=resources['window']['end']=650
        plan['drones'][0]['battery_percent']=26.1
        a2['charge']={'start':113,'seconds':372.5};a2['task_start']=485.5;oa2['deadline_at']=640
        expected.update(A1_departure_percent=26.1,A1_return_percent=25.5,A2_departure_percent=100,
            A2_return_percent=99.4,A2_start=487.5,A2_delivery=568.5,A2_return=588.5,A2_landed=589.5,A2_ready=590.5)
        candidate['wait_seconds_by_task']['TA2']=2
        if name=='charge_contention':
            resources['stations'][0]['pools']['C']=1
            candidate['wait_seconds_by_task']['TA']=candidate['wait_seconds_by_task']['TA2']=0
            plan['drones'][1]['battery_percent']=25.5
            tb=next(t for t in plan['tasks'] if t['id']=='TB')
            tb.update(task_start=485.5,charge={'start':113,'seconds':372.5})
            next(o for o in plan['orders'] if o['id']=='OB')['deadline_at']=640
            expected.update(status='FAILED',reason='CAPACITY_OR_MUTEX')
        elif name=='charge_too_early':expected.update(status='FAILED',reason='CHARGING_DEPENDENCY_NOT_READY')
        elif name=='bad_charge_duration':
            a2['charge']['seconds']=372
            expected.update(status='FAILED',reason='CHARGING_MODEL_BREACH')
    elif name=='order_unreleased':
        oa2['release_at']=140;expected.update(status='FAILED',reason='ORDER_NOT_RELEASED')
    elif name=='second_late':
        oa2['deadline_at']=212;candidate['wait_seconds_by_task']['TA2']=2
        expected.update(status='FAILED',reason='DEADLINE_MISSED',on_time_after=2,on_time_before=3,
            A2_start=132,A2_delivery=213,A2_return=233,A2_landed=234,A2_ready=235)
    elif name=='missing_successor':
        plan['tasks'].remove(a2)
        expected.update(status='UNVERIFIED',reason='INCOMPLETE_TASK_CHAIN')
    elif name=='bad_predecessor':
        a2['predecessor_id']='TB';expected.update(status='UNVERIFIED',reason='INVALID_TASK_DEPENDENCY')
    elif name=='cycle':
        plan['tasks'][0]['predecessor_id']='TA2';expected.update(status='UNVERIFIED',reason='INVALID_TASK_DEPENDENCY')
    elif name!='chain':raise ValueError(name)
    candidate['charge_windows_by_task']={t['id']:copy.deepcopy(t['charge']) for t in plan['tasks']}
    if name in ('charging','bad_charge_duration'):
        candidate['charge_windows_by_task']['TA2']['start']=115
    candidate['change_reasons_by_task']={t['id']:('Explicitly declared successor delay, not executor propagation' if t['id']=='TA2' and candidate['wait_seconds_by_task'].get(t['id']) else
        'Declared primary delay' if candidate['wait_seconds_by_task'].get(t['id']) else 'UNCHANGED') for t in plan['tasks']}
    if name=='missing_successor':
        # Keep the complete chain/order manifests: missing task must never be silently dropped.
        candidate['wait_seconds_by_task'].pop('TA2')
    return (*bind(plan,candidate,resources),expected)


NAMES=('chain','fixed_too_early','explicit_successor','landing_not_clear','second_low_battery','charging',
       'charge_contention','charge_too_early','bad_charge_duration','order_unreleased','second_late',
       'new_second_conflict','half_open','missing_successor','bad_predecessor','cycle')
