"""Exercise actual ASGI startup, abrupt process loss, and SQLite recovery."""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path


class DeliveryProcessRestartTests(unittest.TestCase):
    def test_abrupt_restart_preserves_committed_state_and_request_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'delivery.sqlite3'
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
            base = f'http://127.0.0.1:{port}'
            environment = {**os.environ, 'MOZI_DELIVERY_DB': str(database), 'MOZI_PX4_ENABLED': '0'}

            def request(path, body=None):
                data = json.dumps(body).encode() if body is not None else None
                message = urllib.request.Request(base + path, data=data, headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(message, timeout=3) as response:
                    return json.load(response)

            def start():
                process = subprocess.Popen(
                    [sys.executable, '-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', str(port)],
                    cwd=Path(__file__).resolve().parents[2], env=environment,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                for _ in range(100):
                    if process.poll() is not None:
                        self.fail('The isolated backend exited before startup')
                    try:
                        request('/api/health')
                        return process
                    except (OSError, urllib.error.URLError):
                        time.sleep(.1)
                stop(process)
                self.fail('The isolated backend did not become healthy')

            def stop(process):
                if process.poll() is None:
                    if os.name == 'nt':
                        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=subprocess.CREATE_NO_WINDOW, check=True)
                    else:
                        process.kill()
                    process.wait(timeout=10)

            process = start()
            try:
                create = {'order_count': 0, 'request_id': 'restart-create'}
                run_id = request('/api/delivery/runs', create)['id']
                route = f'/api/delivery/runs/{run_id}'
                order = {'pickup': [-3400, 100], 'dropoff': [-3200, 500], 'payload_kg': 1,
                         'request_id': 'restart-order'}
                request(route + '/orders', order)
                request(route + '/control', {'action': 'start', 'speed': 1})
                scenario_doc = request('/api/delivery/scenarios/example?order_count=2')
                scenario = request('/api/delivery/scenarios', {'scenario': scenario_doc, 'request_id': 'saved-scenario'})
                experiment = request('/api/delivery/experiments', {'scenario_id': scenario['id'], 'request_id': 'paired-experiment'})
                for _ in range(50):
                    experiment = request('/api/delivery/experiments/' + experiment['id'])
                    if experiment['status'] == 'SUCCEEDED':
                        break
                    time.sleep(.1)
                self.assertEqual(experiment['status'], 'SUCCEEDED')
                time.sleep(.15)
                request(route + '/save', {})
                stop(process)
                connection = sqlite3.connect(database)
                try:
                    record = json.loads(connection.execute('SELECT record FROM delivery_runs WHERE id=?', (run_id,)).fetchone()[0])
                    with connection:
                        connection.execute('INSERT INTO delivery_experiments VALUES (?, ?)',
                                           ('interrupted-test', json.dumps({'id': 'interrupted-test', 'status': 'RUNNING', 'result': None})))
                finally:
                    connection.close()
                process = start()
                recovered = request(route)
                self.assertEqual(recovered['state'], 'PAUSED')
                self.assertEqual(recovered['time'], record['elapsed'])
                self.assertEqual(recovered['plan']['optimized']['jobs'], record['jobs'])
                self.assertEqual(recovered['orders'][0]['id'], record['orders'][0]['id'])
                self.assertEqual(request('/api/delivery/runs', create)['id'], run_id)
                self.assertEqual(len(request(route + '/orders', order)['orders']), 1)
                self.assertEqual(request('/api/delivery/runs')['runs'][0]['id'], run_id)
                self.assertEqual(request(route)['time'], recovered['time'])
                self.assertEqual(sum(e['kind'] == 'RECOVERED' for e in request(route)['events']), 1)
                self.assertEqual(request('/api/delivery/scenarios/' + scenario['id']), scenario)
                self.assertEqual(request('/api/delivery/scenarios', {'scenario': scenario_doc, 'request_id': 'saved-scenario'})['id'], scenario['id'])
                self.assertEqual(request('/api/delivery/experiments/' + experiment['id']), experiment)
                self.assertEqual(request('/api/delivery/experiments', {'scenario_id': scenario['id'], 'request_id': 'paired-experiment'})['id'], experiment['id'])
                self.assertEqual(request('/api/delivery/experiments/interrupted-test')['status'], 'INTERRUPTED')
            finally:
                stop(process)


if __name__ == '__main__':
    unittest.main()
