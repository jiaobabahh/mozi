"""Concurrency and simulation-time invariants; never contact any running server."""
import copy
from concurrent.futures import ThreadPoolExecutor
import tempfile
from pathlib import Path
from threading import Barrier
import unittest

from backend import delivery_api as api
from backend.delivery_benchmark import BenchmarkScenario, evaluate_strategy
from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
from experiments.multi_uav_baseline import make_document, assert_invariants


class MultiUavBaselineTests(unittest.TestCase):
    def run_fixture(self, count=2, orders=8, **kwargs):
        clock = [0.0]
        run = DeliveryRun(114, 22, clock=lambda: clock[0], scenario=make_document(count, orders), **kwargs)
        return run, clock

    def test_single_two_five_and_ten_aircraft_execute_parallel_nonoverlapping_jobs(self):
        for count in (1, 2, 5, 10):
            with self.subTest(count=count):
                run, clock = self.run_fixture(count, count * 3)
                run.control('start', 1)
                clock[0] = 5
                frame = run.snapshot()
                self.assertEqual(len({d['order_id'] for d in frame['drones']}), count)
                self.assertTrue(all(d['phase'] == '前往取货' for d in frame['drones']))
                assert_invariants(run)
                clock[0] = 10000
                end = run.snapshot()
                assert_invariants(run)
                self.assertEqual(end['metrics']['delivered'], count * 3)
                self.assertEqual(end['end_reason'], 'COMPLETED')
                clock[0] += 10000
                self.assertEqual(run.snapshot(), end)

    def test_returning_drone_reserves_new_order_after_return(self):
        run, clock = self.run_fixture(1, 1)
        run.control('start', 1)
        first = run.jobs[0]
        clock[0] = (first['delivered_at'] + first['return_at']) / 2
        self.assertEqual(run.snapshot()['drones'][0]['phase'], '返站中')
        run.add_order((100, 0), (300, 0), 1, 3600, 'arriving')
        self.assertGreaterEqual(run.jobs[-1]['start'], first['return_at'])
        self.assertEqual(run.snapshot()['drones'][0]['order_id'], first['id'])
        assert_invariants(run)

    def test_pause_rejects_new_dispatch_without_mutating_orders_or_resources(self):
        run, clock = self.run_fixture()
        run.add_order((100, 0), (300, 0), 1, 3600, 'retry')
        run.control('start', 1)
        clock[0] = 5
        run.control('pause')
        before = run.snapshot()
        self.assertEqual(run.add_order((100, 0), (300, 0), 1, 3600, 'retry'), run.commands['retry'][0])
        with self.assertRaisesRegex(ValueError, '暂停'):
            run.add_order((100, 0), (300, 0), 1, 3600, 'new')
        clock[0] = 50000
        self.assertEqual(run.snapshot(), before)
        run.control('resume', 1)
        run.add_order((100, 0), (300, 0), 1, 3600, 'new')
        self.assertEqual(len(run.orders), len(before['orders']) + 1)
        assert_invariants(run)

    def test_dynamic_release_five_and_ten_drones_repeats_all_strategies(self):
        for count in (5, 10):
            document = make_document(count, count * 4)
            schedule = [{'order_id': o['id'], 'released_at': i * 7} for i, o in enumerate(document['orders'])]
            spec = BenchmarkScenario(scenario_id=f'dynamic-{count}', document=document, release_schedule=schedule)
            before = copy.deepcopy(spec.model_dump(mode='json'))
            for method in ('shortest', 'nearest', 'distance_eta'):
                first = evaluate_strategy(spec, method, comparison_id='repeat')
                self.assertEqual(first, evaluate_strategy(spec, method, comparison_id='repeat'))
                self.assertEqual(first['metrics']['delivered_count'], count * 4)
                self.assertEqual(first['completion_status'], 'COMPLETED')
            self.assertEqual(spec.model_dump(mode='json'), before)

    def test_one_failure_does_not_move_or_cancel_other_aircraft_jobs(self):
        run, clock = self.run_fixture(5, 15)
        original = copy.deepcopy([j for j in run.jobs if j['drone_id'] != 'D01'])
        run.schedule_fault('one', 'DRONE_FAILURE', 10, drone_id='D01')
        run.control('start', 1)
        clock[0] = 11
        frame = run.snapshot()
        self.assertEqual(sum(bool(d.get('faulted')) for d in frame['drones']), 1)
        self.assertEqual(original, [j for j in run.jobs if j['drone_id'] != 'D01'])
        assert_invariants(run)
        clock[0] = 10000
        end = run.snapshot()
        self.assertEqual(end['metrics']['failed'], 3)
        self.assertEqual(end['metrics']['delivered'], 12)
        self.assertEqual(end['end_reason'], 'COMPLETED')
        assert_invariants(run)

    def test_simultaneous_fault_end_order_is_independent_of_dictionary_order(self):
        run, clock = self.run_fixture(2, 4)
        run.schedule_fault('A', 'DRONE_FAILURE', 10, drone_id='D02')
        run.schedule_fault('Z', 'DRONE_FAILURE', 10, drone_id='D01')
        run.control('start', 1)
        clock[0] = 11
        run.sync()
        record = run.to_record()
        record['emergencies'] = dict(reversed(list(record['emergencies'].items())))
        other_clock = [11.0]
        restored = DeliveryRun.from_record(record, clock=lambda: other_clock[0])
        clock[0] = other_clock[0] = 1000
        run.sync(); restored.sync()
        self.assertEqual(run.events, restored.events)
        self.assertEqual([e['drone_id'] for e in run.events if e['kind'] == 'EMERGENCY_ENDED'], ['D01', 'D02'])

    def test_milestones_at_same_time_have_stable_explicit_tuple_order(self):
        run, clock = self.run_fixture(2, 4)
        run.control('start', 1)
        clock[0] = 10000
        run.sync()
        emitted = [e for e in run.events if e['kind'] in ('DEPARTED', 'PICKUP', 'DELIVERING', 'DELIVERED', 'RETURNED')]
        self.assertEqual([(e['time'], e['kind'], e['order_id']) for e in emitted],
                         sorted((e['time'], e['kind'], e['order_id']) for e in emitted))
        assert_invariants(run)

    def test_rejected_orders_occupy_no_drone_or_future_queue(self):
        run, _ = self.run_fixture(2, 0)
        run.add_order((100, 0), (300, 0), 99, 3600, 'heavy')
        self.assertEqual(run.jobs, [])
        self.assertTrue(all(d['order_id'] is None for d in run.snapshot()['drones']))
        run.control('start', 1)
        self.assertEqual(run.snapshot()['end_reason'], 'COMPLETED')
        assert_invariants(run)

    def test_simultaneous_api_requests_for_one_order_are_idempotent(self):
        self.concurrent_requests(same=True)

    def test_simultaneous_api_requests_for_distinct_orders_do_not_overlap(self):
        self.concurrent_requests(same=False)

    def concurrent_requests(self, same):
        with tempfile.TemporaryDirectory() as directory:
            api.close_storage()
            api.initialize_storage(Path(directory) / 'isolated.sqlite3')
            try:
                run, _ = self.run_fixture(2, 0)
                api.register_run(run, 'baseline', {})
                barrier = Barrier(8)
                def submit(i):
                    barrier.wait()
                    key = 'same-order' if same else f'order-{i}'
                    return api.add_run_order(run.id, api.OrderRequest(pickup=(1000, 0), dropoff=(2000, 0), payload_kg=1, request_id=key))
                with ThreadPoolExecutor(max_workers=8) as pool:
                    results = list(pool.map(submit, range(8)))
                self.assertEqual(len(run.jobs), 1 if same else 8)
                self.assertEqual(len(run.orders), len(run.jobs))
                self.assertEqual(results[-1]['id'], run.id)
                assert_invariants(run)
            finally:
                api.close_storage()

    def test_fault_pause_restore_and_archive_preserve_ownership(self):
        run, clock = self.run_fixture(5, 10)
        run.schedule_fault('fault', 'DRONE_FAILURE', 10, drone_id='D01')
        run.control('start', 1)
        clock[0] = 5
        run.control('pause')
        before = run.snapshot()
        clock[0] += 500
        self.assertEqual(run.snapshot(), before)
        run.control('resume', 1)
        clock[0] += 6
        run.sync()
        self.assertEqual(sum(f['status'] == 'TRIGGERED' for f in run.faults), 1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'history.sqlite3'
            store = DeliveryStore(path)
            store.save(run); store.close()
            store = DeliveryStore(path)
            try:
                restored = DeliveryRun.from_record(store.get(run.id), clock=lambda: clock[0], recover=True)
                self.assertEqual(restored.state, 'PAUSED')
                assert_invariants(restored)
                self.assertGreater(store.history_detail(run.id)['recording']['frame_count'], 1)
                restored.control('resume', 1)
                clock[0] += 10000
                restored.sync(); assert_invariants(restored)
                self.assertEqual(restored.end_reason, 'COMPLETED')
            finally:
                store.close()
