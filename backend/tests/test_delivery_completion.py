"""Deterministic completion/clock/checkpoint tests; no wall-clock sleeping."""
import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from backend import delivery_api as api
from backend.delivery_runtime import DeliveryRun
from backend.tests.test_delivery_runtime import Clock


class CompletionTests(unittest.TestCase):
    def make_run(self, **kwargs):
        clock = Clock()
        return DeliveryRun(114.0579, 22.5431, clock=clock, **kwargs), clock

    def finish(self, run, clock):
        clock.advance(max(job['return_at'] for job in run.jobs) + 10000)
        return run.snapshot()

    def test_all_strategies_complete_at_return_and_never_advance_again(self):
        for method in ('shortest', 'nearest', 'distance_eta'):
            with self.subTest(method=method):
                run, clock = self.make_run(order_count=3, method=method)
                expected = max(job['return_at'] for job in run.jobs)
                run.control('start', 1)
                first = self.finish(run, clock)
                self.assertEqual((first['state'], first['end_reason']), ('STOPPED', 'COMPLETED'))
                self.assertEqual(first['time'], expected)
                self.assertEqual(first['metrics']['delivered'], 3)
                self.assertTrue(all(drone['order_id'] is None for drone in first['drones']))
                clock.advance(100000)
                self.assertEqual(run.snapshot(), first)
                self.assertEqual(first['events'][-1]['kind'], 'COMPLETED')
                self.assertEqual(sum(e['kind'] == 'COMPLETED' for e in first['events']), 1)

    def test_delivery_does_not_finish_a_drone_still_returning(self):
        run, clock = self.make_run(order_count=1)
        job = run.jobs[0]
        self.assertGreater(job['return_at'], job['delivered_at'])
        run.control('start', 1)
        clock.advance(job['delivered_at'])
        frame = run.snapshot()
        self.assertEqual(frame['metrics']['delivered'], 1)
        self.assertEqual(frame['state'], 'RUNNING')
        self.assertIsNone(frame['end_reason'])
        clock.advance(job['return_at'] - job['delivered_at'])
        frame = run.snapshot()
        self.assertEqual([e['kind'] for e in frame['events']][-2:], ['RETURNED', 'COMPLETED'])

    def test_pause_never_completes_from_wall_time_and_resume_works(self):
        run, clock = self.make_run(order_count=1)
        run.control('start', 1)
        clock.advance(1)
        run.control('pause')
        paused = run.snapshot()
        clock.advance(100000)
        self.assertEqual(run.snapshot(), paused)
        self.assertEqual(paused['state'], 'PAUSED')
        run.control('resume')
        frame = self.finish(run, clock)
        self.assertEqual(frame['end_reason'], 'COMPLETED')

    def test_zero_order_stream_waits_for_first_order(self):
        run, clock = self.make_run()
        run.control('start', 1)
        clock.advance(20)
        frame = run.snapshot()
        self.assertEqual((frame['state'], frame['time']), ('RUNNING', 20))
        self.assertEqual(frame['metrics']['delivered'], 0)
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        self.assertEqual(self.finish(run, clock)['end_reason'], 'COMPLETED')

    def test_all_rejected_is_terminal_but_not_delivered(self):
        run, _ = self.make_run()
        for _ in range(2):
            run.add_order((0, 0), (100, 100), 99, 3600)
        run.control('start', 1)
        frame = run.snapshot()
        self.assertEqual((frame['state'], frame['time']), ('STOPPED', 0))
        self.assertEqual(frame['end_reason'], 'COMPLETED')
        self.assertEqual((frame['metrics']['delivered'], frame['metrics']['rejected']), (0, 2))

    def test_partial_rejection_does_not_change_completion_or_delivery_counts(self):
        run, clock = self.make_run(order_count=1)
        run.add_order((0, 0), (100, 100), 99, 3600)
        run.control('start', 1)
        frame = self.finish(run, clock)
        self.assertEqual((frame['metrics']['delivered'], frame['metrics']['rejected']), (1, 1))
        self.assertEqual(frame['end_reason'], 'COMPLETED')

    def test_failed_outcome_never_becomes_delivered_and_flight_must_still_end(self):
        run, clock = self.make_run(order_count=1)
        # Fault-injected checkpoint outcome. The current simulation has no public
        # in-flight failure command; recognizing a failure must not create success.
        run.orders[0].update(outcome='FAILED', failed_at=0)
        run.control('start', 1)
        clock.advance(run.jobs[0]['delivered_at'])
        self.assertEqual(run.snapshot()['state'], 'RUNNING')
        frame = self.finish(run, clock)
        self.assertEqual((frame['metrics']['delivered'], frame['metrics']['failed']), (0, 1))
        self.assertEqual(frame['orders'][0]['state'], '已失败')
        self.assertFalse(any(e['kind'] == 'DELIVERED' for e in frame['events']))

    def test_temporarily_empty_orders_cannot_finish_an_orphaned_flight(self):
        run, clock = self.make_run(order_count=1)
        orders = run.orders
        run.control('start', 1)
        run.orders = []
        clock.advance(10)
        self.assertEqual(run.snapshot()['state'], 'RUNNING')
        run.orders = orders
        self.assertEqual(self.finish(run, clock)['end_reason'], 'COMPLETED')

    def test_accepted_order_without_a_dispatch_is_pending_not_rejected(self):
        run, clock = self.make_run(order_count=1)
        run.jobs = []
        run.control('start', 1)
        clock.advance(100000)
        frame = run.snapshot()
        self.assertEqual(frame['state'], 'RUNNING')
        self.assertEqual(frame['orders'][0]['state'], '等待调度')
        self.assertEqual(frame['metrics']['rejected'], 0)

    def test_pending_release_survives_idle_gap_and_idempotent_order_retry(self):
        run, clock = self.make_run(pending_order_count=2)
        run.control('start', 1)
        args = ((-3400, 100), (-3200, 500), 1, 3600, 'release-one')
        run.add_order(*args)
        run.add_order(*args)
        self.assertEqual(run.pending_order_count, 1)
        clock.advance(run.jobs[0]['return_at'] + 5000)
        self.assertEqual(run.snapshot()['state'], 'RUNNING')
        run.add_order((-3400, 100), (-3200, 600), 1, 3600, 'release-two')
        self.assertEqual(run.pending_order_count, 0)
        self.assertEqual(self.finish(run, clock)['end_reason'], 'COMPLETED')

    def test_queued_task_and_late_milestone_are_completion_barriers(self):
        run, clock = self.make_run()
        run.scene['drones'] = run.scene['drones'][:1]
        for _ in range(2):
            run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        run.control('start', 1)
        clock.advance(run.jobs[0]['return_at'])
        self.assertEqual(run.snapshot()['state'], 'RUNNING')
        # A delayed milestone must be drained even in a malformed/legacy schedule
        # whose last return timestamp is not its latest event timestamp.
        run.jobs[-1]['depart_at'] = run.jobs[-1]['return_at'] + 50
        clock.value = run.jobs[-1]['return_at']
        self.assertEqual(run.snapshot()['state'], 'RUNNING')
        clock.advance(50)
        frame = run.snapshot()
        self.assertEqual(frame['events'][-2]['kind'], 'DELIVERING')
        self.assertEqual(frame['end_reason'], 'COMPLETED')

    def test_blocked_and_paused_imports_are_not_completed_until_resumed(self):
        run, clock = self.make_run(order_count=1)
        run.elapsed = run.jobs[0]['return_at']
        run.state, run.blocked = 'PAUSED', True
        clock.advance(100000)
        self.assertEqual(run.snapshot()['state'], 'PAUSED')
        with self.assertRaises(ValueError):
            run.control('resume')
        run.blocked = False
        self.assertEqual(run.snapshot()['state'], 'PAUSED')
        run.control('resume')
        self.assertEqual(run.snapshot()['end_reason'], 'COMPLETED')

    def test_manual_stop_is_idempotent_and_cannot_become_natural_completion(self):
        run, clock = self.make_run(order_count=1)
        run.control('start', 1)
        clock.advance(2)
        run.control('stop')
        frame = run.snapshot()
        clock.advance(100000)
        run.control('stop')
        self.assertEqual(run.snapshot(), frame)
        self.assertEqual(frame['end_reason'], 'MANUAL')
        self.assertEqual(frame['metrics']['delivered'], 0)
        with self.assertRaises(ValueError):
            run.control('resume')

    def test_stop_racing_with_natural_completion_preserves_original_reason(self):
        run, clock = self.make_run(order_count=1)
        run.control('start', 1)
        clock.advance(run.jobs[0]['return_at'] + 100)
        run.control('stop')
        run.control('stop')
        self.assertEqual(run.end_reason, 'COMPLETED')
        self.assertEqual(sum(e['kind'] == 'COMPLETED' for e in run.events), 1)

    def test_legacy_stopped_record_is_not_reclassified_as_success(self):
        run, clock = self.make_run(order_count=1)
        run.control('stop')
        record = run.to_record()
        record.pop('end_reason')
        record.pop('pending_order_count')
        restored = DeliveryRun.from_record(record, clock=clock, recover=True)
        self.assertEqual(restored.state, 'STOPPED')
        self.assertIsNone(restored.end_reason)
        restored.control('stop')
        self.assertIsNone(restored.end_reason)

    def test_checkpoint_preserves_pending_releases(self):
        run, clock = self.make_run(pending_order_count=2)
        run.control('start', 1)
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        restored = DeliveryRun.from_record(run.to_record(), clock=clock, recover=True)
        self.assertEqual((restored.state, restored.pending_order_count), ('PAUSED', 1))
        restored.control('resume')
        clock.advance(100000)
        self.assertEqual(restored.snapshot()['state'], 'RUNNING')


class CompletionPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'completion.sqlite3'
        api.close_storage()
        api.initialize_storage(self.path)
        self.clock = Clock()
        self.run = DeliveryRun(114.0579, 22.5431, order_count=1, clock=self.clock)
        api.runs[self.run.id] = self.run

    def tearDown(self):
        api.close_storage()
        self.directory.cleanup()

    def test_background_checkpoint_finishes_once_and_restart_retains_terminal_snapshot(self):
        self.run.control('start', 1)
        self.clock.advance(self.run.jobs[0]['return_at'] + 100)
        api.checkpoint_runs()
        original = api.run_snapshot(self.run.id)
        self.assertEqual(original['end_reason'], 'COMPLETED')
        with patch.object(api.store, 'save') as save:
            api.checkpoint_runs()
            save.assert_not_called()
        run_id = self.run.id
        api.close_storage()
        api.initialize_storage(self.path)
        restored = api.run_snapshot(run_id)
        for key in ('state', 'end_reason', 'time', 'metrics', 'orders', 'drones', 'events'):
            self.assertEqual(original[key], restored[key], key)
        stopped = api.control_run(run_id, api.ControlRequest(action='stop'))
        self.assertEqual(stopped['events'], restored['events'])
        self.assertEqual(api.list_runs()['runs'][0]['end_reason'], 'COMPLETED')

    def test_failed_terminal_checkpoint_rolls_back_and_retry_finishes_only_once(self):
        self.run.control('start', 1)
        self.clock.advance(self.run.jobs[0]['return_at'] + 100)
        before = copy.deepcopy(self.run.events)
        with patch.object(api.store, 'save', side_effect=sqlite3.OperationalError('test full disk')), self.assertLogs(api.logger.name, level='ERROR'):
            with self.assertRaises(HTTPException) as caught:
                api.run_snapshot(self.run.id)
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(self.run.state, 'RUNNING')
        self.assertIsNone(self.run.end_reason)
        self.assertEqual(self.run.events, before)
        retried = api.run_snapshot(self.run.id)
        self.assertEqual(retried['end_reason'], 'COMPLETED')
        self.assertEqual(sum(e['kind'] == 'COMPLETED' for e in retried['events']), 1)
