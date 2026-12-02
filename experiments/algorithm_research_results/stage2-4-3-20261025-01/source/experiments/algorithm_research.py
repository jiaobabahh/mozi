"""Auditable seed-paired analysis of stage 2.4 benchmark archives, not a dispatcher."""
import copy
import math
from collections import defaultdict
from statistics import mean

from backend.delivery_benchmark import BenchmarkScenario, digest
from backend.delivery_policy import METHODS
from experiments.graduation_analysis import describe as basic_describe

BEHAVIOR_KEYS = ('metrics', 'orders', 'drones', 'faults', 'events', 'plan', 'completion_status', 'warnings')
METRICS = {
    'order_count': ('全部订单数量', '单', 1),
    'accepted_count': ('受理数量', '单', 1),
    'delivered_count': ('送达数量', '单', 1),
    'rejected_count': ('拒单数量', '单', 1),
    'on_time_count': ('准时送达数量', '单', 1),
    'delivery_rate_all': ('送达率（全部订单）', '%', .01),
    'on_time_rate_all': ('准时率（全部订单）', '%', .01),
    'on_time_rate_accepted': ('准时率（受理订单）', '%', .01),
    'rejection_rate_all': ('拒单率（全部订单）', '%', .01),
    'failure_rate_all': ('失败率（全部订单）', '%', .01),
    'average_delivery_seconds': ('平均成功送达时长', 'min', 60),
    'p95_delivery_seconds': ('单次 P95 送达时长', 'min', 60),
    'executed_horizontal_distance_m': ('已执行水平航程', 'km', 1000),
    'simulation_end_time_seconds': ('自然结束时刻', 'min', 60),
    'fault_event_count': ('实际故障事件', '次', 1),
    'failed_count': ('失败数量', '单', 1),
}


def describe(values):
    """Reuse the existing mean/sample-SD convention, extend with observed range."""
    present = [v for v in values if v is not None]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in present):
        raise ValueError('Invalid numeric observation')
    return {**basic_describe(values), 'min': min(present) if present else None,
            'max': max(present) if present else None}


def effective_protocol(protocol, *, ignore_faults=False):
    """Seed labels, UUIDs and display names cannot manufacture independent input."""
    result = copy.deepcopy(protocol)
    result.pop('scenario_id', None)
    for key in ('seed', 'name', 'city_name'):
        result['document'].pop(key, None)
    if ignore_faults:
        result['fault_plan'] = []
    return result


def effective_fingerprint(protocol, *, ignore_faults=False):
    return digest(effective_protocol(protocol, ignore_faults=ignore_faults))


def validate_comparison(report):
    """No recomputation, correction or mutation of results; reject bad pair evidence."""
    issues = []
    try:
        protocol = report['document']
        BenchmarkScenario.model_validate(copy.deepcopy(protocol))
        if report['format'] != 'delivery-comparison-v1' or report['status'] != 'FINISHED':
            issues.append('comparison_not_finished')
        if digest(protocol) != report['scenario_fingerprint']:
            issues.append('protocol_fingerprint')
        if report['id'] != report['comparison_id'] or report['scenario_id'] != protocol['scenario_id'] or report['seed'] != protocol['document']['seed']:
            issues.append('parent_identity')
        results = report['result']
        if sorted(r['algorithm'] for r in results) != sorted(METHODS):
            issues.append('strategy_set')
        for r in results:
            if (r['comparison_id'], r['scenario_id'], r['scenario_fingerprint'], r['seed']) != (
                    report['id'], report['scenario_id'], report['scenario_fingerprint'], report['seed']):
                issues.append('child_identity')
            if r['runtime_version'] != report['runtime_version']:
                issues.append('runtime_version')
            if not r['initial_state_fingerprint'] or not r['initial_conditions_fingerprint'] or any(
                    r[k] != results[0][k] for k in ('initial_state_fingerprint', 'initial_conditions_fingerprint')):
                issues.append('initial_conditions')
            expected = {'distance_tolerance': protocol['distance_tolerance']} if r['algorithm'] == 'distance_eta' else {}
            if r['policy_parameters'] != expected:
                issues.append('policy_parameters')
            if r['metrics']['order_count'] != len(protocol['document']['orders']):
                issues.append('order_count')
            if digest({k: r[k] for k in BEHAVIOR_KEYS}) != r['result_fingerprint']:
                issues.append('result_fingerprint')
        for key, unit in [('delivered_count', 'orders'), ('average_delivery_seconds', 'simulation_seconds'),
                          ('executed_horizontal_distance_m', 'm'), ('on_time_rate_all', 'ratio_0_to_1')]:
            if report['metric_definitions'][key]['unit'] != unit:
                issues.append('metric_units')
    except (KeyError, TypeError, ValueError, IndexError):
        issues.append('missing_or_invalid_evidence')
    return sorted(set(issues))


