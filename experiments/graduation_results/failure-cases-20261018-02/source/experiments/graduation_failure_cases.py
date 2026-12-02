"""Executable boundary scenarios with isolated SQLite lifecycle evidence."""
import argparse
from contextlib import closing
import copy
import importlib.metadata
import math
from pathlib import Path
import sqlite3

from backend.delivery_evaluation import evaluate_scenario
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument, example_document, fingerprint
from backend.delivery_store import DeliveryStore
from experiments.graduation_scenarios import canonical_hash, file_hash, local_path, read_json, write_json
from experiments.graduation_verify import validate_evaluation
from experiments.run_graduation import now, snapshot_source

METHODS = ('shortest', 'nearest', 'distance_eta')


def failure_scenarios():
    def scene():
        return example_document(count=0).model_dump(mode='json')

    def order(pickup=(-3400, 100), dropoff=(-3200, 500), weight=1, deadline=60):
        return dict(id='O1', pickup=list(pickup), dropoff=list(dropoff), payload_kg=weight, deadline_minutes=deadline)

    cases = []
    doc = scene()
    cases.append(dict(id='F1', kind='empty', title='零订单', document=doc))
    doc = scene(); doc['orders'] = [order(weight=99)]
    cases.append(dict(id='F2', kind='overweight', title='全部超载', document=doc))
    doc = scene(); doc['orders'] = [order(pickup=(-500, 0))]
    cases.append(dict(id='F3', kind='blocked', title='取货点处于障碍保护区', document=doc))
    doc = scene(); doc['orders'] = [order(pickup=(4000, 3000), dropoff=(-4000, -3000), deadline=1)]
    cases.append(dict(id='F4', kind='deadline', title='最早也无法按时送达', document=doc))
    doc = scene(); doc['orders'] = [order()]
    for drone in doc['drones']:
        drone['battery_percent'] = 10
    cases.append(dict(id='F5', kind='charging', title='低电量先充电，仍可受理', document=doc))
    doc = scene(); doc['obstacles'] = []
    doc['stations'] = [dict(id='S1', name='边界站', x=-9990, y=-9990)]
    doc['drones'] = [dict(id='D1', station_id='S1', speed_mps=14, capacity_kg=3, battery_percent=100)]
    doc['orders'] = [order(pickup=(9990, -9990), dropoff=(9990, 9990))]
    cases.append(dict(id='F6', kind='battery', title='满电仍无法保留储备', document=doc))
    doc = scene(); doc['obstacles'] = []
    doc['stations'] = [dict(id='S1', name='零距离站', x=0, y=0)]
    doc['drones'] = [dict(id=identifier, station_id='S1', speed_mps=14, capacity_kg=3, battery_percent=100)
                     for identifier in ('D2', 'D1')]
    doc['orders'] = [order(pickup=(0, 0), dropoff=(0, 0))]
    cases.append(dict(id='F7', kind='zero-tie', title='零距离、同分与稳定编号决胜', document=doc))
    for case in cases:
        case['document'] = ScenarioDocument.model_validate(case['document']).model_dump(mode='json')
    return cases


def check_expected(kind, result):
    metrics = result['metrics']
    jobs = result['plan']['optimized']['jobs']
    if kind == 'empty':
        if metrics['order_count'] != 0 or jobs or metrics['on_time_rate_all'] is not None or metrics['average_wait_seconds'] is not None:
            raise ValueError('Empty scenario has a fabricated denominator/result')
    elif kind in ('overweight', 'blocked', 'deadline', 'battery'):
        reason = {'overweight': '载重不足', 'blocked': '保护区', 'deadline': '超过送达时限',
                  'battery': '满电也无法保留返站储备'}[kind]
        if metrics['rejected'] != 1 or jobs or any(reason not in c['reason'] for c in result['orders'][0]['candidates']):
            raise ValueError(f'Incorrect rejection or reason for {kind}')
        if metrics['average_delivery_seconds'] is not None or metrics['planned_distance_m'] != 0:
            raise ValueError('Rejected order reported as a completed delivery')
    elif kind == 'charging':
        if len(jobs) != 1 or not math.isclose(jobs[0]['charge_seconds'], 450) or jobs[0]['start'] < 450:
            raise ValueError('Low-battery order did not charge before departing')
    elif kind == 'zero-tie':
        if len(jobs) != 1 or jobs[0]['drone_id'] != 'D1' or jobs[0]['distance_m'] != 0 or jobs[0]['delivered_at'] != 60:
            raise ValueError('Zero-distance service or stable tie-breaking changed')
    else:
        raise ValueError('Unknown failure expectation')


def frozen_lifecycle(output):
    before = example_document(count=2).model_dump(mode='json')
    draft = copy.deepcopy(before)
    database = DeliveryStore(output / 'lifecycle.sqlite3')
    try:
        def save(key, document, parent=None):
            return database.workbench_create('scenario', key, {'document': document, 'parent_id': parent},
                {'format': 'saved-delivery-scenario-v1', 'name': document['name'], 'city_name': document['city_name'],
                 'input_fingerprint': fingerprint(document), 'parent_id': parent, 'document': document})[0]
        first = save('before', before)
        run = DeliveryRun(before['center']['lon'], before['center']['lat'], scenario=before, method='distance_eta',
                          distance_tolerance=.03, clock=lambda: 0)
        database.save(run)
        jobs_before = copy.deepcopy(run.jobs)
        draft['stations'][0]['x'] += 200
        second = save('after', draft, first['id'])
        if run.scenario_document != before or run.jobs != jobs_before or first['input_fingerprint'] == second['input_fingerprint']:
            raise ValueError('Draft mutation leaked into a frozen run/version')
        write_json(output / 'F8-before.json', before)
        write_json(output / 'F8-after.json', draft)
        return {'status': 'PASSED', 'scenario_before': first['id'], 'scenario_after': second['id'],
                'run_id': run.id, 'before_fingerprint': first['input_fingerprint'],
                'after_fingerprint': second['input_fingerprint'], 'jobs_sha256': canonical_hash(jobs_before),
                'distance_tolerance': .03}
    finally:
        database.close()


