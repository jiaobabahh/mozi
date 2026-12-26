"""Replay, restart and transaction boundaries of the server-owned simulation runs."""

import gc
import sqlite3
import tempfile
import unittest
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from fastapi import HTTPException

from backend import delivery_api as api
from backend.delivery_runtime import DeliveryRun


class RunLifetimeTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / 'isolated.sqlite3'
        self.addCleanup(api.close_storage)
        self.restart()

    def restart(self):
        api.close_storage()
        api.initialize_storage(self.path)

    def test_idle_reads_export_and_create_retry_preserve_time_and_archive_order(self):
        for state in ('READY', 'PAUSED'):
            with self.subTest(state=state):
                request = api.RunRequest(request_id=state, dispatch_mode='rolling', order_count=1)
                original = api.create_run(request)
                key = original['id']
                if state == 'PAUSED':
                    api.control_run(key, api.ControlRequest(action='start'))
                    original = api.control_run(key, api.ControlRequest(action='pause'))
                api.create_run(api.RunRequest(request_id='other-' + state, order_count=0))
                self.restart()
                history = api.list_runs()
                before = api.store.db.total_changes
                for _ in range(10):
                    frame = api.run_snapshot(key, original['revision'])
                    self.assertNotIn('plan', frame)
                    self.assertEqual(frame['persistence'], original['persistence'])
                self.assertEqual(
                    api.export_run(key)['checkpoint']['saved_at'], original['persistence']['saved_at']
                )
                self.assertEqual(api.create_run(request)['persistence'], original['persistence'])
                self.assertEqual(api.store.db.total_changes, before)
                self.assertEqual(api.list_runs(), history)

    def test_poll_persists_pending_frames_and_explicit_save_still_writes(self):
        key = api.create_run(api.RunRequest(request_id='dirty', order_count=0))['id']
        run = api.get_run(key)
        run.control('pause')
        with patch.object(api.store, 'save', wraps=api.store.save) as writes:
            self.assertEqual(api.run_snapshot(key)['state'], 'PAUSED')
            self.assertEqual(api.store.get(key)['state'], 'PAUSED')
            api.run_snapshot(key)
            self.assertEqual(writes.call_count, 1)
            api.save_run(key)
            self.assertEqual(writes.call_count, 2)

    def test_retry_after_stop_preserves_the_original_archive(self):
        create = api.RunRequest(order_count=0, request_id='stopped')
        key = api.create_run(create)['id']
        api.control_run(key, api.ControlRequest(action='stop'))
        self.restart()
        archive = api.store.get(key)
        with patch.object(api.store, 'save', wraps=api.store.save) as writes:
            self.assertEqual(key, api.create_run(create)['id'])
            self.assertEqual('STOPPED', api.run_snapshot(key)['state'])
            self.assertIn('actions', api.export_run(key))
            writes.assert_not_called()
        self.assertEqual(archive, api.store.get(key))

    def test_terminal_runs_release_memory_but_keep_durable_keys_and_reopen_on_demand(self):
        requests = [api.RunRequest(request_id=f'archive-{i}', order_count=0) for i in range(5)]
        refs, snapshots = [], []
        for request in requests:
            key = api.create_run(request)['id']
            refs.append(weakref.ref(api.get_run(key)))
            snapshots.append(api.control_run(key, api.ControlRequest(action='stop')))
        gc.collect()
        self.assertFalse(api.runs)
        self.assertFalse(api.creation_keys)
        self.assertTrue(all(ref() is None for ref in refs))
        for request, snapshot in zip(requests, snapshots):
            self.assertEqual(api.create_run(request)['id'], snapshot['id'])
            self.assertEqual(api.run_snapshot(snapshot['id'])['persistence'], snapshot['persistence'])
        self.assertFalse(api.runs)
        self.assertEqual(len(api.list_runs()['runs']), len(requests))

    def test_terminal_reference_is_shared_by_inflight_readers_but_rejected_after_restart(self):
        key = api.create_run(api.RunRequest(request_id='still-reading', order_count=0))['id']
        reader = api.get_run(key)
        stopped = api.control_run(key, api.ControlRequest(action='stop'))
        self.assertNotIn(key, api.runs)
        self.assertIs(reader, api.get_run(key))
        self.assertEqual(api.registry.read(reader)['persistence'], stopped['persistence'])
        self.restart()
        with self.assertRaises(HTTPException) as stale:
            api.persisted_response(reader)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(api.run_snapshot(key)['persistence'], stopped['persistence'])

    def test_failed_stop_keeps_its_slot_until_the_transaction_has_settled(self):
        key = api.create_run(api.RunRequest(request_id='last-slot', order_count=0))['id']
        arrival, resume = Event(), Event()
        extra = api.RunRequest(request_id='extra-slot', order_count=0)
        save = api.store.save

        def interrupted(run, *args):
            if run.id != key:
                return save(run, *args)
            arrival.set()
            if not resume.wait(5):
                raise TimeoutError('stop did not resume')
            raise sqlite3.OperationalError('temporary failure')

        with (
            patch('backend.delivery_registry.ACTIVE_LIMIT', 1),
            patch.object(api.store, 'save', side_effect=interrupted),
            self.assertLogs(api.logger.name, level='ERROR'),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            failed = pool.submit(api.control_run, key, api.ControlRequest(action='stop'))
            try:
                self.assertTrue(arrival.wait(5))
                with self.assertRaises(HTTPException) as conflict:
                    api.create_run(extra)
                self.assertEqual(409, conflict.exception.status_code)
            finally:
                resume.set()
            with self.assertRaises(HTTPException) as error:
                failed.result()
            self.assertEqual(503, error.exception.status_code)
        self.assertEqual(api.get_run(key).state, 'READY')
        self.assertEqual(set(api.runs), {key})
        self.assertIsNone(api.store.creation('create:extra-slot'))
        api.control_run(key, api.ControlRequest(action='stop'))
        self.assertEqual(api.create_run(extra)['state'], 'READY')

    def test_import_retry_does_not_rewrite_a_stopped_run(self):
        request = api.ImportRequest(request_id='import', scene=DeliveryRun(114, 22, order_count=0).export())
        key = api.import_scene(request)['id']
        stopped = api.control_run(key, api.ControlRequest(action='stop'))
        self.restart()
        repeated = api.import_scene(request)
        self.assertEqual(key, repeated['id'])
        self.assertEqual(stopped['persistence'], repeated['persistence'])

    def test_concurrent_stop_and_a_retry_after_restart_commit_one_terminal_record(self):
        key = api.create_run(api.RunRequest(request_id='stop-once', order_count=0))['id']
        request = api.ControlRequest(action='stop')
        with patch.object(api.store, 'save', wraps=api.store.save) as writes:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: api.control_run(key, request), range(4)))
            self.assertEqual(1, writes.call_count)
        self.restart()
        repeated = api.control_run(key, request)
        for result in results:
            self.assertEqual('STOPPED', result['state'])
            self.assertEqual(result['events'], repeated['events'])
            self.assertEqual(result['persistence'], repeated['persistence'])
        with self.assertRaises(HTTPException) as failure:
            api.control_run(key, api.ControlRequest(action='resume'))
        self.assertEqual(409, failure.exception.status_code)

    def test_export_does_not_advance_the_clock_after_the_checkpoint(self):
        tick = iter(range(100)).__next__
        run = DeliveryRun(114, 22, order_count=0, clock=tick)
        api.register_run(run, 'clock', {})
        api.control_run(run.id, api.ControlRequest(action='start', speed=1))
        scene = api.export_run(run.id)
        saved = api.store.get(run.id)
        self.assertEqual(saved['elapsed'], scene['time'])
        self.assertEqual(saved['elapsed'], run.elapsed)

    def test_checkpoint_export_and_storage_contain_the_same_clock(self):
        run = DeliveryRun(114, 22, order_count=0, dispatch_mode='rolling', clock=iter(range(100)).__next__)
        api.register_run(run, 'rolling', {})
        api.control_run(run.id, api.ControlRequest(action='start', speed=1))
        payload = api.export_run(run.id)['checkpoint']
        saved = api.store.get(run.id)
        self.assertEqual((saved['elapsed'], saved['saved_at']), (payload['elapsed'], payload['saved_at']))

    def test_poll_that_releases_an_order_includes_its_new_plan_immediately(self):
        clock = [0]
        run = DeliveryRun(114, 22, order_count=0, dispatch_mode='rolling', clock=lambda: clock[0])
        run.add_order((-3400, 100), (-3200, 500), 1, 3600, order_id='later', release_at=10)
        api.register_run(run, 'schedule', {})
        started = api.control_run(run.id, api.ControlRequest(action='start', speed=1))
        self.assertNotIn('plan', api.run_snapshot(run.id, started['revision']))
        clock[0] = 11
        released = api.run_snapshot(run.id, started['revision'])
        self.assertGreater(released['revision'], started['revision'])
        self.assertEqual(['later'], [order['id'] for order in released['orders']])
        self.assertIn('plan', released, 'The first frame with a new revision must carry the plan')
        self.assertNotIn('plan', api.run_snapshot(run.id, released['revision']))

    def test_stale_run_reference_cannot_change_a_reopened_database(self):
        key = api.create_run(api.RunRequest(request_id='restart', order_count=0))['id']
        old = api.get_run(key)
        self.restart()
        self.assertIsNot(old, api.get_run(key))
        with self.assertRaises(HTTPException) as rejected:
            api.persisted_response(old, lambda: old.control('start'))
        self.assertEqual(rejected.exception.status_code, 409)
        self.assertEqual('READY', api.store.get(key)['state'])

    def test_unexpected_failure_restores_in_memory_identity_clock_and_history(self):
        key = api.create_run(api.RunRequest(request_id='rollback', order_count=0))['id']
        run = api.get_run(key)
        old = run.to_record()
        lock, anchor = run.lock, run.anchor

        def fail():
            run.control('start', 2)
            raise RuntimeError('work interrupted')

        with self.assertRaisesRegex(RuntimeError, 'work interrupted'):
            api.persisted_response(run, fail)
        self.assertIs(run, api.get_run(key))
        self.assertIs(lock, run.lock)
        self.assertEqual(anchor, run.anchor)
        self.assertEqual(old, run.to_record())

    def test_registration_failure_exposes_neither_a_run_nor_a_key(self):
        request = api.RunRequest(request_id='retry', order_count=0)
        with (
            patch.object(api.store, 'save', side_effect=sqlite3.OperationalError('temporary')),
            self.assertLogs(api.logger.name, level='ERROR'),
            self.assertRaises(HTTPException) as failure,
        ):
            api.create_run(request)
        self.assertEqual(failure.exception.status_code, 503)
        self.assertFalse(api.runs)
        self.assertFalse(api.creation_keys)
        self.assertIsNone(api.store.creation('create:retry'))
        self.assertEqual('READY', api.create_run(request)['state'])

    def test_repeated_submissions_have_one_owner_and_reject_conflicting_content(self):
        request = api.RunRequest(request_id='concurrent', order_count=0)
        with ThreadPoolExecutor(max_workers=5) as pool:
            ids = {snapshot['id'] for snapshot in pool.map(api.create_run, [request] * 8)}
        self.assertEqual(len(ids), 1)
        self.assertEqual(ids, set(api.runs))
        self.restart()
        with self.assertRaises(HTTPException) as failure:
            api.create_run(request.model_copy(update={'seed': 7}))
        self.assertEqual(failure.exception.status_code, 409)
        self.assertEqual(1, len(api.list_runs()['runs']))

    def test_malformed_scene_cannot_reserve_an_import_key(self):
        scene = DeliveryRun(114, 22, order_count=0).export()
        invalid = {**scene, 'actions': [dict(kind='zone', id='Z', time=12)], 'time': 1}
        with self.assertRaises(HTTPException) as failure:
            api.import_scene(api.ImportRequest(request_id='fix', scene=invalid))
        self.assertEqual(failure.exception.status_code, 422)
        self.assertIsNone(api.store.creation('scene:fix'))
        self.assertFalse(api.runs)
        self.assertEqual(
            'PAUSED', api.import_scene(api.ImportRequest(request_id='fix', scene=scene))['state']
        )