def outcome_metrics(result):
    m = result['metrics']
    def ratio(numerator, denominator):
        n, d = m.get(numerator), m.get(denominator)
        return n / d if n is not None and d is not None and d > 0 else None
    values = {key: m.get(key) for key in METRICS}
    values.update(delivery_rate_all=ratio('delivered_count', 'order_count'),
                  on_time_rate_all=ratio('on_time_count', 'order_count'),
                  on_time_rate_accepted=ratio('on_time_count', 'accepted_count'),
                  rejection_rate_all=ratio('rejected_count', 'order_count'),
                  failure_rate_all=ratio('failed_count', 'order_count'))
    if not m.get('delivered_count'):
        values.update(average_delivery_seconds=None, p95_delivery_seconds=None)
    if result['completion_status'] not in ('COMPLETED', 'EMPTY'):
        values['simulation_end_time_seconds'] = None
    return values


def delivered_jobs(result):
    """Cancelled/failed accepted jobs must not become a common-delivery sample."""
    events = {e['order_id'] for e in result['events'] if e['kind'] == 'DELIVERED'}
    successful = {o['id'] for o in result['orders'] if o['accepted'] and o.get('outcome') != 'FAILED' and o['id'] in events}
    return {j['id']: j for j in result['plan']['optimized']['jobs'] if j['id'] in successful
            and j['delivered_at'] <= result['metrics']['observed_sim_seconds']}


def pair_results(left, right):
    if (left['comparison_id'], left['scenario_fingerprint'], left['seed'], left['initial_conditions_fingerprint'],
        left['initial_state_fingerprint'], left['runtime_version']) != (
            right['comparison_id'], right['scenario_fingerprint'], right['seed'], right['initial_conditions_fingerprint'],
            right['initial_state_fingerprint'], right['runtime_version']):
        raise ValueError('Cannot pair different conditions')
    lm, rm = outcome_metrics(left), outcome_metrics(right)
    lj, rj = delivered_jobs(left), delivered_jobs(right)
    common = sorted(lj.keys() & rj.keys())
    return {'left': left['algorithm'], 'right': right['algorithm'],
            'left_run_id': left['associated_run_id'], 'right_run_id': right['associated_run_id'],
            'deltas': {k: lm[k] - rm[k] if lm[k] is not None and rm[k] is not None else None for k in METRICS},
            'common_delivered_ids': common, 'left_only_delivered_ids': sorted(lj.keys() - rj.keys()),
            'right_only_delivered_ids': sorted(rj.keys() - lj.keys()),
            'common_delivery_delta_seconds': mean((lj[i]['delivered_at'] - lj[i]['created_at'])
                - (rj[i]['delivered_at'] - rj[i]['created_at']) for i in common) if common else None}