def verify_lifecycle(output, evidence):
    before, after = read_json(output / 'F8-before.json'), read_json(output / 'F8-after.json')
    # Read-only reopening cannot silently repair or rewrite the archived database.
    with closing(sqlite3.connect((output / 'lifecycle.sqlite3').resolve().as_uri() + '?mode=ro', uri=True)) as connection:
        old = read_record(connection, 'scenario_versions', evidence['scenario_before'])
        new = read_record(connection, 'scenario_versions', evidence['scenario_after'])
        checkpoint = read_record(connection, 'delivery_runs', evidence['run_id'])
    restored = DeliveryRun.from_record(checkpoint, clock=lambda: 0)
    if (old['document'] != before or new['document'] != after or restored.scenario_document != before or
        old['input_fingerprint'] != fingerprint(before) or new['input_fingerprint'] != fingerprint(after) or
        old['input_fingerprint'] == new['input_fingerprint'] or new['parent_id'] != old['id'] or
        canonical_hash(restored.jobs) != evidence['jobs_sha256'] or restored.distance_tolerance != .03):
        raise ValueError('Frozen version/checkpoint did not survive reopening')


def read_record(connection, table, record_id):
    import json
    if table not in ('scenario_versions', 'delivery_runs'):
        raise ValueError('Invalid lifecycle table')
    row = connection.execute(f'SELECT record FROM {table} WHERE id=?', (record_id,)).fetchone()
    if row is None:
        raise ValueError('Missing lifecycle record')
    return json.loads(row[0])


def run_failure_suite(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    sources, git = snapshot_source(output)
    manifest = {'format': 'graduation-failure-suite-v1', 'status': 'RUNNING', 'started_at': now(),
                'source_files': sources, 'git': git, 'runs': [], 'strategies': list(METHODS),
                'packages': sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions())}
    write_json(output / 'manifest.json', manifest)
    try:
        for case in failure_scenarios():
            write_json(output / f"inputs/{case['id']}.json", case)
            for method in METHODS:
                result = evaluate_scenario(case['document'], method)
                validate_evaluation(case['document'], result)
                check_expected(case['kind'], result)
                if result != evaluate_scenario(case['document'], method):
                    raise ValueError('Nondeterministic failure scenario')
                path = f"runs/{case['id']}-{method}.json"
                write_json(output / path, {'case_id': case['id'], 'kind': case['kind'], 'strategy': method,
                                          'input_fingerprint': fingerprint(case['document']), 'evaluation': result})
                manifest['runs'].append({'path': path})
        manifest['lifecycle'] = frozen_lifecycle(output)
        verify_lifecycle(output, manifest['lifecycle'])
        if any(file_hash(Path(__file__).resolve().parents[1] / s['path']) != s['sha256'] for s in sources):
            raise ValueError('Source changed during the failure suite')
        manifest.update(status='SUCCEEDED', finished_at=now(),
                        files=[{'path': p.relative_to(output).as_posix(), 'sha256': file_hash(p)}
                               for p in sorted(output.rglob('*')) if p.is_file() and p.name != 'manifest.json'])
        write_json(output / 'manifest.json', manifest, replace=True)
        return manifest
    except BaseException as error:
        manifest.update(status='FAILED', error=str(error), finished_at=now())
        write_json(output / 'manifest.json', manifest, replace=True)
        raise


def verify_failure_suite(output):
    output = Path(output)
    manifest = read_json(output / 'manifest.json')
    if manifest['format'] != 'graduation-failure-suite-v1' or manifest['status'] != 'SUCCEEDED':
        raise ValueError('Incomplete failure suite')
    for entry in manifest['files']:
        if file_hash(local_path(output, entry['path'])) != entry['sha256']:
            raise ValueError('Failure archive bytes changed')
    expected = {(f'F{i}', method) for i in range(1, 8) for method in METHODS}
    seen = set()
    for entry in manifest['runs']:
        run = read_json(local_path(output, entry['path']))
        key = run['case_id'], run['strategy']
        if key not in expected or key in seen:
            raise ValueError('Duplicate or unexpected failure scenario')
        seen.add(key)
        case = read_json(output / f"inputs/{run['case_id']}.json")
        if fingerprint(case['document']) != run['input_fingerprint'] or case['kind'] != run['kind']:
            raise ValueError('Failure input binding mismatch')
        validate_evaluation(case['document'], run['evaluation'])
        check_expected(case['kind'], run['evaluation'])
        if run['evaluation'] != evaluate_scenario(case['document'], run['strategy']):
            raise ValueError('Failure scenario changed on recomputation')
    if seen != expected:
        raise ValueError('Missing failure scenario')
    verify_lifecycle(output, manifest['lifecycle'])
    return {'format': 'graduation-failure-verification-v1', 'status': 'PASSED',
            'cases': 8, 'strategy_runs_recomputed': len(seen), 'isolated_sqlite_reopened_read_only': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()
    if not args.verify_only:
        run_failure_suite(args.output)
    result = verify_failure_suite(args.output)
    write_json(args.output / 'verification.json', result, replace=True)
    print(result)


if __name__ == '__main__':
    main()
