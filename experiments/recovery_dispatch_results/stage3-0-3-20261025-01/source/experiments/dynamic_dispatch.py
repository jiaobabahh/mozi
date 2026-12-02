"""Bounded rolling-dispatch integration matrix, isolated from legacy benchmarks."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil

from backend.build_info import capture_build_info
from backend.delivery_benchmark import digest
from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
from experiments.multi_uav_baseline import make_document


def replay_input_trace(record):
    """Replay the persisted external event stream, not a seed-only regeneration.

    The caller supplies a saved frozen scenario checkpoint. Real timestamps and
    run UUIDs remain provenance; simulation event times are replayed exactly.
    """
    if record.get('scenario_document') is None:
        raise ValueError('Trace replay requires a frozen saved scenario; use checkpoint restore otherwise')
    doc = record['scenario_document']
    run = DeliveryRun(doc['center']['lon'], doc['center']['lat'], seed=record['seed'], city_name=record['city_name'],
        scenario=copy.deepcopy(doc), include_scenario_orders=False, method=record['method'],
        distance_tolerance=record.get('distance_tolerance', .05), dispatch_mode='rolling', clock=lambda: 0,
        recovery_enabled=record.get('recovery') is not None,
        max_reassignments=(record.get('recovery') or {}).get('max_reassignments', 2))
    from backend.delivery_rolling import advance
    for event in record['events']:
        if event['kind'] not in ('ORDER_SUBMITTED', 'FAULT_SCHEDULED', 'CONTROL', 'AIRSPACE', 'RECOVERED'):
            continue
        if run.state == 'RUNNING':
            advance(run, event['time'])
        elif run.elapsed != event['time']:
            raise ValueError('Input trace moves time while paused or not started')
        if event['kind'] == 'ORDER_SUBMITTED':
            spec = event['input']
            command = record['rolling']['commands'].get(spec['request_id'])
            raw = command['content'] if command else {'pickup': spec['pickup'], 'dropoff': spec['dropoff'],
                'payload_kg': spec['payload_kg'], 'deadline_seconds': spec['deadline_seconds'], 'order_id': spec['order_id'],
                'release_at': spec['release_at'], 'deadline_at': spec['deadline_at']}
            run.add_order(raw['pickup'], raw['dropoff'], raw['payload_kg'], raw['deadline_seconds'],
                          spec['request_id'], raw['order_id'], raw['release_at'], raw['deadline_at'])
        elif event['kind'] == 'FAULT_SCHEDULED':
            f = event['fault_input']
            run.schedule_fault(f['id'], f['kind'], f['at'], f['order_id'], f['drone_id'])
        elif event['kind'] == 'CONTROL':
            control = event['control']
            run.control(control['action'], control['speed'])
        elif event['kind'] == 'AIRSPACE':
            zone = event['airspace_input']
            run.change_zone(zone['id'], zone['x'], zone['y'], zone['half'], zone['kind'] == 'remove_zone')
        else:
            run = DeliveryRun.from_record(run.to_record(), clock=lambda: 0, recover=True)
    if run.state == 'RUNNING':
        advance(run, record['elapsed'])
    return run


def protocol(fleet=5, orders=15, fault=False, method='shortest'):
    document = make_document(fleet, 0)
    inputs = [{'request_id': f'input-{i+1:03}', 'order_id': f'O{i+1:03}', 'submitted_at': 0,
               'release_at': (i // fleet) * 20, 'pickup': [1000, 0], 'dropoff': [2000, 0],
               'payload_kg': 1, 'deadline_seconds': 10800} for i in range(orders)]
    return {'format': 'rolling-dispatch-experiment-v1', 'document': document, 'inputs': inputs, 'method': method,
            'faults': [{'id': 'F-D01', 'kind': 'DRONE_FAILURE', 'at': 20, 'drone_id': 'D01'}] if fault else [],
            'step_seconds': 5, 'max_sim_seconds': 14400}


def evaluate(spec, store=None):
    spec = copy.deepcopy(spec)
    clock = [0.0]
    doc = spec['document']
    run = DeliveryRun(doc['center']['lon'], doc['center']['lat'], scenario=doc, method=spec['method'],
                      clock=lambda: clock[0], dispatch_mode='rolling', seed=doc['seed'])
    for event in spec['inputs']:
        assert event['submitted_at'] == 0, 'This declared matrix registers its finite schedule before start'
        run.add_order(event['pickup'], event['dropoff'], event['payload_kg'], event['deadline_seconds'],
                      event['request_id'], event['order_id'], event['release_at'])
    for fault in spec['faults']:
        run.schedule_fault(fault['id'], fault['kind'], fault['at'], drone_id=fault['drone_id'])
    run.control('start', 1)
    peak_waiting, peak_busy = 0, 0
    for at in range(0, spec['max_sim_seconds'] + 1, spec['step_seconds']):
        clock[0] = at
        run.sync()
        snapshot = run._snapshot_current()
        peak_waiting = max(peak_waiting, snapshot['dispatch']['waiting_count'])
        peak_busy = max(peak_busy, snapshot['dispatch']['busy_drone_count'])
        if run.state == 'STOPPED': break
    assert run.end_reason == 'COMPLETED'
    ids = [j['id'] for j in run.jobs]
    assert len(ids) == len(set(ids))
    for d in run.scene['drones']:
        jobs = [j for j in run.jobs if j['drone_id'] == d['id']]
        assert all(a.get('flight_ended_at', a['return_at']) <= b['start'] for a,b in zip(jobs,jobs[1:]))
    assert run.metrics()['delivered'] + run.metrics()['failed'] + run.metrics()['rejected'] == len(spec['inputs'])
    behavior = {'snapshot': run._snapshot_current(), 'events': copy.deepcopy(run.events), 'inputs': copy.deepcopy(run.rolling['inputs'])}
    # Run identity and wall dates are provenance, not simulation observations.
    for key in ('id', 'created_at', 'started_at', 'ended_at'):
        behavior['snapshot'].pop(key, None)
    if store: store.save(run)
    return {'run_id': run.id, 'protocol': spec, 'protocol_fingerprint': digest(spec),
            'behavior_fingerprint': digest(behavior), 'metrics': run.metrics(), 'dispatch': snapshot['dispatch'],
            'end_time_seconds': run.elapsed, 'peak_waiting_orders': peak_waiting, 'peak_busy_drones': peak_busy,
            'behavior': behavior}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    store = DeliveryStore(output / 'dynamic.sqlite3')
    results, previous = [], {}
    try:
        for family, fleet, orders, fault in [('single',1,6,False), ('three',3,12,False),
            ('five-load',5,20,False), ('ten-load',10,30,False), ('five-fault',5,15,True)]:
            for method in ('shortest', 'nearest', 'distance_eta'):
                for repetition in range(2):
                    spec = protocol(fleet, orders, fault, method)
                    result = evaluate(spec, store)
                    key = family, method
                    assert key not in previous or previous[key] == result['behavior_fingerprint']
                    previous[key] = result['behavior_fingerprint']
                    results.append({'family': family, 'method': method, 'repetition': repetition, **result})
                    print(json.dumps({'family': family, 'method': method, 'repetition': repetition, 'run_id': result['run_id']}), flush=True)
    finally: store.close()
    (output / 'results.json').write_text(json.dumps({'format':'rolling-matrix-v1','results':results}, ensure_ascii=False, indent=2), encoding='utf8')
    sources = set(capture_build_info()['source_files']) | {'experiments/dynamic_dispatch.py', 'backend/tests/test_delivery_rolling.py',
        'frontend/src/services/deliveryRuntime.ts', 'frontend/src/services/historyReplay.ts',
        'frontend/src/components/LiveDeliveryControls.tsx', 'frontend/src/components/HistoryReplay.tsx',
        'frontend/src/components/DeliverySimulation.tsx', 'frontend/tests/rollingDispatch.test.mjs'}
    hashes = {}
    for source in sorted(sources):
        target = output / 'source' / source
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        hashes[source] = hashlib.sha256(Path(source).read_bytes()).hexdigest()
    (output / 'manifest.json').write_text(json.dumps({'source_files':hashes, 'build':capture_build_info(),
        'runs':len(results),'repeat_pairs':len(previous),'all_repeats_equal':True}, indent=2), encoding='utf8')
    print(json.dumps({'runs':len(results),'repeat_pairs':len(previous),'all_repeats_equal':True}))


if __name__ == '__main__': main()
