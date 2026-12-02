"""Read-only dashboard API tests against real, isolated SQLite archives."""
import hashlib
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend import delivery_benchmark_api as dashboard_api
from backend.delivery_benchmark import create_comparison
from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
import backend.tests.test_delivery_benchmark as fixtures


class DashboardArchiveTests(unittest.TestCase):
    request = fixtures.BenchmarkApiTests.request

    def setUp(self):
        fixtures.BenchmarkApiTests.setUp(self)
        self.archive_path = Path(self.directory.name) / 'archive.sqlite3'
        store = DeliveryStore(self.archive_path)
        try:
            self.report = create_comparison(store, 'archive-fixture', fixtures.simple_scene())
        finally:
            store.close()
        # External filesystem boundary only; no mocked engine or stored results.
        self.archive_patch = patch.object(dashboard_api, 'ARCHIVE_PATH', self.archive_path)
        self.archive_patch.start()

    def tearDown(self):
        self.archive_patch.stop()
        fixtures.BenchmarkApiTests.tearDown(self)

    def detail(self, validate=True):
        return self.request('GET', f"/api/delivery/benchmarks/{self.report['id']}",
                            query=b'source=stage2-4-1&validate=true' if validate else b'source=stage2-4-1')

    def test_sources_and_archive_list_preserve_version_seed_and_scenario_identity(self):
        status, data = self.request('GET', '/api/delivery/benchmarks/sources')
        self.assertEqual(status, 200)
        self.assertTrue(all(s['available'] for s in data['sources']))
        status, data = self.request('GET', '/api/delivery/benchmarks', query=b'source=stage2-4-1')
        self.assertEqual(status, 200)
        row = data['comparisons'][0]
        self.assertEqual(row['scenario_id'], self.report['scenario_id'])
        self.assertEqual(row['seed'], 42)
        self.assertEqual(row['scenario_fingerprint'], self.report['scenario_fingerprint'])
        self.assertNotIn('result', row)

    def test_validated_detail_preserves_original_data_and_verifies_hashes(self):
        status, result = self.detail()
        self.assertEqual(status, 200)
        self.assertEqual(result.pop('read_validation'), {'protocol_fingerprint_matches': True, 'result_fingerprints_match': True})
        self.assertEqual(result, self.report)
        self.assertEqual(self.detail(validate=False)[1], self.report)

    def test_changed_protocol_or_metrics_are_reported_without_repairing_records(self):
        changed = json.loads(json.dumps(self.report))
        changed['document']['step_seconds'] = 10
        changed['result'][0]['metrics']['delivered_count'] = 100
        with closing(sqlite3.connect(self.archive_path)) as connection:
            with connection:
                connection.execute('UPDATE delivery_comparisons SET record=? WHERE id=?', (json.dumps(changed), changed['id']))
        before = self.archive_path.read_bytes()
        status, result = self.detail()
        self.assertEqual(status, 200)
        self.assertEqual(result['read_validation'], {'protocol_fingerprint_matches': False, 'result_fingerprints_match': False})
        self.assertEqual(result['result'][0]['metrics']['delivered_count'], 100)
        self.assertEqual(self.archive_path.read_bytes(), before)

    def test_reads_do_not_write_archive_or_tick_live_run(self):
        clock = [0.0]
        run = DeliveryRun(114, 22, order_count=1, clock=lambda: clock[0])
        self.api.register_run(run, 'live-dashboard', {})
        run.control('start', 1)
        self.database.save(run)
        before = run.to_record()
        old_detail = self.database.history_detail(run.id)
        checksum = hashlib.sha256(self.archive_path.read_bytes()).hexdigest()
        clock[0] = 100
        for _ in range(3):
            self.detail()
            self.request('GET', '/api/delivery/benchmarks', query=b'source=stage2-4-1')
        self.assertEqual(run.to_record(), before)
        self.assertEqual(self.database.history_detail(run.id), old_detail)
        self.assertEqual(hashlib.sha256(self.archive_path.read_bytes()).hexdigest(), checksum)
        self.assertEqual(set(self.api.runs), {run.id})

    def test_restart_still_reads_same_comparison_without_import_or_creation(self):
        before = self.detail()[1]
        self.api.close_storage()
        self.database = self.api.initialize_storage(self.path)
        self.assertEqual(self.detail()[1], before)
        self.assertEqual(self.database.history_list()['total'], 0)
        self.assertEqual(self.request('GET', '/api/delivery/benchmarks')[1], {'comparisons': []})

    def test_missing_or_untrusted_sources_do_not_create_files_or_read_arbitrary_paths(self):
        with patch.object(dashboard_api, 'ARCHIVE_PATH', self.archive_path.parent / 'missing.sqlite3'):
            self.assertEqual(self.detail()[0], 404)
            self.assertFalse((self.archive_path.parent / 'missing.sqlite3').exists())
        self.assertEqual(self.request('GET', '/api/delivery/benchmarks', query=b'source=../../other')[0], 422)
        self.assertEqual(self.request('GET', '/api/delivery/benchmarks/missing', query=b'source=stage2-4-1')[0], 404)
