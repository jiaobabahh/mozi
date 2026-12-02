"""Eight explicit offline controls on one source-bound synthetic execution clock.

No strategy search, runtime endpoint, legacy format mutation or PASS transfer.
All groups use the same opt-in percentage-point energy model and inventory.
"""
import bisect
import copy
from fractions import Fraction
import math
import time

from algorithms.trajectory_conflicts import digest, finite, Sample, to_enu
from algorithms.predeparture_delay import _comparison
from algorithms import preflight_speed as source
from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p1 as p1
from backend import vertical_fixed_plan as vertical
from backend import vertical_energy as energy
from backend.combined_deconfliction import _source

VERSION = 'unified-deconfliction-study-v1'
FORMAT = 'mozi-unified-controls-v1'
ORDER = ['VERTICAL_GEOMETRY', 'HORIZONTAL_SPEED', 'PREFLIGHT_WAIT']
METHODS = {
    'BASELINE': (), 'STAGGER_ONLY': ('STAGGER',), 'SPEED_ONLY': ('SPEED',),
    'VERTICAL_ONLY': ('VERTICAL',), 'STAGGER_SPEED': ('STAGGER', 'SPEED'),
    'STAGGER_VERTICAL': ('STAGGER', 'VERTICAL'),
    'SPEED_VERTICAL': ('SPEED', 'VERTICAL'),
    'COMBINED_ALL': ('STAGGER', 'SPEED', 'VERTICAL'),
}
SCOPE = 'DECLARED_SYNTHETIC_FIXED_PLAN_ONLY_NOT_REAL_UAV_FEASIBILITY_OR_FLIGHT_SAFETY'
require = p0._require
F = lambda value: Fraction(str(value))


def fingerprint(request):
    return digest({k: v for k, v in request.items() if k != 'payload_fingerprint'})


def _controls(request, original, tasks, supplied):
    fields = {'format', 'version', 'parent_input_fingerprint', 'energy_model', 'source_ids',
              'task_map', 'transfer_scope', 'authorization_reference', 'composition_order',
              'already_applied_components', 'payload_fingerprint'}
    require(isinstance(request, dict) and set(request) == fields and
            request['format'] == FORMAT and request['version'] == VERSION,
            'UNSUPPORTED_PROTOCOL', 'Explicit unified synthetic research protocol required')
    require(request['payload_fingerprint'] == fingerprint(request) and
            request['parent_input_fingerprint'] == digest(original),
            'INPUT_BINDING_MISMATCH', 'Plan, source geometry, inventory, limits or request changed')
    require(request['composition_order'] == ORDER, 'UNSUPPORTED_COMPOSITION_ORDER',
            'Only geometry, horizontal-speed duration, then authorized preflight wait is implemented')
    require(request['already_applied_components'] == [], 'DUPLICATE_CONTROL',
            'Only a frozen unmodified original may be transformed; never compose an adjusted result')
    require(request['transfer_scope'] == 'EXPLICIT_SYNTHETIC_CONTROL_PARAMETER_TRANSFER_ONLY' and
            isinstance(request['authorization_reference'], str) and request['authorization_reference'],
            'TRANSFER_UNVERIFIED', 'Explicit new synthetic authorization required, no legacy PASS transfer')
    require(set(request['source_ids']) == {'STAGGER', 'SPEED'} and set(request['task_map']) == set(tasks) and
            len(set(request['task_map'].values())) == len(tasks),
            'INCOMPLETE_TASK_MAPPING', 'One-to-one manifest for every fixed task required')
    waits = {}; scales = {}; proofs = []
    for kind in ('STAGGER', 'SPEED'):
        _, _, old_tasks, params, proof = _source(request['source_ids'][kind], supplied, kind)
        for tid, task in tasks.items():
            old_id = request['task_map'][tid]
            require(old_id in old_tasks and task['drone_id'] == old_tasks[old_id]['drone_id'] and
                    (task['predecessor_id'] is None) == (old_tasks[old_id]['predecessor_id'] is None),
                    'CONTROL_OWNERSHIP', 'Explicit target/source drone and task-chain position must agree')
            (waits if kind == 'STAGGER' else scales)[tid] = params[old_id]
        proofs.append({**proof, 'target_input_fingerprint': digest(original),
                       'target_task_map': copy.deepcopy(request['task_map']),
                       'meaning': 'Only archived control values transfer to explicitly authored synthetic target IDs'})
    require(all(finite(v) and v in (0, 2) for v in waits.values()) and
            all(finite(v) and v in (1, .8) for v in scales.values()),
            'CONTROL_RANGE_UNSUPPORTED', 'This comparison uses only validated archived 2s and 0.8 controls')
    return waits, scales, proofs


