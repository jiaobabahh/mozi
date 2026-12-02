"""P3: at most 20 synthetic UAVs / 40 fixed tasks, using the P1/P2 executor."""
from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p1 as p1
from backend import fixed_plan_replay_p2 as p2

VERSION='fixed-plan-replay-p3-v1'
FORMAT='mozi-fixed-plan-p3-v1'
CANDIDATE_FORMAT='mozi-fixed-plan-candidate-p3-v1'
PROFILE={'formats':(VERSION,FORMAT,CANDIDATE_FORMAT),'min_drones':2,'max_drones':20,'check_deadline_after_execute':True,
    'version_error':'Explicit P3 version required','fleet_error':'P3 requires 2-20 drones and at most forty tasks',
    'task_error':'P3 requires one or two tasks per drone and one order per task'}


def evaluate_fixed_plan(plan,candidate,resource_model,limits=None,*,measurements=None):
    if isinstance(plan,dict) and plan.get('format') in (p0.PLAN_FORMAT,p1.FORMAT,p2.FORMAT):
        return p2.evaluate_fixed_plan(plan,candidate,resource_model,limits,measurements=measurements)
    return p2._evaluate(plan,candidate,resource_model,limits,measurements=measurements,
        profile=PROFILE,version=VERSION,tag='synthetic_p3_execution',
        scope='EXPLICIT_SYNTHETIC_P3_ONLY_NOT_REAL_HISTORY_FEASIBILITY_OR_FLIGHT_SAFETY')
