import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from backend import delivery_api as api
from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
from backend.tests.test_delivery_runtime import Clock


class DeliveryStorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'delivery.sqlite3'
        api.close_storage()
        api.initialize_storage(self.path)

    def tearDown(self):
        api.close_storage()
        self.directory.cleanup()

    def restart(self):
        api.close_storage()
        api.initialize_storage(self.path)

    def test_restart_preserves_exact_schedule_position_battery_and_pauses_clock(self):
        clock = Clock()
        run = DeliveryRun(114, 22, order_count=2, clock=clock)
        api.runs[run.id] = run
        run.control('start', 1)
        clock.advance(15)
        before = api.save_run(run.id)
        self.restart()
        restored = api.run_snapshot(run.id)
        self.assertEqual(restored['state'], 'PAUSED')
        for key in ('id', 'time', 'speed', 'revision', 'orders', 'drones', 'zones', 'metrics', 'plan'):
            self.assertEqual(restored[key], before[key], key)
        self.assertTrue(restored['persistence']['recovered_at'])
        self.assertEqual(sum(e['kind'] == 'RECOVERED' for e in restored['events']), 1)
        self.assertEqual(api.run_snapshot(run.id)['time'], 15)
        api.control_run(run.id, api.ControlRequest(action='resume', speed=1))
        self.assertEqual(api.get_run(run.id).state, 'RUNNING')

    def test_creation_and_order_keys_survive_restart_including_rejected_orders(self):
        request = api.RunRequest(order_count=0, request_id='create')
        original = api.create_run(request)
        order = api.OrderRequest(pickup=(-3400, 100), dropoff=(-3200, 500), payload_kg=1, request_id='order')
        accepted = api.add_run_order(original['id'], order)
        rejected = order.model_copy(update={'request_id': 'heavy', 'payload_kg': 4})
        api.add_run_order(original['id'], rejected)
        self.restart()
        self.assertEqual(api.create_run(request)['id'], original['id'])
        self.assertEqual(len(api.add_run_order(original['id'], order)['orders']), 2)
        self.assertEqual(len(api.add_run_order(original['id'], rejected)['orders']), 2)
        with self.assertRaises(HTTPException):
            api.add_run_order(original['id'], order.model_copy(update={'payload_kg': 2}))
        self.assertEqual(accepted['metrics']['accepted'], 1)

    def test_import_request_key_is_stable_after_json_round_trip(self):
        scene = DeliveryRun(114, 22, order_count=2).export()
        request = api.ImportRequest(request_id='scene', scene=scene)
        first = api.import_scene(request)
        self.restart()
        self.assertEqual(api.import_scene(request)['id'], first['id'])

    def test_blocked_run_and_planner_restore_then_removal_recovers(self):
        run = DeliveryRun(114, 22)
        api.runs[run.id] = run
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        blocked = api.change_run_zone(run.id, api.ZoneRequest(id='zone', x=-3200, y=500, half=100))
        self.assertTrue(blocked['blocked'])
        self.restart()
        restored = api.run_snapshot(run.id)
        self.assertTrue(restored['blocked'])
        self.assertEqual(restored['zones'], blocked['zones'])
        with self.assertRaises(HTTPException):
            api.control_run(run.id, api.ControlRequest(action='resume'))
        result = api.change_run_zone(run.id, api.ZoneRequest(id='zone', remove=True))
        self.assertFalse(result['blocked'])
        self.assertEqual(result['state'], 'PAUSED')

    def test_milestones_not_duplicated_after_recovery_or_completed_run_load(self):
        clock = Clock()
        run = DeliveryRun(114, 22, order_count=1, clock=clock)
        api.runs[run.id] = run
        run.control('start', 1)
        clock.advance(run.jobs[0]['return_at'] + 1)
        api.control_run(run.id, api.ControlRequest(action='stop'))
        self.restart()
        snapshot = api.run_snapshot(run.id)
        self.assertEqual(snapshot['state'], 'STOPPED')
        self.assertEqual(snapshot['metrics']['delivered'], 1)
        for kind in ('DEPARTED', 'PICKUP', 'DELIVERING', 'DELIVERED', 'RETURNED'):
            self.assertEqual(sum(event['kind'] == kind for event in snapshot['events']), 1)

    def test_disk_failure_rolls_back_order_and_key_then_retry_succeeds(self):
        run_id = api.create_run(api.RunRequest(order_count=0, request_id='create'))['id']
        order = api.OrderRequest(pickup=(-3400, 100), dropoff=(-3200, 500), payload_kg=1, request_id='order')
        with self.assertLogs('backend.delivery_api', level='ERROR'), patch.object(api.store, 'save', side_effect=sqlite3.OperationalError('disk full')):
            with self.assertRaises(HTTPException) as error:
                api.add_run_order(run_id, order)
        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(api.get_run(run_id).orders, [])
        self.assertEqual(api.get_run(run_id).commands, {})
        self.assertEqual(api.store.get(run_id)['orders'], [])
        self.assertEqual(len(api.add_run_order(run_id, order)['orders']), 1)

    def test_checkpoint_without_browser_and_history_after_restart(self):
        clock = Clock()
        run = DeliveryRun(114, 22, city_name='测试城市', clock=clock)
        api.runs[run.id] = run
        run.control('start', 1)
        clock.advance(12)
        api.checkpoint_runs()
        self.restart()
        history = api.list_runs()['runs']
        self.assertEqual(history[0]['id'], run.id)
        self.assertEqual(history[0]['time'], 12)
        self.assertEqual(history[0]['state'], 'PAUSED')
        self.assertEqual(history[0]['city_name'], '测试城市')

    def test_second_writer_rejected_and_atomic_creation_commit(self):
        with self.assertRaises(RuntimeError):
            DeliveryStore(self.path)
        run = DeliveryRun(114, 22)
        api.store.save(run, 'key', {'seed': 1})
        other = DeliveryRun(114, 22)
        with self.assertRaises(sqlite3.IntegrityError):
            api.store.save(other, 'key', {'seed': 2})
        self.assertIsNone(api.store.get(other.id))

    def test_unknown_version_fails_without_overwriting_saved_data(self):
        run = DeliveryRun(114, 22)
        api.store.save(run)
        record = api.store.get(run.id)
        record['schema_version'] = 999
        with api.store.db:
            api.store.db.execute('UPDATE delivery_runs SET record=? WHERE id=?', (json.dumps(record), run.id))
        api.close_storage()
        with self.assertRaises(ValueError):
            api.initialize_storage(self.path)
        database = DeliveryStore(self.path)
        try:
            self.assertEqual(database.get(run.id)['schema_version'], 999)
        finally:
            database.close()


if __name__ == '__main__':
    unittest.main()