class UnifiedMotion(vertical.VerticalMotion):
    """Compose once, retaining every geometry node and certified horizontal meter.

    A slowdown changes ONLY HORIZONTAL/LAYER_CRUISE durations. Explicit vertical
    rates and service durations stay fixed. Wait extends the existing certified
    pre-pickup WAIT edge; release time, successors and charge windows stay fixed.
    """
    def __init__(self, p, tasks, drones, sp, missions, model, cfg, prior, methods, waits, scales):
        super().__init__(p, tasks, drones, sp, missions, model, cfg, prior, 'VERTICAL' in methods)
        self.controls = {}
        for tid, task in sorted(tasks.items()):
            wait = waits[tid] if 'STAGGER' in methods else 0
            scale = scales[tid] if 'SPEED' in methods else 1
            rows = self.rows[tid]; edges = self.evidence[tid]['phase_segments']
            old_times = [F(n['time']) for n in rows]; new_times = [old_times[0]]
            start = F(self.ms[tid]['task_start']); wait_inserted = not wait
            for a, b, edge in zip(old_times, old_times[1:], edges):
                dt = (b - a) / (F(scale) if edge['kind'] in ('HORIZONTAL', 'LAYER_CRUISE') else 1)
                if b == start and wait:
                    require(edge['kind'] == 'WAIT' and edge['start_position'] == edge['end_position'],
                            'WAIT_POSITION_UNVERIFIED', 'Pre-pickup stationary waiting evidence required')
                    dt += F(wait); wait_inserted = True
                require(dt > 0, 'MOTION_TIME_UNVERIFIED', 'No duplicate/reversed motion nodes')
                new_times.append(new_times[-1] + dt)
            require(wait_inserted, 'UNSUPPORTED_WAIT_ANCHOR', 'No invented waiting point for a successor')

            def clock(at):
                at = F(at); i = bisect.bisect_right(old_times, at) - 1
                if i < 0: return float(at)  # successor pickup precedes its first airborne node
                if i == len(old_times)-1: return float(new_times[i] + at-old_times[i])
                return float(new_times[i] + (at-old_times[i])*(new_times[i+1]-new_times[i])/(old_times[i+1]-old_times[i]))

            # progress is intentionally NOT reconstructed from the slower clock:
            # same path retains the same old horizontal-distance accounting.
            old_ms = copy.deepcopy(self.ms[tid])
            self.ms[tid] = {key: clock(at) for key, at in old_ms.items()}
            for row, at in zip(rows, new_times): row['time'] = float(at)
            for i, edge in enumerate(edges):
                edge['start'] = float(new_times[i]); edge['end'] = float(new_times[i+1])
            self.times[tid] = [n['time'] for n in rows]
            for item in self.evidence[tid]['node_mapping']:
                item['candidate_time'] = clock(item['candidate_time'])
            self.lines[tid]['points'] = rows; self.lines[tid]['phase_segments'] = edges
            self.controls[tid] = {'wait_seconds': wait, 'horizontal_speed_scale': scale,
                                  'original_milestones': old_ms, 'executed_milestones': self.ms[tid]}