def decision_evidence(report):
    """Export actual choices/candidates/routes; this is not an alternative selector."""
    results = {r['algorithm']: r for r in report['result']}
    left, right = results['shortest'], results['distance_eta']
    records, opportunities = [], []
    for order_id in sorted({o['id'] for o in left['orders']} | {o['id'] for o in right['orders']}):
        sides = []
        for result in (left, right):
            order = next((o for o in result['orders'] if o['id'] == order_id), None)
            job = next((j for j in result['plan']['optimized']['jobs'] if j['id'] == order_id), None)
            sides.append({'order': order, 'job': job})
        def projection(side):
            o, j = side['order'], side['job']
            return {'accepted': o.get('accepted') if o else None, 'drone_id': o.get('drone_id') if o else None,
                    'job': {k: j.get(k) for k in ('drone_id', 'start', 'pickup_at', 'depart_at', 'delivered_at',
                        'return_at', 'timeline', 'cancelled_at', 'flight_ended_at', 'fault_id')} if j else None}
        if projection(sides[0]) != projection(sides[1]):
            records.append({'order_id': order_id, 'shortest': sides[0], 'distance_eta': sides[1]})
        order = sides[0]['order']
        if order and order['accepted']:
            candidates = [c for c in order['candidates'] if c['eligible']]
            chosen = next(c for c in candidates if c['drone_id'] == order['drone_id'])
            bound = min(c['distance_m'] for c in candidates) * (1 + report['document']['distance_tolerance'])
            faster = [c for c in candidates if c['distance_m'] <= bound and c['delivered_at'] < chosen['delivered_at']]
            if faster:
                opportunities.append({'order_id': order_id, 'shortest_choice': chosen,
                                      'distance_limit_m': bound, 'earlier_eta_candidates': faster})
    return {'comparison_id': report['id'], 'scenario_fingerprint': report['scenario_fingerprint'],
            'changed_order_count': len(records), 'changed_orders': records,
            'shortest_history_tolerance_opportunities': opportunities}


