"""Independent archive checks, optional full recomputation, no web server required."""
import argparse
import math
from pathlib import Path

from algorithms.city_delivery import Block, LocalFrame
from backend.delivery_evaluation import evaluate_scenario, validate_release_schedule
from backend.delivery_scenarios import ScenarioDocument, fingerprint
from experiments.graduation_analysis import aggregate, percentile95
from experiments.graduation_arrivals import validate_release_schedules
from experiments.graduation_scenarios import (canonical_hash, file_hash, load_dataset, local_path,
                                             read_json, write_json)


def validate_evaluation(document, evaluation, *, release_schedule=None):
    """Check the executed service set, geometry, resource bounds and denominators."""
    doc = ScenarioDocument.model_validate(document)
    orders = {o.id: o for o in doc.orders}
    drones = {d.id: d for d in doc.drones}
    homes = {s.id: (s.x, s.y) for s in doc.stations}
    frame = LocalFrame(doc.center.lon, doc.center.lat)
    east, north = frame.scales()
    blocks = [Block(b.x, b.y, b.half_x, b.half_y) for b in doc.obstacles]
    jobs = evaluation['plan']['optimized']['jobs']
    observed = evaluation['orders']
    metrics = evaluation['metrics']
    arrivals = validate_release_schedule(doc, release_schedule) if release_schedule is not None else None
    released = {a['order_id']: a['released_at'] for a in arrivals} if arrivals is not None else {i: 0 for i in orders}

    def require(condition, message):
        if not condition:
            raise ValueError(message)

    require([o['id'] for o in observed] == list(orders), 'Order sequence differs from input')
    if arrivals is not None:
        require(evaluation.get('release_schedule') == arrivals, 'Result release schedule mismatch')
    for order in observed:
        require(math.isclose(order['created_at'], released[order['id']], abs_tol=1e-8), 'Order release time mismatch')
        require(math.isclose(order['deadline_at'], released[order['id']] + orders[order['id']].deadline_minutes * 60,
                             abs_tol=1e-8), 'Order deadline is not relative to release')
    require(len({j['id'] for j in jobs}) == len(jobs), 'Duplicate job')
    require({j['id'] for j in jobs} == {o['id'] for o in observed if o['accepted']}, 'Service set mismatch')
    require(metrics['order_count'] == len(orders), 'Wrong order denominator')
    require(metrics['accepted'] == metrics['delivered'] == len(jobs), 'Accepted jobs not all delivered')
    require(metrics['rejected'] == len(orders) - len(jobs), 'Wrong rejection count')
    require(metrics['on_time'] == sum(j['delivered_at'] <= j['deadline_at'] for j in jobs), 'Wrong on-time count')
    expected_all = metrics['on_time'] / len(orders) if orders else None
    expected_accepted = metrics['on_time'] / len(jobs) if jobs else None
    require(metrics['on_time_rate_all'] == expected_all and metrics['on_time_rate_accepted'] == expected_accepted,
            'Wrong on-time denominators')
    require(math.isclose(metrics['planned_distance_m'], sum(j['distance_m'] for j in jobs), abs_tol=1e-7),
            'Wrong total distance')
    durations = [j['delivered_at'] - j['created_at'] for j in jobs]
    expected_average = sum(durations) / len(jobs) if jobs else None
    expected_wait = sum(j['start'] - j['created_at'] for j in jobs) / len(jobs) if jobs else None
    def same_time(a, b):
        return a is None and b is None or a is not None and b is not None and math.isclose(
            a, b, rel_tol=1e-12, abs_tol=1e-8)

    require(same_time(metrics['average_delivery_seconds'], expected_average) and
            same_time(metrics['p95_delivery_seconds'], percentile95(durations)) and
            same_time(metrics['average_wait_seconds'], expected_wait), 'Wrong time statistics')
    by_drone = {}
    record_by_id = {o['id']: o for o in observed}
    if evaluation['strategy'] == 'distance_eta':
        tolerance = evaluation['distance_tolerance']
        require(math.isfinite(tolerance) and 0 <= tolerance <= 1, 'Invalid policy tolerance')
        for order in observed:
            eligible = [c for c in order['candidates'] if c['eligible']]
            require(order['accepted'] == bool(eligible), 'Feasible candidates incorrectly rejected')
            if not eligible:
                continue
            minimum = min(c['distance_m'] for c in eligible)
            limit = minimum * (1 + tolerance)
            policy = order['policy']
            require(policy['distance_tolerance'] == tolerance and policy['minimum_distance_m'] == minimum and
                    policy['distance_limit_m'] == limit, 'Incorrect policy explanation')
            for candidate in order['candidates']:
                require(candidate['within_distance_limit'] == (candidate['eligible'] and candidate['distance_m'] <= limit),
                        'Incorrect distance shortlist flag')
            chosen = min((c for c in eligible if c['distance_m'] <= limit),
                         key=lambda c: (c['delivered_at'], c['distance_m'], c['drone_id']))
            require(order['drone_id'] == chosen['drone_id'], 'Incorrect tolerance/ETA choice')
    for job in jobs:
        require(job['id'] in orders and job['drone_id'] in drones, 'Unknown order/drone')
        order, drone = orders[job['id']], drones[job['drone_id']]
        require(record_by_id[job['id']]['drone_id'] == drone.id, 'Order/drone assignment mismatch')
        require(order.payload_kg <= drone.capacity_kg, 'Payload violation')
        release = released[order.id]
        require(math.isclose(job['created_at'], release, abs_tol=1e-8), 'Job created before/after its scheduled release')
        require(math.isclose(job['deadline_at'], release + order.deadline_minutes * 60, abs_tol=1e-8),
                'Job deadline is not relative to release')
        times = [job[k] for k in ('created_at', 'charge_start', 'start', 'pickup_at',
                                 'depart_at', 'delivered_at', 'return_at')]
        require(all(math.isfinite(t) for t in times) and times == sorted(times), 'Invalid job times')
        require(job['delivered_at'] <= release + order.deadline_minutes * 60 + 1e-8, 'Deadline violation')
        require(job['battery_after'] >= 25 - 1e-7 and job['battery_before'] <= 100, 'Battery reserve violation')
        require(job['battery_after'] >= 0 and job['battery_before'] >= job['battery_after'], 'Invalid battery')
        require(math.isclose(job['battery_before'] - job['battery_after'], job['distance_m'] / 1000 * 1.5,
                             abs_tol=1e-7), 'Distance/battery disagreement')
        previous = by_drone.get(drone.id)
        require(job['charge_start'] >= (previous['return_at'] if previous else 0), 'Overlapping same-drone jobs')
        initial = previous['battery_after'] if previous else drone.battery_percent
        require(math.isclose(job['battery_at_charge'], initial, abs_tol=1e-7), 'Battery discontinuity')
        require(math.isclose(job['start'] - job['charge_start'], job['charge_seconds'], abs_tol=1e-7),
                'Charging time mismatch')
        require(math.isclose(job['battery_before'], initial + job['charge_seconds'] * .2, abs_tol=1e-7),
                'Charging energy mismatch')
        by_drone[drone.id] = job
        timeline = job['timeline']
        require(bool(timeline), 'Missing timeline')
        points = [((p['lon'] - doc.center.lon) * east, (p['lat'] - doc.center.lat) * north) for p in timeline]
        require(all(math.isfinite(v) for point in points for v in point), 'Nonfinite route')
        require(math.dist(points[0], homes[drone.station_id]) < 1e-5 and
                math.dist(points[-1], homes[drone.station_id]) < 1e-5, 'Route does not return home')
        require(any(math.dist(point, order.pickup) < 1e-5 for point in points) and
                any(math.dist(point, order.dropoff) < 1e-5 for point in points), 'Route misses endpoint')
        times = [point['time'] for point in timeline]
        require(times == sorted(times), 'Nonmonotonic route')
        distance = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
        require(math.isclose(distance, job['distance_m'], abs_tol=1e-5), 'Route/distance disagreement')
        require(math.isclose(timeline[0]['time'], job['start'], abs_tol=1e-7) and
                math.isclose(timeline[-1]['time'], job['return_at'], abs_tol=1e-7), 'Timeline endpoints mismatch')
        require(math.isclose(job['return_at'] - job['start'], distance / drone.speed_mps + 60, abs_tol=1e-5),
                'Speed/service-time disagreement')
        # Geographic round trips introduce sub-micrometre rounding on buffer boundaries.
        for a, b in zip(points, points[1:]):
            for block in blocks:
                x0, y0, x1, y1 = block.bounds()
                inner = Block((x0 + x1) / 2, (y0 + y1) / 2,
                              (x1 - x0) / 2 - 30 - 1e-5, (y1 - y0) / 2 - 30 - 1e-5)
                require(not inner.crosses(a, b), 'Route enters obstacle buffer')
    return {'orders': len(orders), 'jobs': len(jobs), 'segments': sum(len(j['timeline']) - 1 for j in jobs)}