def _metrics(value, motion, p, resources, baseline):
    cf = value.get('conflict_analysis'); full = value['coverage_status'] == 'FULL'
    tasks = {t['id']: t for t in p['tasks']}; order_rows = value.get('order_results', [])
    ms = value.get('milestones', {}); actual = {}
    for event in value.get('events', []):
        actual.setdefault(event.get('task_id'), {})[event['kind']] = event['time']
    completed = {e['task_id'] for e in value.get('events', []) if e['kind'] == 'TURNAROUND_COMPLETE'}
    transitions = [e for ev in motion.evidence.values() for e in ev['phase_segments'] if e['kind'] in ('CLIMB', 'DESCENT')]
    usage = {}; claims = resources['stations'][0]['action_claims']
    # Actual acquired intervals only, not rejected planned reservations.
    end = value.get('simulation_time')
    for booking in value.get('executed_reservations', []):
        dt = max(0, min(end, booking['end']) - booking['start']) if end is not None else 0
        for claim in claims[booking['action']]:
            key = claim['pool_id']; usage[key] = usage.get(key, 0) + dt*claim['units']
    timings = []
    for tid, task in sorted(tasks.items()):
        marks = ms.get(tid); old = baseline.get('milestones', {}).get(tid) if baseline else None
        timings.append({'task_id': tid, 'drone_id': task['drone_id'], 'order_id': task['order_id'],
            'milestones': marks, 'actual_events': actual.get(tid, {}),
            'delta_seconds': {k: marks[k]-old[k] for k in old} if marks and old else None,
            'fixed_successor': task['predecessor_id'] is not None, 'locked_charge': task['charge']})
    return {'completed_tasks': len(completed), 'uncompleted_tasks': len(tasks)-len(completed),
        'task_denominator': len(tasks), 'order_denominator': len(p['orders']),
        'on_time_orders': sum(o['state']=='DELIVERED' and not o['late_delivered'] for o in order_rows) if order_rows else None,
        'delivered_orders': sum(o['state']=='DELIVERED' for o in order_rows) if order_rows else None,
        'conflicts': len(cf['events']) if cf else None,
        'conflict_pair_seconds': sum(e['end']-e['start'] for e in cf['events']) if cf else None,
        'unknown_pair_seconds': cf['stats']['unknown_pair_seconds'] if cf else None,
        'pairs': cf['stats']['candidate_pairs'] if cf else None,
        'coverage': value['coverage_status'], 'known_minima': value.get('known_minima'),
        'declared_extra_wait_seconds': sum(c['wait_seconds'] for c in motion.controls.values()),
        'planned_flight_seconds': sum(e['end']-e['start'] for ev in motion.evidence.values() for e in ev['phase_segments']
                                      if e['kind'] in ('HORIZONTAL','LAYER_CRUISE','CLIMB','DESCENT')),
        'height_conversions': len({e['transition_id'] for e in transitions}),
        'planned_vertical_distance_m': sum(abs(e['end_position'][2]-e['start_position'][2]) for e in transitions),
        'synthetic_energy_by_drone': value.get('synthetic_energy_accounting'), 'wh': None,
        'actual_resource_pool_unit_seconds_to_stop': usage, 'task_timing': timings,
        'total_delivery_delta_seconds': sum(x['delta_seconds']['delivered_at'] for x in timings) if full and baseline else None,
        'events': len(value.get('events', [])), 'points': sum(map(len, value.get('trajectories', {}).values())),
        'ledger_rows': len(value.get('resource_ledger', [])),
        'resource_ledger_complete': full and value.get('executed_resource_reference', {}).get('status') == 'PASS'
                                     and not value.get('unreleased_resources'),
        'planned_values_are_not_executed_when_partial': not full}