def analyze(entries):
    """One effective seed-input per family/role. Preserve diagnostics and all IDs."""
    invalid, incomplete, duplicates, repeat_checks, unique = [], [], [], [], []
    repeats, retained, role_versions = {}, {}, {}
    for entry in sorted(entries, key=lambda e: (e['role'], e['family'], e['report']['seed'], e['repetition'])):
        report = entry['report']
        issues = validate_comparison(report)
        if issues:
            invalid.append({'comparison_id': report.get('id'), 'issues': issues})
            continue
        version = digest(report['runtime_version'])
        version_key = entry['role'], entry['family']
        if version_key in role_versions and role_versions[version_key] != version:
            invalid.append({'comparison_id': report['id'], 'issues': ['mixed_software_versions']})
            continue
        role_versions[version_key] = version
        physical = effective_fingerprint(report['document'])
        repeat_key = (entry['role'], entry['family'], report['seed'], physical, version)
        fingerprints = {r['algorithm']: r['result_fingerprint'] for r in report['result']}
        if repeat_key in repeats:
            original, prior = repeats[repeat_key]
            repeat_checks.append({'comparison_id': report['id'], 'original_id': original, 'equal': fingerprints == prior})
            continue
        repeats[repeat_key] = report['id'], fingerprints
        if any(r['completion_status'] not in ('COMPLETED', 'EMPTY') for r in report['result']):
            incomplete.append({'comparison_id': report['id'], 'states': [r['completion_status'] for r in report['result']]})
            continue
        key = entry['role'], entry['family'], physical, version
        if key in retained:
            duplicates.append({'comparison_id': report['id'], 'seed': report['seed'], 'same_input_as': retained[key]})
            continue
        retained[key] = report['id']
        unique.append(entry)
    if any(not check['equal'] for check in repeat_checks):
        raise ValueError('Deterministic repetition changed; do not publish pooled conclusions')
    summary, paired_summary, pairs, rows = [], [], [], []
    grouped, paired = defaultdict(list), defaultdict(list)
    for entry in unique:
        c = entry['report']
        for r in c['result']:
            row = {'role': entry['role'], 'family': entry['family'], 'seed': c['seed'], 'comparison_id': c['id'],
                   'scenario_id': c['scenario_id'], 'scenario_fingerprint': c['scenario_fingerprint'],
                   'algorithm': r['algorithm'], 'associated_run_id': r['associated_run_id'], 'metrics': outcome_metrics(r)}
            rows.append(row)
            if entry['role'] in ('main', 'control'):
                grouped[(entry['role'], entry['family'], r['algorithm'])].append(row)
        by_method = {r['algorithm']: r for r in c['result']}
        if entry['role'] == 'main':
            for i, left in enumerate(METHODS):
                for right in METHODS[i + 1:]:
                    pair = {**pair_results(by_method[left], by_method[right]), 'family': entry['family'], 'seed': c['seed'], 'comparison_id': c['id']}
                    pairs.append(pair)
                    paired[(entry['family'], left, right)].append(pair)
    for (role, family, algorithm), samples in sorted(grouped.items()):
        for metric in METRICS:
            summary.append({'role': role, 'family': family, 'algorithm': algorithm, 'metric': metric,
                            **describe([s['metrics'][metric] for s in samples])})
    for (family, left, right), samples in sorted(paired.items()):
        for metric in METRICS:
            paired_summary.append({'family': family, 'left': left, 'right': right, 'metric': metric,
                                   **describe([s['deltas'][metric] for s in samples])})
    controls = {e['report']['seed']: e for e in unique if e['role'] == 'control' and e['family'] == 'complex'}
    fault_rows, fault_groups, unmatched = [], defaultdict(list), []
    for e in unique:
        if e['role'] != 'main' or e['family'] != 'complex':
            continue
        c = e['report']; control = controls.get(c['seed'])
        if not control or effective_fingerprint(c['document'], ignore_faults=True) != effective_fingerprint(control['report']['document'], ignore_faults=True) or c['runtime_version'] != control['report']['runtime_version']:
            unmatched.append(c['id']); continue
        for r in c['result']:
            other = next(x for x in control['report']['result'] if x['algorithm'] == r['algorithm'])
            lm, rm = outcome_metrics(r), outcome_metrics(other)
            row = {'algorithm': r['algorithm'], 'seed': c['seed'], 'comparison_id': c['id'], 'control_id': control['report']['id'],
                   'deltas': {k: lm[k] - rm[k] if lm[k] is not None and rm[k] is not None else None for k in METRICS},
                   'triggered_faults': r['metrics']['fault_event_count'], 'planned_faults': len(c['document']['fault_plan'])}
            fault_rows.append(row); fault_groups[r['algorithm']].append(row)
    fault_summary = [{'algorithm': a, 'metric': k, **describe([r['deltas'][k] for r in values])}
                     for a, values in sorted(fault_groups.items()) for k in METRICS]
    variation = []
    for family in sorted({e['family'] for e in entries if e['role'] == 'main'}):
        base = [e for e in unique if e['role'] == 'main' and e['family'] == family]
        protocols = [e['report']['document'] for e in base]
        variation.append({'family': family, 'retained_seeds': [e['report']['seed'] for e in base],
                          'distinct_effective_inputs': len({effective_fingerprint(p) for p in protocols}),
                          'distinct_orders': len({digest(p['document']['orders']) for p in protocols}),
                          'distinct_releases': len({digest(p['release_schedule']) for p in protocols}),
                          'distinct_environment': len({digest({k: p['document'][k] for k in ('center', 'stations', 'drones', 'obstacles', 'parameters')}) for p in protocols})})
    return {'schema_version': 1, 'rows': rows, 'summary': summary, 'pairs': pairs, 'paired_summary': paired_summary,
            'fault_pairs': fault_rows, 'fault_summary': fault_summary, 'unmatched_fault_controls': unmatched,
            'variation': variation, 'invalid': invalid, 'incomplete': incomplete, 'duplicate_inputs': duplicates,
            'repeat_checks': repeat_checks, 'unique_comparisons': [e['report']['id'] for e in unique]}
