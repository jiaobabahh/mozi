"""Synthetic, read-only preflight speed retiming. Never executes a delivery plan.

Spatial nodes are immutable evidence. Only certified flight-edge durations change;
stationary service/actions keep their durations. No P3 rebinding or runtime API.
"""
import copy
from dataclasses import asdict
from fractions import Fraction
import itertools
import math
import time

from algorithms.city_delivery import DRAIN_PER_KM, SERVICE_SECONDS
from algorithms.trajectory_conflicts import (Config, Sample, detect, digest, finite,
    to_enu, _validate_config, _prepare, _track, _at)
from algorithms.predeparture_delay import _comparison

VERSION = 'preflight-speed-offline-v1'
FORMAT = 'mozi-speed-study-v1'
KINDS = ('WAIT', 'PICKUP_SERVICE', 'TAKEOFF', 'FLIGHT', 'DELIVERY_SERVICE',
         'FLIGHT', 'LANDING', 'TURNAROUND')
MILESTONES = ('start', 'pickup_start', 'pickup_complete', 'airborne', 'dropoff_arrival',
              'delivered_at', 'station_arrival', 'landing_complete', 'ready_at')
MAX_POINTS = 10000


class EvidenceError(ValueError):
    def __init__(self, code, message, status='UNVERIFIED'):
        super().__init__(message)
        self.code, self.status = code, status


def require(ok, code, message, status='UNVERIFIED'):
    if not ok:
        raise EvidenceError(code, message, status)


def canonical(plan):
    result = copy.deepcopy(plan)
    if isinstance(result, dict) and isinstance(result.get('missions'), list):
        result['missions'].sort(key=lambda m: m['drone_id'])
    return result


def bindings(plan):
    """Public fingerprint definition; never silently repairs supplied bindings."""
    missions = sorted(plan['missions'], key=lambda m: m['drone_id'])
    return (digest([{k: m[k] for k in ('drone_id', 'task_id', 'order_id', 'attempt_id')} for m in missions]),
            digest([{k: m[k] for k in ('drone_id', 'nodes', 'segments', 'milestones')} for m in missions]))


