"""Independent hand-timed synthetic cases; never adapts real history or P3."""
import copy
import math
from algorithms.preflight_speed import FORMAT, bindings, canonical
from algorithms.trajectory_conflicts import Config, digest
from experiments.conflict_quality import geographic

CONFIG = Config(0, 0, 10, 5, 5, 200)


def bind(plan):
    plan['assignment_fingerprint'], plan['trajectory_fingerprint'] = bindings(plan)
    return plan


def candidates(plan, factors=(1., .9, .8, .7)):
    return [{'id': f'A-{f}', 'parent_plan_fingerprint': digest(canonical(plan)),
             'scales_by_drone': {m['drone_id']: f if m['drone_id'] == 'A' else 1. for m in plan['missions']}}
            for f in factors]


def fixture(name='crossing', fleet_size=2):
    n = 20 if name == 'twenty' else 5 if name == 'five' else 3 if name == 'third_party' else fleet_size
    plan = {'format': FORMAT, 'source_kind': 'SYNTHETIC_TEST', 'coordinate_system': 'WGS84_DEGREES_ELLIPSOID_METERS',
            'assumption_reference': 'Task32 hand-authored linear ENU paths and stationary service model, not real hardware',
            'scenario_id': 'speed-'+name, 'seed': 42, 'window': {'start': 0, 'end': 150,'unit':'simulation_seconds'}, 'missions': [], 'manifest_complete': True}
    step = 4 if name == 'expanded_gap' else 2
    for i in range(n):
        did = chr(65+i)
        home, drop = ((-100, 0, 100), (100, 0, 100)) if i == 0 else ((0, -100, 100), (0, 100, 100)) if i == 1 else ((i*500, 1000, 100), (i*500+200, 1000, 100))
        if i == 2 and name == 'third_party':
            home, drop = (-125, 8, 100), (75, 8, 100)
        wait = 15 if name == 'already_staggered' and i == 1 else 10
        # Hand clock: wait10, pickup30, takeoff1, flight20, service30,
        # return20, landing1, turnaround1. air41, delivery91, return111, ready113.
        parts = [('WAIT', wait, home, home), ('PICKUP_SERVICE', 30, home, home), ('TAKEOFF', 1, home, home),
                 ('FLIGHT', 20, home, drop), ('DELIVERY_SERVICE', 30, drop, drop), ('FLIGHT', 20, drop, home),
                 ('LANDING', 1, home, home), ('TURNAROUND', 1, home, home)]
        labels = ('start', 'pickup_start', 'pickup_complete', 'airborne', 'dropoff_arrival', 'delivered_at',
                  'station_arrival', 'landing_complete', 'ready_at')
        nodes = []; segments = []; marks = {}; clock = 0
        def node(t, xyz):
            value = {'id': f'{did}-N{len(nodes):03}', 'time': t, 'position': list(geographic(*xyz)),
                     'continuity_known': True, 'incoming_break': False, 'faulted': False}
            nodes.append(value)
            return value['id']
        last = node(0, home); marks['start'] = last
        for j, (kind, duration, a, b) in enumerate(parts):
            first = last
            for offset in [*range(step, duration, step), duration]:
                xyz = tuple(x+(y-x)*offset/duration for x, y in zip(a, b))
                last = node(clock+offset, xyz)
            clock += duration; marks[labels[j+1]] = last
            segments.append({'kind': kind, 'from': first, 'to': last,
                             'continuity': 'EXPLICIT_LINEAR' if kind == 'FLIGHT' else 'EXPLICIT_STATIONARY'})
        mission = {'drone_id': did, 'task_id': 'T-'+did, 'order_id': 'O-'+did, 'attempt_id': 'ATT-'+did,
                   'base_speed_mps': 10., 'release_at': 0, 'deadline_at': 140,
                   'nodes': nodes, 'segments': segments, 'milestones': marks, 'dependent_tasks': [],
                   'terminal_hold': {'position': copy.deepcopy(nodes[-1]['position']), 'until': 150,
                                     'evidence_reference': 'Explicit synthetic stationary terminal berth until end'}}
        plan['missions'].append(mission)
    a = plan['missions'][0]
    if name == 'deadline':
        a['deadline_at'] = 94
    elif name == 'dependency':
        a['dependent_tasks'] = [{'task_id': 'T-A2', 'fixed_start_at': 120}]
    elif name == 'missing_dependency':
        a['dependent_tasks'] = [{'task_id': 'T-A2', 'fixed_start_at': None}]
    elif name == 'gap':
        a['nodes'] = [node for node in a['nodes'] if node['time'] not in (45, 47)]
    elif name in ('break', 'fault'):
        next(v for v in a['nodes'] if v['time'] == 45)['incoming_break' if name == 'break' else 'faulted'] = True
    elif name == 'window':
        plan['window']['end'] = 118
        for m in plan['missions']:
            m['terminal_hold']['until'] = 118
    bind(plan)
    factors = (.9,) if name == 'remaining' else (.7,) if name=='expanded_gap' else (.8,) if name not in ('crossing','five','twenty') else (1., .9, .8, .7)
    return plan, candidates(plan, factors), CONFIG


NAMES = ('crossing', 'already_staggered', 'third_party', 'remaining', 'deadline', 'dependency',
         'missing_dependency', 'expanded_gap', 'gap', 'break', 'fault', 'window', 'five', 'twenty')

TRUTH = {
    'formula': 'A outbound=(-100+10*f*u,0), B=(0,-100+10*u), u=t-41. Minimum separation=100*(1-f)/sqrt(1+f*f).',
    'baseline_crossings': [51, 101], 'baseline_event_count': 2,
    'outbound_min_at_f08': 20/math.sqrt(1.64), 'outbound_min_at_f09': 10/math.sqrt(1.81),
    'f08_milestones': {'airborne': 41, 'dropoff_arrival': 66, 'delivered_at': 96,
                       'station_arrival': 121, 'landing_complete': 122, 'ready_at': 123},
    'third_party': 'C=(-125+10*u,8) meets slowed A horizontally at u12.5/t53.5, separation8m. Baseline A/C separation sqrt(25^2+8^2)>10m.',
    'provenance': 'Manual analytic linear geometry and action-duration sum; not generated by speed retiming or conflict detector'}
