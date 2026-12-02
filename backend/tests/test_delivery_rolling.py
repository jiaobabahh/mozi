"""Explicit rolling protocol: controlled clocks, no live ports or sleeping."""
import copy
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
from backend.experiment_export import build_export
from backend import delivery_api as api
from experiments.multi_uav_baseline import make_document, assert_invariants


class RollingTests(unittest.TestCase):
    def make(self, drones=1, orders=0, **kwargs):
        clock = [0.0]
        run = DeliveryRun(114, 22, clock=lambda: clock[0], scenario=make_document(drones, orders),
                          dispatch_mode='rolling', **kwargs)
        return run, clock

    def submit(self, run, name, at=None, **kwargs):
        return run.add_order((1000, 0), (2000, 0), 1, 3600, request_id=name, order_id=name, release_at=at, **kwargs)

    def finish(self, run, clock):
        clock[0] += 20000
        frame = run.snapshot()
        self.assertEqual(frame['state'], 'STOPPED')
        assert_invariants(run)
        return frame

    def test_single_busy_order_waits_and_is_only_assigned_after_return(self):
        run, clock = self.make()
        self.submit(run, 'A', 0); self.submit(run, 'B', 10)
        run.control('start', 1)
        clock[0] = 20
        s = run.snapshot()
        self.assertEqual((len(run.jobs), s['dispatch']['waiting_count'], s['metrics']['rejected']), (1, 1, 0))
        self.assertEqual(s['orders'][1]['state'], '等待调度')
        self.assertFalse(s['orders'][1]['accepted'])
        clock[0] = 300
        self.assertEqual(run.snapshot()['drones'][0]['phase'], '返站中')
        self.assertEqual(len(run.jobs), 1)
        clock[0] = 460
        s = run.snapshot()
        self.assertEqual(len(run.jobs), 2)
        self.assertEqual(run.jobs[1]['start'], 460)
        self.assertEqual(s['orders'][1]['start_wait_seconds'], 450)
        self.assertEqual(s['dispatch']['waiting_count'], 0)
        self.assertEqual(self.finish(run, clock)['metrics']['delivered'], 2)

    def test_three_five_ten_aircraft_under_sustained_dynamic_load(self):
        for size in (3, 5, 10):
            with self.subTest(size=size):
                run, clock = self.make(size)
                for i in range(size * 3): self.submit(run, f'O{i:03}', (i // size) * 20)
                run.control('start', 1)
                clock[0] = 45
                s = run.snapshot()
                self.assertEqual(len(run.jobs), size)
                self.assertEqual(s['dispatch']['waiting_count'], size * 2)
                self.assertEqual(s['dispatch']['busy_drone_count'], size)
                self.assertEqual(self.finish(run, clock)['metrics']['delivered'], size * 3)

    def test_paused_submission_is_persisted_but_never_arrives_or_dispatches(self):
        run, clock = self.make()
        run.control('start', 1)
        clock[0] = 5
        run.control('pause')
        self.submit(run, 'P', 5)
        self.assertEqual(run.orders, [])
        self.assertEqual(run.jobs, [])
        self.assertEqual(run.pending_order_count, 1)
        clock[0] = 1000
        run.sync()
        self.assertEqual(run.elapsed, 5)
        self.assertEqual(run.orders, [])
        run.control('resume', 1)
        self.assertEqual(run.orders[0]['created_at'], 5)
        self.assertEqual(run.jobs[0]['start'], 5)

    def test_same_time_fifo_is_input_sequence_not_lexical_order_id(self):
        run, clock = self.make()
        self.submit(run, 'Z', 10); self.submit(run, 'A', 10); self.submit(run, 'M', 10)
        run.control('start', 1)
        self.finish(run, clock)
        self.assertEqual([e['order_id'] for e in run.events if e['kind'] == 'ASSIGNED'], ['Z', 'A', 'M'])

    def test_repeated_requests_and_duplicate_order_ids_do_not_change_queue(self):
        run, clock = self.make()
        self.submit(run, 'A')
        run.control('start', 1)
        clock[0] = 5
        self.assertEqual(self.submit(run, 'A'), 'A')
        self.assertEqual(len(run.rolling['inputs']), 1)
        with self.assertRaises(ValueError):
            run.add_order((0, 0), (10, 0), 2, 3600, 'A')
        with self.assertRaises(ValueError):
            run.add_order((0, 0), (10, 0), 1, 3600, 'different', 'A')
        self.finish(run, clock)
        self.assertEqual(self.submit(run, 'A'), 'A')
        with self.assertRaises(ValueError): self.submit(run, 'B')

    def test_expired_overweight_and_unreachable_are_terminal_not_waiting(self):
        run, clock = self.make()
        self.submit(run, 'expired', 10, deadline_at=9)
        run.add_order((100, 0), (200, 0), 99, 3600, 'heavy', 'heavy', release_at=10)
        # Existing planner's invalid endpoint is used, not a fake exception.
        from algorithms.city_delivery import Block, VisibilityPlanner
        run.planner = VisibilityPlanner([Block(4000, 0, 200)])
        run.add_order((4000, 0), (4500, 0), 1, 3600, 'blocked', 'blocked', release_at=10)
        run.control('start', 1)
        s = self.finish(run, clock)
        self.assertEqual(s['metrics']['rejected'], 3)
        self.assertEqual(s['metrics']['delivered'], 0)
        self.assertEqual(s['dispatch']['waiting_count'], 0)

    def test_future_arrival_prevents_early_completion_and_empty_run_waits_first_input(self):
        run, clock = self.make()
        run.control('start', 1)
        clock[0] = 100
        self.assertEqual(run.snapshot()['state'], 'RUNNING')
        self.submit(run, 'later', 1000)
        clock[0] = 999
        self.assertEqual(run.snapshot()['orders'], [])
        self.assertEqual(run.state, 'RUNNING')
        self.assertEqual(self.finish(run, clock)['metrics']['delivered'], 1)

    def test_failure_never_transfers_failed_task_but_waiting_orders_use_healthy_drone(self):
        run, clock = self.make(2)
        for i in range(6): self.submit(run, f'O{i}', 0)
        run.schedule_fault('F', 'DRONE_FAILURE', 10, drone_id='D01')
        run.control('start', 1)
        s = self.finish(run, clock)
        self.assertEqual((s['metrics']['failed'], s['metrics']['delivered']), (1, 5))
        self.assertTrue(all(j['drone_id'] == 'D02' for j in run.jobs[2:]))
        self.assertEqual(sum(e['kind'] == 'ASSIGNED' and e['order_id'] == 'O0' for e in run.events), 1)

    def test_large_jump_matches_small_reads_and_no_polling_decisions(self):
        one, a = self.make(3); two, b = self.make(3)
        for run in (one, two):
            for i in range(9): self.submit(run, f'O{i}', (i // 3) * 10)
            run.control('start', 1)
        for t in range(1, 1500):
            b[0] = t
            two.sync()
        a[0] = 1499
        one.sync()
        self.assertEqual(one.events, two.events)
        self.assertEqual(one.jobs, two.jobs)
        before = copy.deepcopy(one.events)
        for _ in range(5): one.snapshot()
        self.assertEqual(one.events, before)

    def test_pause_resume_keeps_arrival_order_and_original_deadlines(self):
        run, clock = self.make()
        for i in range(3): self.submit(run, f'O{i}', 10)
        run.control('start', 1)
        clock[0] = 5
        run.control('pause'); clock[0] = 1005; run.sync(); run.control('resume', 1)
        self.finish(run, clock)
        self.assertEqual([o['arrival_sequence'] for o in run.orders], [1, 2, 3])
        self.assertEqual({o['deadline_at'] for o in run.orders}, {3610})

    def test_checkpoint_restart_preserves_inputs_waiting_and_future_work(self):
        run, clock = self.make(1)
        self.submit(run, 'A', 0); self.submit(run, 'B', 10); self.submit(run, 'C', 1000)
        run.control('start', 1); clock[0] = 20; run.sync()
        with tempfile.TemporaryDirectory() as d:
            store = DeliveryStore(Path(d) / 'rolling.sqlite3')
            store.save(run); store.close()
            store = DeliveryStore(Path(d) / 'rolling.sqlite3')
            try:
                restored = DeliveryRun.from_record(store.get(run.id), clock=lambda: clock[0], recover=True)
                self.assertEqual(restored.state, 'PAUSED')
                self.assertEqual(restored.rolling, run.rolling)
                self.assertEqual(restored.orders, run.orders)
                restored.control('resume', 1)
                clock[0] = 20000
                restored.sync(); run.sync()
                self.assertEqual(restored.jobs, run.jobs)
                self.assertEqual(restored.metrics(), run.metrics())
                self.assertEqual(restored.end_reason, 'COMPLETED')
                from experiments.dynamic_dispatch import replay_input_trace
                replayed = replay_input_trace(restored.to_record())
                self.assertEqual(replayed.events, restored.events)
                self.assertEqual(replayed.jobs, restored.jobs)
            finally: store.close()

    def test_manual_stop_cancels_waiting_and_future_without_fake_rejections(self):
        run, _ = self.make()
        self.submit(run, 'A', 0); self.submit(run, 'B', 0); self.submit(run, 'C', 2000)
        run.control('start', 1); run.control('stop')
        self.assertEqual(run.pending_order_count, 0)
        self.assertEqual(run.orders[1]['dispatch_status'], 'STOPPED')
        self.assertEqual(run.metrics()['rejected'], 0)
        self.assertEqual(run.metrics()['delivered'], 0)
        self.assertEqual(len(run.rolling['inputs']), 3)
        self.assertEqual(run.events[-1]['control']['action'], 'stop')

    def test_export_preserves_complete_inputs_decisions_waiting_checkpoints_and_units(self):
        run, clock = self.make()
        self.submit(run, 'A', 0); self.submit(run, 'B', 10)
        run.control('start', 1); clock[0] = 20; run.sync()
        with tempfile.TemporaryDirectory() as d:
            store = DeliveryStore(Path(d) / 'export.sqlite3')
            try:
                store.save(run)
                artifact = build_export(store, run.id, 'json')
                doc = json.loads(b''.join(artifact.chunks()))
                self.assertEqual(len(doc['configuration']['input_events']), 2)
                self.assertTrue(any(e.get('decision', {}).get('outcome') == 'WAITING' for e in doc['events']))
                self.assertTrue(any(o.get('dispatch_status') == 'WAITING' for f in doc['checkpoints'] for o in f['order_changes']))
                self.assertEqual(doc['metrics']['rejected'], 0)
                artifact = build_export(store, run.id, 'zip')
                with zipfile.ZipFile(io.BytesIO(b''.join(artifact.chunks()))) as z:
                    rows = list(csv.DictReader(io.StringIO(z.read('dispatch_inputs.csv').decode('utf-8-sig'))))
                    self.assertEqual(len(rows), 2)
                    self.assertIn('release_sim_seconds', rows[0])
                    decisions = list(csv.DictReader(io.StringIO(z.read('dispatch_decisions.csv').decode('utf-8-sig'))))
                    self.assertEqual(len(decisions), sum(e['kind'] == 'DISPATCH_DECISION' for e in run.events))
            finally: store.close()

    def test_api_modes_schedule_validation_and_paused_input(self):
        with tempfile.TemporaryDirectory() as d:
            api.close_storage(); store = api.initialize_storage(Path(d) / 'api.sqlite3')
            try:
                document = make_document(1, 2)
                saved, _ = store.workbench_create('scenario', 'S', document, {'document': document})
                request = api.RunRequest(scenario_id=saved['id'], request_id='rolling', dispatch_mode='rolling',
                    release_schedule=[{'order_id': o['id'], 'released_at': i * 100} for i, o in enumerate(document['orders'])])
                result = api.create_run(request)
                self.assertEqual(result['dispatch']['future_count'], 2)
                self.assertEqual(api.create_run(request)['id'], result['id'])
                run = api.get_run(result['id'])
                run.clock = lambda: 0; run.anchor = 0
                api.control_run(run.id, api.ControlRequest(action='start', speed=1))
                api.control_run(run.id, api.ControlRequest(action='pause'))
                order = api.OrderRequest(request_id='P', order_id='P', pickup=(100,0), dropoff=(200,0), payload_kg=1, release_at=0)
                state = api.add_run_order(run.id, order)
                self.assertEqual(state['dispatch']['future_count'], 2)
                self.assertEqual(len(run.jobs), 1)
                imported = api.import_scene(api.ImportRequest(request_id='import', scene=run.export()))
                self.assertEqual(imported['dispatch_mode'], 'rolling')
            finally: api.close_storage()

    def test_complete_external_trace_reproduces_events_not_just_final_metrics(self):
        from experiments.dynamic_dispatch import replay_input_trace
        run, clock = self.make(3)
        for i in range(9): self.submit(run, f'O{i}', (i // 3) * 20)
        run.schedule_fault('F', 'DRONE_FAILURE', 50, drone_id='D01')
        run.control('start', 10)
        clock[0] = 1.5; run.control('pause')
        self.submit(run, 'PAUSED')
        clock[0] = 100; run.control('resume', 30)
        self.finish(run, clock)
        replayed = replay_input_trace(run.to_record())
        self.assertEqual(replayed.events, run.events)
        self.assertEqual(replayed.jobs, run.jobs)
        self.assertEqual(replayed.orders, run.orders)
        self.assertEqual(replayed.metrics(), run.metrics())

    def test_terminal_live_reads_do_not_rewrite_rolling_or_legacy_archives(self):
        with tempfile.TemporaryDirectory() as d:
            api.close_storage(); store = api.initialize_storage(Path(d) / 'readonly.sqlite3')
            try:
                for mode in ('reserved', 'rolling'):
                    created = api.create_run(api.RunRequest(order_count=0, request_id=mode, dispatch_mode=mode))
                    api.control_run(created['id'], api.ControlRequest(action='stop'))
                    before = store.db.execute('SELECT * FROM delivery_runs WHERE id=?', (created['id'],)).fetchone()
                    run = api.get_run(created['id'])
                    for revision in (-1, run.revision):
                        state = api.run_snapshot(run.id, revision)
                        self.assertEqual(state['state'], 'STOPPED')
                        self.assertEqual(state['time'], 0)
                    after = store.db.execute('SELECT * FROM delivery_runs WHERE id=?', (created['id'],)).fetchone()
                    self.assertEqual(before, after)
            finally: api.close_storage()


if __name__ == '__main__': unittest.main()