def _validate(plan, config):
    require(set(plan) == {'format','source_kind','coordinate_system','assumption_reference','scenario_id','seed',
                         'window','missions','manifest_complete','assignment_fingerprint','trajectory_fingerprint'} and
            plan['manifest_complete'] is True,
            'MODEL_UNSUPPORTED', 'Exact complete research manifest required; no ignored tasks or inputs')
    require(plan['format'] == FORMAT and plan['source_kind'] == 'SYNTHETIC_TEST' and
            plan['coordinate_system'] == 'WGS84_DEGREES_ELLIPSOID_METERS' and
            isinstance(plan['assumption_reference'],str) and bool(plan['assumption_reference']),
            'MODEL_UNSUPPORTED', 'Only explicit synthetic speed research evidence is supported')
    require(isinstance(plan['scenario_id'], str) and plan['scenario_id'] and type(plan['seed']) is int,
            'INPUT_SCHEMA', 'Scenario identity and seed required')
    start, end = plan['window']['start'], plan['window']['end']
    require(set(plan['window']) == {'start','end','unit'} and plan['window']['unit'] == 'simulation_seconds',
            'TIME_UNIT', 'Explicit simulation seconds required')
    require(finite(start) and finite(end) and 0 <= start < end and end-start <= 3600,
            'WINDOW', 'Bounded simulation-second window required')
    missions = plan['missions']
    require(isinstance(missions, list) and 2 <= len(missions) <= 20,
            'MODEL_UNSUPPORTED', 'Two through twenty isolated primary missions required')
    for key in ('drone_id', 'task_id', 'order_id', 'attempt_id'):
        ids = [m[key] for m in missions]
        require(all(isinstance(x, str) and x for x in ids) and len(set(ids)) == len(ids),
                'FIXED_ASSIGNMENT', 'Unique fixed identity required; multi-mission chains are unsupported')
    require(bindings(plan) == (plan['assignment_fingerprint'], plan['trajectory_fingerprint']),
            'BINDING_MISMATCH', 'Original assignment or trajectory fingerprint mismatch')
    require(sum(len(m['nodes']) for m in missions) <= MAX_POINTS, 'POINT_BUDGET', 'Input point budget')
    errors = []
    for m in missions:
        require(set(m) == {'drone_id','task_id','order_id','attempt_id','base_speed_mps','release_at','deadline_at',
                           'nodes','segments','milestones','dependent_tasks','terminal_hold'},
                'MODEL_UNSUPPORTED', 'Unknown task fields cannot be silently truncated')
        nodes = m['nodes']; segs = m['segments']; marks = m['milestones']
        require(isinstance(nodes, list) and len(nodes) >= 9 and len(segs) == 8,
                'INCOMPLETE_MISSION', 'Complete ordered actions and motion evidence required')
        require(finite(m['base_speed_mps']) and 0 < m['base_speed_mps'] <= config.max_speed_mps,
                'SPEED', 'Finite model speed required')
        require(finite(m['release_at']) and finite(m['deadline_at']) and start <= m['release_at'] <= m['deadline_at'],
                'ORDER_TIME', 'Explicit simulation release and deadline required')
        require(len({n['id'] for n in nodes}) == len(nodes) and
                all(isinstance(n['id'], str) and n['id'] and finite(n['time']) and start <= n['time'] <= end for n in nodes),
                'INVALID_NODES', 'Unique node IDs, finite times within window required', 'TRAJECTORY_REJECTED')
        require(nodes[0]['time'] == start and all(a['time'] < b['time'] for a, b in zip(nodes, nodes[1:])),
                'INVALID_TIME_ORDER', 'No duplicate/reversed time coercion', 'TRAJECTORY_REJECTED')
        xyz = [to_enu(n['position'], config) for n in nodes]
        for n in nodes:
            require(set(n) == {'id','time','position','continuity_known','incoming_break','faulted'},
                    'MODEL_UNSUPPORTED', 'Unknown node states cannot be silently ignored')
            require(all(type(n[k]) is bool for k in ('continuity_known', 'incoming_break', 'faulted')),
                    'CONTINUITY', 'Explicit boolean continuity evidence required')
        if any(not n['continuity_known'] or n['incoming_break'] or n['faulted'] for n in nodes):
            errors.append({'drone_id': m['drone_id'], 'code': 'BREAK_OR_FAULT', 'message': 'No retiming across discontinuities'})
        by = {n['id']: i for i, n in enumerate(nodes)}
        require(set(marks) == set(MILESTONES) and all(marks[k] in by for k in marks),
                'MILESTONES', 'Complete explicit milestone-node bindings required')
        require(by[marks['start']] == 0 and by[marks['ready_at']] == len(nodes)-1,
                'MILESTONES', 'Analysis starts at first node and mission ends at ready')
        for index, (seg, kind) in enumerate(zip(segs, KINDS)):
            require(set(seg) == {'kind','from','to','continuity'}, 'MODEL_UNSUPPORTED', 'Explicit action fields required')
            require(seg['kind'] == kind and seg['from'] == marks[MILESTONES[index]] and
                    seg['to'] == marks[MILESTONES[index+1]], 'ACTION_ORDER', 'Complete causal action partition required')
            a, b = by[seg['from']], by[seg['to']]
            require(a < b, 'ACTION_TIME', 'Actions require positive duration')
            require(seg['continuity'] == ('EXPLICIT_LINEAR' if kind == 'FLIGHT' else 'EXPLICIT_STATIONARY'),
                    'CONTINUITY', 'Cannot infer motion from unproven samples')
            if kind in ('PICKUP_SERVICE', 'DELIVERY_SERVICE'):
                require(math.isclose(nodes[b]['time']-nodes[a]['time'], SERVICE_SECONDS, abs_tol=1e-8),
                        'SERVICE_MODEL', 'Existing pickup/delivery model is 30 simulation seconds')
            for i in range(a, b):
                dt = nodes[i+1]['time']-nodes[i]['time']; distance = math.dist(xyz[i], xyz[i+1])
                if dt > config.max_gap_s:
                    errors.append({'drone_id': m['drone_id'], 'code': 'SAMPLING_GAP', 'message': 'Untrusted source gap'})
                if kind == 'FLIGHT':
                    require(distance > 1e-6 and math.isclose(distance/dt, m['base_speed_mps'], rel_tol=1e-5, abs_tol=1e-5),
                            'SPEED_TIME_MISMATCH', 'Every flight edge must match original ENU speed', 'TRAJECTORY_REJECTED')
                else:
                    require(nodes[i]['position'] == nodes[i+1]['position'], 'STATIONARY_MOTION',
                            'Service/ground action cannot hide flight or a pause', 'TRAJECTORY_REJECTED')
        require(m['release_at'] <= nodes[by[marks['pickup_start']]]['time'], 'ORDER_NOT_RELEASED',
                'Original task must respect release', 'TRAJECTORY_REJECTED')
        hold = m['terminal_hold']
        require(set(hold) == {'position','until','evidence_reference'} and hold['position'] == nodes[-1]['position'] and
                finite(hold['until']) and hold['until'] >= end and isinstance(hold['evidence_reference'],str) and
                bool(hold['evidence_reference']), 'HOLD_UNVERIFIED', 'Explicit stationary terminal coverage required')
        require(isinstance(m['dependent_tasks'], list), 'DEPENDENCY', 'Explicit downstream manifest required')
        for dep in m['dependent_tasks']:
            require(set(dep) == {'task_id','fixed_start_at'} and isinstance(dep['task_id'], str) and dep['task_id'] and
                    (dep['fixed_start_at'] is None or finite(dep['fixed_start_at'])), 'DEPENDENCY', 'Unknown is explicit null')
    return start, end, errors