def study(original, request, sources, *, measurements=None):
    out = {'version': VERSION, 'scope': SCOPE, 'groups': {}, 'reasons': [], 'status': 'UNVERIFIED',
           'real_wh': None, 'full_delivery_runtime_resimulation': False}
    started = time.perf_counter()
    try:
        inp = energy.canonical_original(original); p,c,r = inp['plan'],inp['candidate'],inp['resources']; limit = inp['limits']
        require(set(limit)==set(p0.LIMITS) and all(finite(v) and 0<v<=p0.LIMITS[k] for k,v in limit.items()) and
                all(type(limit[k]) is int for k in ('max_events','max_output_points')),
                'INVALID_LIMITS', 'Original finite budgets, not expanded diagnostic limits')
        deadline = started + limit['wall_seconds']
        tasks = {t['id']:t for t in p['tasks']}
        waits,scales,proofs = _controls(request,inp,tasks,sources)
        params = energy.validate_model(request['energy_model'])
        vertical._validate_candidate(c,p,r,inp['source_bundle'],tasks)
        cfg,drones,orders,tasks,_,_,_ = p1._validate(p,vertical.validation_witness(p,r),r,limit,profile=vertical.PROFILE)
        source_times={}
        sp,missions,model,prior,elapsed = vertical._source_check(p,c,inp['source_bundle'],cfg,tasks,deadline,source_times)
        if measurements is not None: measurements['input_source_seconds']=time.perf_counter()-started
        out.update(study_id=digest({'version':VERSION,'input':inp,'request':request}),
            input_fingerprint=digest(inp), request_fingerprint=fingerprint(request),
            plan_fingerprint=digest(p), resource_fingerprint=digest(r), assignment_fingerprint=p['assignment_fingerprint'],
            trajectory_fingerprint=p['trajectory_fingerprint'], energy_model_parameters=params,
            energy_model_fingerprint=digest(params), control_provenance=proofs, composition_order=ORDER, limits=limit)
        baseline=None
        for name,methods in METHODS.items():
            timing={}; start=time.perf_counter(); group_deadline=start+limit['wall_seconds']
            row={'classification':'UNVERIFIED','execution_status':'UNVERIFIED','execution':None,
                 'comparison':None,'metrics':None,'reasons':[],
                 'input_fingerprint':digest(inp),'energy_model_fingerprint':digest(params),
                 'candidate_fingerprint':digest({'input':digest(inp),'request':fingerprint(request),'method':name})}
            out['groups'][name]=row
            value=None; motion=None
            try:
                motion=UnifiedMotion(p,tasks,drones,sp,missions,model,cfg,prior,methods,waits,scales)
                motion.energy_model=energy.FleetEnergy(motion,params)
                timing['motion_seconds']=time.perf_counter()-start
                value=p1._execute(p,drones,orders,tasks,r,{tid:0 for tid in tasks},
                    {tid:copy.deepcopy(t['charge']) for tid,t in tasks.items()},cfg,limit,group_deadline,
                    scope=SCOPE,measurements=timing,research_motion=motion)
                full=value.get('conflict_analysis') is not None
                value['engine_status']=value['execution_status']
                value['coverage_status']='FULL' if full else 'PARTIAL' if value['events'] else 'NOT_EXECUTED'
                value['execution_status']='EXECUTION_COMPLETE' if full else value['engine_status']
                # Label uses only this already validated, explicit synthetic meter.
                energy.EnergyContext(digest(inp),params,fingerprint(request)).label(value,motion,tasks)
                value['motion_evidence']=motion.evidence; value['applied_controls']=motion.controls
                value['height_constraints']='PASS' if all(e['height_certificate']['status']=='PASS' for e in motion.evidence.values()) else 'UNVERIFIED'
                checks=[e for e in value['events'] if e['kind']=='RESEARCH_MOTION']
                mismatches=[e['id'] for e in checks if math.dist(to_enu(e['observed_position'],cfg),to_enu(e['motion_evidence']['expected_position'],cfg))>1e-5]
                value['node_check']={'observed':len(checks),'expected':sum(len(v) for v in motion.rows.values()),'mismatches':mismatches}
                value['known_minima']=None
                row['execution']=value; row['execution_status']=value['execution_status']
                if full:
                    at=time.perf_counter()
                    tracks={did:[Sample(v['time'],i+1,tuple(v['position']),'P0_KINEMATIC_CONTINUOUS','SYNTHETIC_REPLAY',
                        battery_percent=v['battery_percent']) for i,v in enumerate(rows)] for did,rows in value['trajectories'].items()}
                    value['known_minima']=source.known_minima(tracks,cfg,0,p['window']['end'],group_deadline)
                    timing['minima_seconds']=time.perf_counter()-at
                failures=[x['code'] for x in value['reasons'] if value['engine_status']=='FAILED']
                if full and value['conflict_analysis']['events']: failures.append('PROXIMITY')
                if mismatches or (full and len(checks)!=sum(len(v) for v in motion.rows.values())): failures.append('MOTION_NODE_MISMATCH')
                comparison=_comparison(baseline['conflict_analysis'],value['conflict_analysis']) if full and baseline and baseline.get('conflict_analysis') else None
                if comparison and comparison['new_event_count']: failures.append('NEW_PROXIMITY')
                if comparison and comparison['unknown_pair_seconds_change']>0: failures.append('UNKNOWN_INCREASE')
                status='ABORTED' if value['engine_status']=='ABORTED' or time.perf_counter()>group_deadline else 'INFEASIBLE' if failures else \
                    'FEASIBLE' if full and value['height_constraints']=='PASS' and value['complete_energy_status']=='PASS' and value['declared_model_constraints_satisfied'] else 'UNVERIFIED'
                if name=='BASELINE': baseline=value
                elif status=='FEASIBLE' and (not baseline or baseline['coverage_status']!='FULL'): status='UNVERIFIED'
                row.update(classification=status,execution_status=value['execution_status'],execution=value,
                    comparison=comparison,reasons=copy.deepcopy(value['reasons'])+[{'code':v} for v in sorted(set(failures))],
                    metrics=_metrics(value,motion,p,r,baseline))
            except (p0.Rejection,source.EvidenceError) as exc:
                row['classification']='ABORTED' if exc.status=='ABORTED' or exc.code in ('WALL_BUDGET','POINT_BUDGET') else 'UNSUPPORTED' if exc.code.startswith('UNSUPPORTED') else 'UNVERIFIED'
                row['reasons'].append({'code':exc.code,'message':str(exc)})
                if value is not None:
                    row['execution']=value
                    row['execution_status']='ABORTED' if row['classification']=='ABORTED' else value['execution_status']
                    row['metrics']=_metrics(value,motion,p,r,baseline)
            except (KeyError,TypeError,ValueError,AttributeError,IndexError,OverflowError) as exc:
                row['reasons'].append({'code':'GROUP_INPUT_SCHEMA','message':str(exc)})
            if time.perf_counter()>group_deadline:
                row['classification']='ABORTED';row['execution_status']='ABORTED'
                row['reasons'].append({'code':'GROUP_WALL_BUDGET','message':'Full group including labels/metrics exceeded original30s bound'})
            row['result_fingerprint']=digest({k:v for k,v in row.items() if k!='result_fingerprint'})
            timing['total_seconds']=time.perf_counter()-start
            if measurements is not None: measurements[name]=timing
        out['status']='EVALUATED'
    except (p0.Rejection,source.EvidenceError) as exc:
        out['status']='ABORTED' if exc.status=='ABORTED' or exc.code in ('WALL_BUDGET','POINT_BUDGET') else 'UNSUPPORTED' if exc.code.startswith('UNSUPPORTED') else 'UNVERIFIED'
        out['reasons'].append({'code':exc.code,'message':str(exc)})
    except (KeyError,TypeError,ValueError,AttributeError,IndexError,OverflowError) as exc:
        out['reasons'].append({'code':'INPUT_SCHEMA','message':str(exc)})
    if not out['groups']:
        out['groups']={k:{'classification':out['status'],'execution_status':'UNVERIFIED','execution':None,
                          'metrics':None,'comparison':None,'reasons':copy.deepcopy(out['reasons'])} for k in METHODS}
    out['result_fingerprint']=digest(out)
    if measurements is not None: measurements['total_seconds']=time.perf_counter()-started
    return out