def verify_batch(directory, *, rerun=False):
    directory = Path(directory)
    manifest = read_json(directory / 'manifest.json')
    if manifest['format'] not in ('graduation-batch-v1', 'graduation-batch-v2') or manifest['status'] != 'SUCCEEDED':
        raise ValueError('Batch is not a successful supported archive')
    for entry in manifest['files']:
        if file_hash(local_path(directory, entry['path'])) != entry['sha256']:
            raise ValueError(f"Archive bytes changed: {entry['path']}")
    dataset, inputs = load_dataset(directory / 'inputs')
    schedule_map = {}
    if manifest['format'] == 'graduation-batch-v2':
        schedule_map = validate_release_schedules(read_json(local_path(directory, manifest['release_schedule_path'])),
                                                  inputs, manifest['release_interval_seconds'])
    source_files = manifest['source_files']
    for entry in source_files:
        if file_hash(local_path(directory / 'source', entry['path'])) != entry['sha256']:
            raise ValueError('Source snapshot corrupted')
    if rerun:
        root = Path(__file__).resolve().parents[1]
        for entry in source_files:
            if file_hash(local_path(root, entry['path'])) != entry['sha256']:
                raise ValueError(f"Current source differs from batch: {entry['path']}")
    records = {(r['config_id'], r['seed']): r for r in inputs}
    expected = {(config, seed, method) for config, seed in records for method in manifest['strategies']}
    seen, runs = set(), []
    segments = jobs = 0
    for entry in manifest['runs']:
        run = read_json(local_path(directory, entry['path']))
        key = run['config_id'], run['seed'], run['strategy']
        if key not in expected or key in seen or run['status'] != 'SUCCEEDED':
            raise ValueError('Duplicate, missing, failed or unexpected run')
        seen.add(key)
        record = records[key[:2]]
        schedule = schedule_map.get(key[:2])
        options = {'release_schedule': schedule['arrivals']} if schedule is not None else {}
        if schedule is not None and run.get('release_fingerprint') != schedule['release_fingerprint']:
            raise ValueError('Run release schedule binding mismatch')
        if run['input_fingerprint'] != fingerprint(record['document']):
            raise ValueError('Run input binding mismatch')
        if canonical_hash(run['evaluation']) != run['deterministic_sha256']:
            raise ValueError('Run deterministic digest mismatch')
        if run['evaluation']['strategy'] != run['strategy']:
            raise ValueError('Run strategy binding mismatch')
        checked = validate_evaluation(record['document'], run['evaluation'], **options)
        segments += checked['segments']
        jobs += checked['jobs']
        tolerance = manifest.get('distance_tolerance', .05)
        if run['strategy'] == 'distance_eta' and (run.get('distance_tolerance') != tolerance or
                                                  run['evaluation'].get('distance_tolerance') != tolerance):
            raise ValueError('Distance tolerance binding mismatch')
        if rerun and canonical_hash(evaluate_scenario(record['document'], run['strategy'], tolerance, **options)) != run['deterministic_sha256']:
            raise ValueError(f'Determinism mismatch: {key}')
        if rerun and run['strategy'] == 'distance_eta' and tolerance == 0:
            baseline = evaluate_scenario(record['document'], 'shortest', **options)
            if baseline['plan']['optimized']['jobs'] != run['evaluation']['plan']['optimized']['jobs']:
                raise ValueError('Zero tolerance failed to recover shortest dispatch')
        runs.append(run)
    if seen != expected or len(runs) != manifest['succeeded_runs']:
        raise ValueError('Incomplete run matrix')
    if aggregate(runs, tuple(manifest['strategies'])) != read_json(directory / 'analysis.json'):
        raise ValueError('Statistics do not match raw runs')
    return {'format': 'graduation-verification-v1', 'status': 'PASSED', 'input_count': len(inputs),
            'run_count': len(runs), 'job_count': jobs, 'segment_count': segments,
            'statistics_recomputed': True, 'evaluations_recomputed': rerun,
            'scope': 'Frozen simulation inputs, route/resource invariants and paired statistics; no real flight.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--rerun', action='store_true', help='Recompute every run with matching current source')
    args = parser.parse_args()
    result = verify_batch(args.directory, rerun=args.rerun)
    write_json(args.directory / 'verification.json', result, replace=True)
    print(result, flush=True)


if __name__ == '__main__':
    main()