def _retime(m, scale):
    nodes = m['nodes']; by = {n['id']: i for i, n in enumerate(nodes)}
    new_times = [nodes[0]['time']]; edges = []; cursor = Fraction(str(nodes[0]['time']))
    for seg in m['segments']:
        a, b = by[seg['from']], by[seg['to']]
        for i in range(a, b):
            duration = nodes[i+1]['time']-nodes[i]['time']
            # Exact decimal-rational accumulation prevents mathematically equal
            # checkpoints becoming 61 vs 60.99999999999998 in different tracks.
            # No time rounding, tolerance widening or unknown suppression.
            delta = Fraction(str(nodes[i+1]['time']))-Fraction(str(nodes[i]['time']))
            adjusted = delta/Fraction(str(scale)) if seg['kind']=='FLIGHT' else delta
            new_duration = float(adjusted); cursor += adjusted
            new_times.append(float(cursor))
            edges.append({'from': nodes[i]['id'], 'to': nodes[i+1]['id'], 'kind': seg['kind'],
                          'original_seconds': duration, 'candidate_seconds': new_duration,
                          'original_speed_mps': m['base_speed_mps'] if seg['kind']=='FLIGHT' else 0.,
                          'candidate_speed_mps': m['base_speed_mps']*scale if seg['kind']=='FLIGHT' else 0.})
    mapping = [{'node_id': n['id'], 'position': list(n['position']), 'original_time': n['time'],
                'candidate_time': t} for n, t in zip(nodes, new_times)]
    milestones = {k: {'node_id': nid, 'original_time': nodes[by[nid]]['time'],
                     'candidate_time': new_times[by[nid]], 'delta_seconds': new_times[by[nid]]-nodes[by[nid]]['time']}
                  for k, nid in m['milestones'].items()}
    return mapping, edges, milestones


def _tracks(missions, timelines, config, end):
    tracks = {}
    for m in missions:
        mapping = timelines[m['drone_id']]['node_mapping']; nodes = m['nodes']
        samples = [Sample(row['candidate_time'], i+1, tuple(row['position']), 'SYNTHETIC_SPEED_CONTINUOUS',
                          'PLANNED', order_id=m['order_id'], attempt_id=m['attempt_id'],
                          continuity_known=nodes[i]['continuity_known'], incoming_break=nodes[i]['incoming_break'],
                          faulted=nodes[i]['faulted']) for i, row in enumerate(mapping)]
        # Never invent postflight occupancy through a missing successor mission.
        future = [d['fixed_start_at'] for d in m['dependent_tasks'] if d['fixed_start_at'] is not None]
        until = min([end, *future]) if future else end
        if any(d['fixed_start_at'] is None for d in m['dependent_tasks']):
            until = mapping[-1]['candidate_time']  # Unknown successor: no invented terminal occupancy.
        last = samples[-1]
        while samples[-1].time < until:
            samples.append(Sample(min(until, samples[-1].time+config.max_gap_s/2), len(samples)+1,
                                  last.position, last.phase, last.run_state, order_id=m['order_id'], attempt_id=m['attempt_id']))
            require(sum(len(v) for v in tracks.values())+len(samples) <= MAX_POINTS,
                    'POINT_BUDGET', 'Derived point budget exceeded')
        tracks[m['drone_id']] = samples
    require(sum(map(len, tracks.values())) <= MAX_POINTS, 'POINT_BUDGET', 'Derived point budget exceeded')
    return tracks


