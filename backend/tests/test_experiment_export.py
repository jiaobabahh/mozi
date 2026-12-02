"""Exports through the public HTTP boundary, using a temporary DB and controlled time."""
import io
import asyncio
import csv
import json
import tempfile
import unittest
import zipfile
import hashlib
from unittest.mock import patch
from starlette.requests import ClientDisconnect
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

from fastapi import FastAPI
from backend import delivery_api as api
from backend.delivery_runtime import DeliveryRun
from backend import experiment_export
from backend.tests.test_delivery_runtime import Clock


class ExperimentExportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        api.close_storage()
        api.initialize_storage(Path(self.directory.name) / 'exports.sqlite3')
        self.clock = Clock()
        self.run = DeliveryRun(114.0579, 22.5431, order_count=1, clock=self.clock)
        api.register_run(self.run, 'export-test', {})
        app = FastAPI()
        app.include_router(api.router)
        self.app = app

    def tearDown(self):
        api.close_storage()
        self.directory.cleanup()

    def export(self, format='json', run_id=None):
        return self.get(f'/api/delivery/history/{run_id or self.run.id}/export', {'format': format})

    def get(self, path, params=None, disconnect=False):
        async def request():
            messages = []
            async def receive():
                return {'type': 'http.request', 'body': b'', 'more_body': False}
            async def send(message):
                if disconnect and message['type'] == 'http.response.start':
                    raise OSError('client disconnected before body')
                messages.append(message)
            scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.4'},
                     'http_version': '1.1', 'method': 'GET', 'scheme': 'http',
                     'path': path, 'raw_path': path.encode(), 'query_string': urlencode(params or {}).encode(),
                     'root_path': '', 'headers': [], 'server': ('testserver', 80), 'client': ('127.0.0.1', 1234)}
            await self.app(scope, receive, send)
            start = next(message for message in messages if message['type'] == 'http.response.start')
            content = b''.join(message.get('body', b'') for message in messages if message['type'] == 'http.response.body')
            return SimpleNamespace(status_code=start['status'], content=content,
                headers={key.decode(): value.decode() for key, value in start['headers']}, json=lambda: json.loads(content))
        return asyncio.run(request())

    def test_completed_json_is_bound_to_one_archive_and_preserves_replay_checkpoints(self):
        self.run.control('start', 1)
        self.clock.advance(10000)
        api.save_run(self.run.id)
        response = self.export()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        detail = api.history_detail(self.run.id)
        self.assertEqual(data['schema_version'], 1)
        self.assertEqual(data['experiment']['run_id'], self.run.id)
        self.assertEqual(data['experiment']['end_reason'], 'COMPLETED')
        self.assertEqual(data['configuration']['seed'], self.run.seed)
        self.assertEqual(data['metrics'], detail['snapshot']['metrics'])
        self.assertEqual(data['orders'], detail['snapshot']['orders'])
        self.assertEqual(data['checkpoints'], api.history_frames(self.run.id, after_seq=0, limit=1000)['frames'])
        self.assertIn(self.run.id, response.headers['content-disposition'])
        self.assertEqual(response.headers['x-experiment-id'], self.run.id)

    def test_zip_csv_tables_parse_and_match_json_times_coordinates_and_units(self):
        self.run.control('start', 1)
        self.clock.advance(12)
        api.save_run(self.run.id)
        response = self.export('zip')
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(set(archive.namelist()), {'experiment.json', 'metrics.csv', 'orders.csv', 'drone_trajectory.csv', 'events.csv', 'FIELDS.md', 'manifest.json'})
            document = json.loads(archive.read('experiment.json'))
            rows = lambda name: list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
            self.assertEqual(rows('metrics.csv')[0]['run_id'], self.run.id)
            self.assertEqual(len(rows('orders.csv')), 1)
            self.assertIn('pickup_x_local_m', rows('orders.csv')[0])
            points = rows('drone_trajectory.csv')
            expected = [(frame['seq'], frame['time'], drone) for frame in document['checkpoints'] for drone in frame['drones']]
            self.assertEqual(len(points), len(expected))
            for point, (seq, time, drone) in zip(points, expected):
                self.assertEqual(point['run_id'], self.run.id)
                self.assertEqual(int(point['frame_seq']), seq)
                self.assertEqual(float(point['sim_time_seconds']), time)
                self.assertEqual(float(point['lon_deg']), drone['position']['lon'])
                self.assertEqual(float(point['altitude_m']), drone['position']['alt'])
            self.assertEqual(len(rows('events.csv')), len(document['events']))
            self.assertIn('battery_percent', archive.read('FIELDS.md').decode('utf-8'))

    def test_disconnected_download_releases_file_and_export_capacity(self):
        for _ in range(2):
            with self.assertRaises(ClientDisconnect):
                self.get(f'/api/delivery/history/{self.run.id}/export', {'format': 'json'}, disconnect=True)
        self.assertEqual(self.export().status_code, 200)

    def test_fault_archive_preserves_failures_emergency_descent_and_fault_events(self):
        target = self.run.jobs[0]['drone_id']
        self.run.schedule_fault('fault-export', 'DRONE_FAILURE', 10, drone_id=target)
        self.run.control('start', 1)
        self.clock.advance(10000)
        api.save_run(self.run.id)
        data = self.export().json()
        self.assertEqual((data['metrics']['failed'], data['metrics']['delivered']), (1, 0))
        self.assertEqual(data['faults'][0]['status'], 'TRIGGERED')
        self.assertEqual(data['orders'], api.history_detail(self.run.id)['snapshot']['orders'])
        self.assertEqual(data['orders'][0]['failed_at'], 10)
        checkpoint = next(frame for frame in data['checkpoints'] if frame['time'] == 20)
        drone = next(drone for drone in checkpoint['drones'] if drone['id'] == target)
        self.assertAlmostEqual(drone['position']['alt'], 80)
        self.assertTrue(any(event['kind'] == 'FAULT_TRIGGERED' for event in data['events']))

    def test_manual_stop_preserves_unfinished_orders_and_unknown_dates_are_not_invented(self):
        self.run.control('start', 1)
        self.clock.advance(5)
        self.run.control('stop')
        api.save_run(self.run.id)
        data = self.export().json()
        self.assertEqual(data['experiment']['end_reason'], 'MANUAL')
        self.assertEqual(data['metrics']['delivered'], 0)
        self.assertIsNotNone(data['experiment']['ended_at_utc'])
        with zipfile.ZipFile(io.BytesIO(self.export('zip').content)) as archive:
            order = next(csv.DictReader(io.StringIO(archive.read('orders.csv').decode('utf-8-sig'))))
            self.assertEqual(order['delivered_event_sim_seconds'], '')
            self.assertNotEqual(order['estimated_delivery_sim_seconds'], '')

    def test_chinese_quotes_commas_newlines_and_formula_strings_are_encoded_safely(self):
        city = ' \t=SUM(1,2)\n"中文"'
        run = DeliveryRun(114, 22, city_name=city, clock=self.clock)
        run.schedule_fault('中文,故障"甲"\n换行', 'DRONE_FAILURE', 100, drone_id=run.scene['drones'][0]['id'])
        api.register_run(run, 'quoted', {})
        with zipfile.ZipFile(io.BytesIO(self.export('zip', run.id).content)) as archive:
            data = json.loads(archive.read('experiment.json'))
            self.assertEqual(data['experiment']['city_name'], city)
            metrics = next(csv.DictReader(io.StringIO(archive.read('metrics.csv').decode('utf-8-sig'))))
            self.assertEqual(metrics['city_name'], "'" + city)
            events = list(csv.DictReader(io.StringIO(archive.read('events.csv').decode('utf-8-sig'))))
            self.assertEqual(events[-1]['message'], data['events'][-1]['message'])

    def test_invalid_ids_nonexistent_archives_and_invalid_formats_are_rejected(self):
        for run_id in ('bad.id', '..', '中文', 'x' * 101, 'bad%0D%0Aname'):
            self.assertEqual(self.export(run_id=run_id).status_code, 422)
        self.assertEqual(self.export(run_id='0' * 32).status_code, 404)
        self.assertEqual(self.export('xml').status_code, 422)

    def test_repeated_exports_are_byte_identical_and_manifest_hashes_match(self):
        for format in ('json', 'zip'):
            first, second = self.export(format), self.export(format)
            self.assertEqual(first.content, second.content)
            self.assertEqual(int(first.headers['content-length']), len(first.content))
            self.assertEqual(first.headers['etag'], '"' + hashlib.sha256(first.content).hexdigest() + '"')
        with zipfile.ZipFile(io.BytesIO(self.export('zip').content)) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['run_id'], self.run.id)
            for name, item in manifest['files'].items():
                content = archive.read(name)
                self.assertEqual(item, {'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest()})

    def test_running_export_never_ticks_or_writes_even_when_simulation_clock_has_advanced(self):
        self.run.control('start', 1)
        self.clock.advance(12)
        api.save_run(self.run.id)
        checkpoint, detail = self.run.to_record(), api.history_detail(self.run.id)
        self.clock.advance(100)
        store = api.initialize_storage()
        import sqlite3
        denied = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}
        store.db.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY if action in denied else sqlite3.SQLITE_OK)
        try:
            for format in ('json', 'zip'):
                self.assertEqual(self.export(format).status_code, 200)
        finally:
            store.db.set_authorizer(None)
        self.assertEqual(self.run.to_record(), checkpoint)
        self.assertEqual(api.history_detail(self.run.id), detail)
        self.assertEqual(api.history_list(limit=100, offset=0)['total'], 1)

    def test_different_experiments_never_share_orders_coordinates_or_metadata(self):
        other = DeliveryRun(116.4074, 39.9042, seed=99, order_count=2, city_name='北京', method='nearest', clock=self.clock)
        api.register_run(other, 'other', {})
        first, second = self.export().json(), self.export(run_id=other.id).json()
        self.assertEqual((first['experiment']['run_id'], second['experiment']['run_id']), (self.run.id, other.id))
        self.assertEqual(second['experiment']['algorithm']['id'], 'nearest')
        self.assertEqual(second['checkpoints'], api.history_frames(other.id, after_seq=0, limit=1000)['frames'])
        self.assertNotEqual(first['coordinates'], second['coordinates'])
        self.assertEqual(len(second['orders']), 2)

    def test_size_limits_fail_before_download_and_do_not_leak_capacity(self):
        for setting, value in [('MAX_SOURCE_BYTES', 1), ('MAX_FRAMES', 1), ('MAX_TRAJECTORY_ROWS', 0), ('MAX_OUTPUT_BYTES', 1)]:
            with patch.object(experiment_export, setting, value):
                for format in ('json', 'zip'):
                    self.assertEqual(self.export(format).status_code, 413, (setting, format))
        self.assertEqual(self.export('zip').status_code, 200)

    def test_legacy_record_has_empty_trajectory_and_no_invented_end_reason_or_dates(self):
        store = api.initialize_storage()
        record = self.run.to_record()
        for key in ('recording', 'started_at', 'ended_at', 'end_reason'):
            record.pop(key, None)
        with store.lock, store.db:
            store.db.execute('UPDATE delivery_runs SET record=? WHERE id=?', (json.dumps(record), self.run.id))
            store.db.execute('DELETE FROM delivery_run_frames WHERE run_id=?', (self.run.id,))
        data = self.export().json()
        self.assertEqual(data['checkpoints'], [])
        self.assertEqual(data['trajectory']['point_count'], 0)
        self.assertEqual(data['recording']['trajectory_status'], 'missing')
        self.assertIsNone(data['experiment']['started_at_utc'])
        self.assertIsNone(data['experiment']['end_reason'])
        with zipfile.ZipFile(io.BytesIO(self.export('zip').content)) as archive:
            self.assertEqual(list(csv.DictReader(io.StringIO(archive.read('drone_trajectory.csv').decode('utf-8-sig')))), [])

    def test_unknown_internal_fields_and_environment_values_do_not_enter_exports(self):
        store = api.initialize_storage()
        record = store.get(self.run.id)
        secret = 'not-a-real-key-do-not-export'
        record['environment'] = {'VITE_TIANDITU_TOKEN': secret}
        record['scene']['database_password'] = secret
        record['archive_snapshot']['environment'] = secret
        record['archive_snapshot']['orders'][0]['internal_token'] = secret
        with store.lock, store.db:
            store.db.execute('UPDATE delivery_runs SET record=? WHERE id=?', (json.dumps(record), self.run.id))
        for format in ('json', 'zip'):
            response = self.export(format)
            self.assertEqual(response.status_code, 200)
            if format == 'json':
                self.assertNotIn(secret.encode(), response.content)
            else:
                with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                    self.assertTrue(all(secret.encode() not in archive.read(name) for name in archive.namelist()))

    def test_two_pending_downloads_bound_concurrency_and_release_when_streamed(self):
        from starlette.requests import Request
        async def receive_request():
            return {'type': 'http.request', 'body': b'', 'more_body': False}
        async def prepare():
            return [await api.export_history(self.run.id, Request({'type':'http'}, receive_request), 'json') for _ in range(2)]
        pending = asyncio.run(prepare())
        try:
            self.assertEqual(self.export().status_code, 429)
        finally:
            async def finish():
                async def receive():
                    return {'type': 'http.request', 'body': b'', 'more_body': False}
                async def send(_message):
                    pass
                for response in pending:
                    await response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send)
            asyncio.run(finish())
        self.assertEqual(self.export().status_code, 200)


if __name__ == '__main__':
    unittest.main()
