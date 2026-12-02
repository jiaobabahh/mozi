"""Deterministic multi-aircraft fixtures and interval/ownership audit, not a scheduler."""
import argparse
import copy
import json
from pathlib import Path
import random

from backend.delivery_benchmark import BenchmarkScenario, create_comparison, digest
from backend.delivery_scenarios import ScenarioDocument, fingerprint
from backend.delivery_store import DeliveryStore


def make_document(fleet_size=5, order_count=15, seed=42):
    rng = random.Random(seed)
    return ScenarioDocument.model_validate({
        'name': f'Multi-UAV {fleet_size}/{order_count}', 'city_name': '多机基线仿真',
        'center': {'lon': 114.0579, 'lat': 22.5431}, 'seed': seed,
        'stations': [{'id': 'S1', 'name': '基线站', 'x': 0, 'y': 0}],
        'drones': [{'id': f'D{i+1:02}', 'station_id': 'S1', 'speed_mps': 10} for i in range(fleet_size)],
        'orders': [{'id': f'O{i+1:03}', 'pickup': [1000 + rng.randrange(30), 100 + rng.randrange(30)],
                    'dropoff': [2000 + rng.randrange(30), 200 + rng.randrange(30)],
                    'payload_kg': 1, 'deadline_minutes': 180} for i in range(order_count)],
        'obstacles': []}).model_dump(mode='json')


def assert_invariants(run):
    """Half-open flight reservations; failed queued jobs never count as flights."""
    jobs = {j['id']: j for j in run.jobs}
    orders = {o['id']: o for o in run.orders}
    assert len(jobs) == len(run.jobs) and len(orders) == len(run.orders)
    drone_ids = {d['id'] for d in run.scene['drones']}
    for job in run.jobs:
        order = orders[job['id']]
        assert order['accepted'] and order['drone_id'] == job['drone_id'] and job['drone_id'] in drone_ids
    for drone_id in drone_ids:
        flights = sorted((j for j in run.jobs if j['drone_id'] == drone_id
            and ('cancelled_at' not in j or j['cancelled_at'] > j['start'])), key=lambda j: (j['start'], j['id']))
        assert all(a.get('flight_ended_at', a['return_at']) <= b['start'] for a, b in zip(flights, flights[1:]))
    for kind in ('ASSIGNED', 'DELIVERED', 'RETURNED', 'ORDER_FAILED'):
        ids = [e['order_id'] for e in run.events if e['kind'] == kind]
        assert len(ids) == len(set(ids)), f'Duplicate {kind}'
    for e in run.events:
        if e['kind'] == 'DELIVERED':
            assert orders[e['order_id']]['accepted'] and orders[e['order_id']].get('outcome') != 'FAILED'
    for drone in run._snapshot_current(False)['drones']:
        if drone['order_id']:
            assert jobs[drone['order_id']]['drone_id'] == drone['id']
    if run.end_reason == 'COMPLETED':
        m = run.metrics()
        assert not run.pending_order_count
        assert m['delivered'] + m['failed'] + m['rejected'] == len(run.orders)


def run_matrix(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    store = DeliveryStore(output / 'integration.sqlite3')
    entries = []
    try:
        for case, count, orders, dynamic, fault in [('single', 1, 3, False, False), ('two', 2, 8, False, False),
            ('five-dynamic', 5, 20, True, False), ('ten-load', 10, 60, True, False), ('fault-isolation', 5, 15, False, True)]:
            document = make_document(count, orders)
            saved, _ = store.workbench_create('scenario', case, document, {'format': 'saved-delivery-scenario-v1',
                'name': document['name'], 'city_name': document['city_name'], 'parent_id': None,
                'input_fingerprint': fingerprint(document), 'document': document})
            spec = BenchmarkScenario(scenario_id=saved['id'], document=copy.deepcopy(document),
                release_schedule=[{'order_id': o['id'], 'released_at': (i // count) * 20 if dynamic else 0}
                                  for i, o in enumerate(document['orders'])],
                fault_plan=[{'id': 'D01-failure', 'kind': 'DRONE_FAILURE', 'at': 10, 'drone_id': 'D01'}] if fault else [])
            prior = None
            for repetition in range(2):
                report = create_comparison(store, f'{case}-{repetition}', spec)
                assert report['status'] == 'FINISHED'
                hashes = {r['algorithm']: r['result_fingerprint'] for r in report['result']}
                assert prior is None or hashes == prior
                prior = hashes
                for r in report['result']:
                    from backend.delivery_runtime import DeliveryRun
                    run = DeliveryRun.from_record(store.get(r['associated_run_id']), clock=lambda: 0)
                    assert_invariants(run)
                    assert r['completion_status'] == 'COMPLETED'
                assert store.workbench_get('comparison', report['id']) == report
                entries.append({'case': case, 'fleet_size': count, 'repetition': repetition, 'report': report})
                print(json.dumps({'case': case, 'repetition': repetition, 'comparison_id': report['id']}), flush=True)
        (output / 'results.json').write_text(json.dumps({'schema_version': 1, 'entries': entries}, ensure_ascii=False, indent=2), encoding='utf8')
    finally:
        store.close()
    print(json.dumps({'comparisons': len(entries), 'runs': len(entries) * 3, 'all_repeats_equal': True}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    run_matrix(parser.parse_args().output)