def known_minima(tracks, config, start, end, deadline):
    """Supplementary exact linear-cell minima, using detector continuity rules.

    Each component minimum has its own pair/time. Unknown cells are excluded and
    explicitly labeled; this is not a reimplementation of conflict classification.
    """
    prepared = _prepare(tracks, config, ())
    index = {k: _track(v, k, (), config) for k, v in prepared.items()}
    best = {k: None for k in ('horizontal_m', 'vertical_m', 'distance_3d_m')}
    def observe(q, pair, at, component=None):
        values = {'horizontal_m': math.hypot(q[0], q[1]), 'vertical_m': abs(q[2]), 'distance_3d_m': math.sqrt(sum(v*v for v in q))}
        for key, value in values.items():
            if component is not None and key != component:
                continue
            item = {'value': value, 'pair': list(pair), 'time': at}
            if best[key] is None or (value, pair, at) < (best[key]['value'], tuple(best[key]['pair']), best[key]['time']):
                best[key] = item
    for pair in itertools.combinations(sorted(index), 2):
        require(time.perf_counter() <= deadline, 'WALL_BUDGET', 'Minima budget exceeded')
        a, b = (index[k] for k in pair)
        times = sorted({start, end, *[t for tr in (a, b) for t in tr['times'] if start <= t <= end]})
        for at in times:
            x, rx = _at(a, at); y, ry = _at(b, at)
            if not rx and not ry:
                observe(tuple(u-v for u, v in zip(x['xyz'], y['xyz'])), pair, at)
        for t0, t1 in zip(times, times[1:]):
            if t1-t0 <= config.time_tolerance_s:
                continue
            x, rx = _at(a, (t0+t1)/2); y, ry = _at(b, (t0+t1)/2)
            if rx or ry:
                continue
            def ends(p):
                left, right = p['left'], p['right']; dt = right['sample'].time-left['sample'].time
                return [tuple(u+(v-u)*(t-left['sample'].time)/dt for u, v in zip(left['xyz'], right['xyz'])) for t in (t0, t1)]
            x0, x1 = ends(x); y0, y1 = ends(y)
            q = tuple(u-v for u, v in zip(x0, y0)); v = tuple((b-a)-(d-c) for a, b, c, d in zip(x0, x1, y0, y1))
            for key, axes in (('horizontal_m', (0, 1)), ('vertical_m', (2,)), ('distance_3d_m', (0, 1, 2))):
                denom = sum(v[i]**2 for i in axes)
                f = max(0, min(1, -sum(q[i]*v[i] for i in axes)/denom)) if denom else 0
                observe(tuple(u+w*f for u, w in zip(q, v)), pair, t0+(t1-t0)*f, key)
    return {'scope': 'Known exact points and trusted continuous cells only; component minima may occur at different times', **best}


def study(plan, config: Config, candidates, *, factors=(0.7, 0.8, 0.9, 1.0), wall_seconds=30, measurements=None):
    """Explicit candidate vectors only; no Cartesian explosion or task execution.

    Stable result contains no wall-clock values. Timing uses an optional side
    channel. All non-modeled execution constraints remain UNVERIFIED.
    """
    _validate_config(config)
    if not factors or len(set(factors)) != len(factors) or any(not finite(f) or not .7 <= f <= 1 for f in factors):
        raise ValueError('Explicit unique slow-only factors within [0.7,1] required')
    if not finite(wall_seconds) or not 0 < wall_seconds <= 30 or not isinstance(candidates, (list, tuple)) or len(candidates) > 16:
        raise ValueError('Bounded 16-candidate/30-second research budget required')
    started = time.perf_counter(); deadline = started+wall_seconds
    out = {'schema_version': 1, 'strategy_version': VERSION, 'status': 'UNVERIFIED', 'reasons': [],
           'baseline': None, 'candidates': [], 'selected_candidate_id': None,
           'execution_verification': 'UNVERIFIED', 'full_delivery_resimulation': False,
           'unverified_constraints': ['station/pad capacity', 'charging', 'battery reserve', 'flight dynamics', 'full task-chain execution']}
    if measurements is not None:
        measurements['detection_seconds'] = 0.0; measurements['analyses'] = []
    try:
        p = canonical(plan); start, end, eligibility = _validate(p, config)
        identity = {'plan': p, 'detector': asdict(config), 'factors': sorted(factors),
                    'candidates': sorted(copy.deepcopy(candidates), key=lambda c: c['id']), 'version': VERSION, 'wall_seconds': wall_seconds}
        out.update(study_id=digest(identity), input_fingerprint=digest(p), config_fingerprint=digest(asdict(config)),
                   assignment_fingerprint=p['assignment_fingerprint'], trajectory_fingerprint=p['trajectory_fingerprint'],
                   source_kind=p['source_kind'], factors=sorted(factors), analysis_window=copy.deepcopy(p['window']))
        missions = p['missions']; ids = {m['drone_id'] for m in missions}
        require(len({c['id'] for c in candidates}) == len(candidates), 'CANDIDATE_ID', 'Duplicate candidate identity')
        def analyze(tracks):
            require(time.perf_counter() <= deadline, 'WALL_BUDGET', 'No analysis started after deadline')
            before = time.perf_counter(); result = detect(tracks, config, start=start, end=end, prefilter=False)
            seconds = time.perf_counter()-before
            if measurements is not None:
                measurements['detection_seconds'] += seconds; measurements['analyses'].append(seconds)
            require(time.perf_counter() <= deadline, 'WALL_BUDGET', 'Detector returned after cooperative budget')
            return result, known_minima(tracks, config, start, end, deadline)
        def timelines(scales):
            result = {}
            for m in missions:
                mapping, edges, marks = _retime(m, scales[m['drone_id']])
                result[m['drone_id']] = {'task_id': m['task_id'], 'order_id': m['order_id'], 'attempt_id': m['attempt_id'],
                                        'scale': scales[m['drone_id']], 'node_mapping': mapping, 'edge_evidence': edges, 'milestones': marks}
            return result
        base_lines = timelines({k: 1 for k in ids}); base_tracks = _tracks(missions, base_lines, config, end)
        base, minima = analyze(base_tracks)
        out['baseline'] = {'analysis': base, 'known_minima': minima, 'timelines': base_lines,
                           'tracks': {k: [asdict(s) for s in v] for k, v in base_tracks.items()}}
        seen_vectors = set()
        for c in sorted(candidates, key=lambda x: x['id']):
            row = {'id': c['id'], 'candidate_fingerprint': digest(c), 'status': 'UNVERIFIED', 'reasons': [], 'analysis': None}
            out['candidates'].append(row)
            try:
                require(set(c) == {'id','parent_plan_fingerprint','scales_by_drone'} and isinstance(c['id'], str) and
                        bool(c['id']) and c['parent_plan_fingerprint'] == digest(p),
                        'CANDIDATE_BINDING', 'Candidate is not bound to this exact frozen plan')
                scales = c['scales_by_drone']
                require(set(scales) == ids and all(finite(f) and f in factors for f in scales.values()),
                        'INVALID_SPEED_SCALE', 'Explicit full-fleet allowed coefficient vector required', 'TRAJECTORY_REJECTED')
                vector = digest(scales)
                require(vector not in seen_vectors, 'DUPLICATE_VECTOR', 'Repeated vector is not another experiment')
                seen_vectors.add(vector)
                row['scales_by_drone'] = copy.deepcopy(scales)
                require(not eligibility, 'CONTINUITY_UNVERIFIED', 'Source fault, break or sampling gap; no retiming performed')
                lines = timelines(scales); row['timelines'] = lines
                require(all(line['node_mapping'][-1]['candidate_time'] <= end for line in lines.values()),
                        'OUTSIDE_WINDOW', 'All source nodes and ready milestone must fit; no clipping', 'TRAJECTORY_REJECTED')
                tracks = _tracks(missions, lines, config, end); analysis, mins = analyze(tracks)
                row.update(analysis=analysis, known_minima=mins, comparison=_comparison(base, analysis),
                           tracks={k: [asdict(s) for s in v] for k, v in tracks.items()})
                costs = []; issues = []
                for m in missions:
                    marks = lines[m['drone_id']]['milestones']; delivered = marks['delivered_at']; ready = marks['ready_at']
                    distance = sum(math.dist(to_enu(a['position'], config), to_enu(b['position'], config))
                                   for a, b in zip(m['nodes'], m['nodes'][1:]))
                    dependent = [{'task_id': d['task_id'], 'fixed_start_at': d['fixed_start_at'],
                                  'candidate_ready_at': ready['candidate_time'], 'status': 'FAIL' if d['fixed_start_at'] is not None and
                                  ready['candidate_time'] > d['fixed_start_at'] else 'UNVERIFIED'} for d in m['dependent_tasks']]
                    costs.append({'drone_id': m['drone_id'], 'task_id': m['task_id'], 'order_id': m['order_id'],
                        'delivery_delay_seconds': delivered['delta_seconds'], 'return_delay_seconds': marks['station_arrival']['delta_seconds'],
                        'deadline_at': m['deadline_at'], 'original_on_time': delivered['original_time'] <= m['deadline_at'],
                        'candidate_on_time': delivered['candidate_time'] <= m['deadline_at'], 'dependent_tasks': dependent,
                        'path_distance_enu_m': distance, 'model_distance_drain_percentage_points': distance/1000*DRAIN_PER_KM,
                        'model_energy_change_percentage_points': 0.0, 'wh': None,
                        'energy_note': 'Existing distance-only model: unchanged path has unchanged modeled consumption; not real hardware energy',
                        'resource_window_changes': [{ 'kind': kind, 'original': [marks[a]['original_time'], marks[b]['original_time']],
                            'candidate': [marks[a]['candidate_time'], marks[b]['candidate_time']], 'capacity_check': 'UNVERIFIED'}
                            for kind, a, b in [('takeoff','pickup_complete','airborne'), ('landing','station_arrival','landing_complete'),
                                               ('turnaround','landing_complete','ready_at')]]})
                    if delivered['candidate_time'] > m['deadline_at']:
                        issues.append(('DEADLINE_MISSED', 'Known delivery estimate exceeds deadline', 'TRAJECTORY_REJECTED'))
                    if dependent:
                        issues.append(('DOWNSTREAM_DEPENDENCY', 'Full task chain is not reconstructed',
                                       'TRAJECTORY_REJECTED' if any(d['status'] == 'FAIL' for d in dependent) else 'UNVERIFIED'))
                row['costs'] = costs
                row['total_delivery_delay_seconds'] = sum(c['delivery_delay_seconds'] for c in costs)
                if analysis['events']:
                    issues.append(('PROXIMITY', 'Remaining or new all-fleet proximity', 'TRAJECTORY_REJECTED'))
                if analysis['unknown'] or base['unknown'] or row['comparison']['unknown_pair_seconds_change'] > 0:
                    issues.append(('UNKNOWN', 'Unknown intervals/points are never safety evidence', 'UNVERIFIED'))
                row['reasons'] = [{'code': a, 'message': b} for a, b, _ in issues]
                row['status'] = 'TRAJECTORY_REJECTED' if any(s == 'TRAJECTORY_REJECTED' for _, _, s in issues) else 'UNVERIFIED' if issues else 'TRAJECTORY_ACCEPTABLE'
            except EvidenceError as exc:
                row['status'] = exc.status; row['reasons'].append({'code': exc.code, 'message': str(exc)})
        require(time.perf_counter() <= deadline, 'WALL_BUDGET', 'Study returned after cooperative budget')
        good = [c for c in out['candidates'] if c['status'] == 'TRAJECTORY_ACCEPTABLE']
        if not base['events']:
            out['status'] = 'UNVERIFIED' if base['unknown'] else 'NO_ADJUSTMENT_NEEDED'
        elif good:
            chosen = min(good, key=lambda c: (c['total_delivery_delay_seconds'], digest(c['scales_by_drone']), c['id']))
            out.update(status='TRAJECTORY_ACCEPTABLE', selected_candidate_id=chosen['id'])
        else:
            out['status'] = 'NO_ACCEPTABLE_CANDIDATE'
        out['selection_rule'] = 'Zero detected events and no unknown, modeled deadlines satisfied, no unverified successor; least total delivery delay, stable vector hash then ID'
    except EvidenceError as exc:
        out['status'] = exc.status; out['reasons'].append({'code': exc.code, 'message': str(exc)})
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError) as exc:
        out['status'] = 'UNVERIFIED'; out['reasons'].append({'code': 'INPUT_SCHEMA', 'message': str(exc)})
    if measurements is not None:
        measurements['total_seconds'] = time.perf_counter()-started
    return out
