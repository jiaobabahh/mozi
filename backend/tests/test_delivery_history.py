"""Public history/storage behavior with a controllable simulation clock."""
import tempfile
import copy
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException

from backend import delivery_api as api
from backend.delivery_runtime import DeliveryRun
from backend.tests.test_delivery_runtime import Clock


class DeliveryHistoryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'history.sqlite3'
        api.close_storage()
        api.initialize_storage(self.path)
        self.clock = Clock()
        self.run = DeliveryRun(114.0579, 22.5431, order_count=1, clock=self.clock)
        api.register_run(self.run, 'history-test', {})

    def tearDown(self):
        api.close_storage()
        self.directory.cleanup()

    def test_replay_read_boundary_identifies_saved_frames_and_events_without_advancing(self):
        self.run.control('start', 1)
        self.clock.advance(12)
        api.save_run(self.run.id)
        checkpoint = self.run.to_record()
        detail = api.history_detail(self.run.id)
        frames = api.history_frames(self.run.id, after_seq=0, limit=1000)['frames']
        self.assertEqual(detail['recording']['last_seq'], frames[-1]['seq'])
        self.assertEqual(detail['recording']['last_event_id'], self.run.event_sequence)
        self.clock.advance(100)
        self.assertEqual(api.history_detail(self.run.id), detail)
        self.assertEqual(self.run.to_record(), checkpoint)

    def test_completed_fault_archive_can_be_replayed_identically_after_storage_restart(self):
        drone_id = self.run.jobs[0]['drone_id']
        self.run.schedule_fault('replay-restart', 'DRONE_FAILURE', 10, drone_id=drone_id)
        self.run.control('start', 1)
        self.clock.advance(10000)
        api.save_run(self.run.id)
        detail = api.history_detail(self.run.id)
        frames = api.history_frames(self.run.id, after_seq=0, limit=1000)
        at_twenty = next(frame for frame in frames['frames'] if frame['time'] == 20)
        drone = next(drone for drone in at_twenty['drones'] if drone['id'] == drone_id)
        self.assertAlmostEqual(drone['position']['alt'], 80)
        self.assertTrue(drone['faulted'])
        api.close_storage()
        api.initialize_storage(self.path)
        self.assertEqual(api.history_detail(self.run.id), detail)
        self.assertEqual(api.history_frames(self.run.id, after_seq=0, limit=1000), frames)

    def test_new_run_and_fixed_time_samples_are_saved_and_history_reads_do_not_advance(self):
        first = api.history_detail(self.run.id)
        self.assertEqual(first['id'], self.run.id)
        self.assertEqual(first['recording']['origin'], 'recorded')
        self.run.control('start', 1)
        self.clock.advance(12)
        api.save_run(self.run.id)
        saved = self.run.to_record()
        self.clock.advance(100)
        frames = api.history_frames(self.run.id, after_seq=0, limit=1000)['frames']
        self.assertTrue({0, 5, 10}.issubset({f['time'] for f in frames}))
        self.assertNotEqual(frames[0]['drones'][0]['position'], frames[-1]['drones'][0]['position'])
        for _ in range(3):
            self.assertEqual(api.history_detail(self.run.id)['snapshot']['time'], 12)
            api.history_list(limit=20, offset=0)
            api.history_frames(self.run.id, after_seq=0, limit=20)
        self.assertEqual(self.run.to_record(), saved)

    def test_two_runs_are_independent_and_repeated_save_does_not_duplicate_archive(self):
        other = api.create_run(api.RunRequest(request_id='second', order_count=1))
        before = api.history_detail(self.run.id)
        first_frames = api.history_frames(self.run.id, after_seq=0, limit=1000)
        api.save_run(self.run.id); api.save_run(self.run.id)
        self.assertNotEqual(other['id'], self.run.id)
        self.assertEqual(api.history_list(limit=20, offset=0)['total'], 2)
        self.assertEqual(api.history_frames(self.run.id, after_seq=0, limit=1000), first_frames)
        self.assertEqual(api.history_detail(self.run.id)['snapshot'], before['snapshot'])

    def test_completion_and_manual_end_keep_distinct_dates_reasons_and_final_frames(self):
        self.run.control('start', 1)
        started = self.run.started_at
        self.clock.advance(10000)
        api.save_run(self.run.id)
        completed = api.history_detail(self.run.id)
        manual = DeliveryRun(114, 22, order_count=1, clock=self.clock)
        api.register_run(manual, 'manual', {})
        manual.control('start', 1)
        self.clock.advance(5)
        manual.control('stop')
        api.save_run(manual.id)
        stopped = api.history_detail(manual.id)
        self.assertEqual(completed['end_reason'], 'COMPLETED')
        self.assertEqual(stopped['end_reason'], 'MANUAL')
        self.assertEqual(completed['started_at'], started)
        self.assertTrue(completed['ended_at'])
        self.assertEqual(stopped['metrics']['delivered'], 0)
        frames = api.history_frames(self.run.id, after_seq=0, limit=1000)['frames']
        self.assertEqual((frames[-1]['state'], frames[-1]['end_reason']), ('STOPPED', 'COMPLETED'))
        self.assertEqual(frames[-1]['time'], completed['time'])

    def test_recorded_samples_match_known_motion_battery_and_phase(self):
        run = DeliveryRun(114.0579, 22.5431, clock=self.clock)
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        api.register_run(run, 'geometry', {})
        run.control('start', 1)
        self.clock.advance(12)
        api.save_run(run.id)
        frames = api.history_frames(run.id, after_seq=0, limit=1000)['frames']
        at_five = next(frame for frame in frames if frame['time'] == 5)
        drone = next(drone for drone in at_five['drones'] if drone['id'] == '配送机-01')
        # 14 m/s for 5 s, along a 45-degree first leg from (-3500, 0).
        expected = run.frame.to_geo((-3500 + 70 / 2 ** .5, 70 / 2 ** .5), 120)
        self.assertAlmostEqual(drone['position']['lon'], expected['lon'], places=10)
        self.assertAlmostEqual(drone['position']['lat'], expected['lat'], places=10)
        self.assertEqual(drone['position']['alt'], 120)
        self.assertAlmostEqual(drone['battery'], 99.895)
        self.assertEqual(drone['phase'], '前往取货')
        self.assertEqual(drone['order_id'], run.orders[0]['id'])
        self.assertEqual([f['time'] for f in frames], sorted(f['time'] for f in frames))

    def test_fault_and_emergency_are_archived_without_fake_delivery_or_return(self):
        self.run.schedule_fault('fault', 'DRONE_FAILURE', 10, order_id=self.run.orders[0]['id'])
        self.run.control('start', 1)
        self.clock.advance(1000)
        api.save_run(self.run.id)
        detail = api.history_detail(self.run.id)
        frames = api.history_frames(self.run.id, after_seq=0, limit=1000)['frames']
        self.assertEqual((detail['metrics']['failed'], detail['metrics']['delivered']), (1, 0))
        self.assertEqual(detail['faults'][0]['status'], 'TRIGGERED')
        emergency = next(f for f in frames if f['time'] == 10 and any(d.get('faulted') for d in f['drones']))
        end = frames[-1]
        self.assertEqual(emergency['drones'][0]['position']['alt'], 120)
        self.assertEqual(end['drones'][0]['position']['alt'], 0)
        self.assertEqual((end['time'], end['state']), (40, 'STOPPED'))
        self.assertFalse(any(e['kind'] in ('DELIVERED', 'RETURNED') for e in detail['events']))
        self.assertTrue(any(o['state'] == '已失败' for f in frames for o in f['order_changes']))

    def test_restart_preserves_all_frames_and_frozen_history_does_not_resume(self):
        self.run.control('start', 1)
        self.clock.advance(17)
        api.save_run(self.run.id)
        before = api.history_frames(self.run.id, after_seq=0, limit=1000)['frames']
        api.close_storage(); api.initialize_storage(self.path)
        restored = api.history_frames(self.run.id, after_seq=0, limit=1000)['frames']
        self.assertEqual(restored[:len(before)], before)
        record = api.get_run(self.run.id).to_record()
        for _ in range(3): api.history_detail(self.run.id)
        self.assertEqual(api.get_run(self.run.id).to_record(), record)
        self.assertEqual(api.history_detail(self.run.id)['state'], 'PAUSED')

    def test_old_records_have_unknown_dates_and_no_fabricated_trajectory(self):
        old = self.run.to_record()
        for key in ('recording', 'started_at', 'ended_at'): old.pop(key)
        # A real legacy database fixture, not a mocked storage implementation.
        with api.store.lock, api.store.db:
            api.store.db.execute('UPDATE delivery_runs SET record=? WHERE id=?', (json.dumps(old), self.run.id))
            api.store.db.execute('DELETE FROM delivery_run_frames WHERE run_id=?', (self.run.id,))
        detail = api.history_detail(self.run.id)
        self.assertIsNone(detail['started_at']); self.assertIsNone(detail['ended_at'])
        self.assertTrue(detail['legacy'])
        self.assertEqual(detail['recording']['frame_count'], 0)
        self.assertEqual(api.history_frames(self.run.id, after_seq=0, limit=100)['frames'], [])
        self.assertEqual(detail['snapshot']['orders'][0]['state'], '待执行')

    def test_failed_save_rolls_back_frames_with_the_checkpoint_and_retry_is_safe(self):
        self.run.control('start', 1)
        self.clock.advance(11)
        before = api.history_frames(self.run.id, after_seq=0, limit=1000)
        # Fail at the SQLite transaction boundary rather than mocking the recorder.
        with self.assertLogs('backend.delivery_api', level='ERROR'), patch.object(api.store, 'save', side_effect=sqlite3.OperationalError('disk full')):
            with self.assertRaises(HTTPException): api.save_run(self.run.id)
        self.assertEqual(api.history_frames(self.run.id, after_seq=0, limit=1000), before)
        api.save_run(self.run.id)
        frames = api.history_frames(self.run.id, after_seq=0, limit=1000)['frames']
        self.assertTrue(any(f['time'] == 10 for f in frames))
        self.assertEqual(len({f['seq'] for f in frames}), len(frames))

    def test_large_and_small_steps_record_the_same_executed_motion(self):
        outputs = []
        for step in (1, 100000):
            clock = Clock()
            run = DeliveryRun(114.0579, 22.5431, order_count=1, clock=clock)
            api.register_run(run, f'step-{step}', {})
            run.schedule_fault('fault', 'DRONE_FAILURE', 10, order_id=run.orders[0]['id'])
            run.control('start', 1)
            while run.state != 'STOPPED':
                clock.advance(step); run.sync()
            api.save_run(run.id)
            outputs.append(api.history_frames(run.id, after_seq=0, limit=1000)['frames'])
        self.assertEqual(*outputs)

    def test_frames_and_events_are_paginated_without_overlap(self):
        self.run.control('start', 1)
        self.clock.advance(10000); api.save_run(self.run.id)
        first = api.history_frames(self.run.id, after_seq=0, limit=3)
        second = api.history_frames(self.run.id, after_seq=first['next_after_seq'], limit=3)
        self.assertTrue(first['has_more'])
        self.assertTrue(set(f['seq'] for f in first['frames']).isdisjoint(f['seq'] for f in second['frames']))
        events = api.history_events(self.run.id, after_id=0, limit=2)
        self.assertEqual(len(events['events']), 2)
        self.assertTrue(events['has_more'])

    def test_import_has_a_new_archive_and_never_claims_to_have_retroactive_frames(self):
        self.run.schedule_fault('fault', 'DRONE_FAILURE', 10, order_id=self.run.orders[0]['id'])
        self.run.control('start', 1); self.clock.advance(20)
        api.save_run(self.run.id)
        scene = self.run.export()
        result = api.import_scene(api.ImportRequest(request_id='import', scene=scene))
        detail = api.history_detail(result['id'])
        self.assertNotEqual(result['id'], self.run.id)
        self.assertEqual(detail['recording']['origin'], 'imported_checkpoint')
        self.assertEqual(detail['recording']['start_time'], 20)
        self.assertTrue(detail['recording']['has_earlier_gap'])

    def test_sampling_is_bounded_but_events_are_retained_for_long_open_runs(self):
        run = DeliveryRun(114, 22, clock=self.clock)
        api.register_run(run, 'long-run', {})
        run.control('start', 1)
        self.clock.advance(100000)
        api.save_run(run.id)
        detail = api.history_detail(run.id)
        self.assertLess(detail['recording']['frame_count'], 4010)
        self.assertGreater(detail['recording']['sample_interval_seconds'], 5)
        frames = api.history_frames(run.id, after_seq=0, limit=1000)['frames']
        self.assertEqual(frames[0]['time'], 0)

    def test_rerouting_does_not_rewrite_already_recorded_positions(self):
        run = DeliveryRun(114.0579, 22.5431, clock=self.clock)
        run.add_order((-3400, 100), (-2400, 500), 1, 3600)
        api.register_run(run, 'reroute', {})
        run.control('start', 1); self.clock.advance(5)
        api.save_run(run.id)
        before = api.history_frames(run.id, after_seq=0, limit=1000)['frames']
        api.change_run_zone(run.id, api.ZoneRequest(id='detour', x=-2800, y=300, half=150))
        self.clock.advance(1000); api.save_run(run.id)
        after = api.history_frames(run.id, after_seq=0, limit=1000)['frames']
        self.assertEqual(after[:len(before)], before)
        self.assertTrue(any(e['kind'] == 'REPLANNED' for e in api.history_detail(run.id)['events']))

    def test_late_success_and_partial_failures_are_recorded_as_distinct_counts(self):
        run = DeliveryRun(114.0579, 22.5431, clock=self.clock)
        run.add_order((-3400, 100), (-2400, 500), 1, 147.14)
        run.change_zone('detour', -2800, 300, 150)
        api.register_run(run, 'late', {})
        run.control('start', 1); self.clock.advance(1000)
        api.save_run(run.id)
        late = api.history_detail(run.id)
        self.assertEqual((late['metrics']['delivered'], late['metrics']['late_delivered'], late['metrics']['failed']), (1, 1, 0))
        self.assertTrue(late['snapshot']['orders'][0]['late_delivered'])
        mixed = DeliveryRun(114.0579, 22.5431, order_count=4, clock=self.clock)
        api.register_run(mixed, 'mixed', {})
        mixed.schedule_fault('fault', 'DRONE_FAILURE', 10, order_id=mixed.orders[0]['id'])
        mixed.control('start', 1); self.clock.advance(10000)
        api.save_run(mixed.id)
        detail = api.history_detail(mixed.id)
        self.assertEqual((detail['metrics']['delivered'], detail['metrics']['failed']), (2, 2))

    def test_pause_does_not_generate_future_samples_and_resume_continues(self):
        self.run.control('start', 1); self.clock.advance(7)
        self.run.control('pause'); api.save_run(self.run.id)
        before = api.history_frames(self.run.id, after_seq=0, limit=1000)
        self.clock.advance(1000); api.save_run(self.run.id)
        self.assertEqual(api.history_frames(self.run.id, after_seq=0, limit=1000), before)
        self.run.control('resume'); self.clock.advance(4); api.save_run(self.run.id)
        frames = api.history_frames(self.run.id, after_seq=0, limit=1000)['frames']
        self.assertTrue(any(f['time'] == 10 and f['state'] == 'RUNNING' for f in frames))

    def test_same_time_delivery_fault_never_archives_a_ghost_delivery(self):
        at = self.run.jobs[0]['delivered_at']
        self.run.schedule_fault('tie', 'DRONE_FAILURE', at, order_id=self.run.orders[0]['id'])
        self.run.control('start', 1); self.clock.advance(10000)
        api.save_run(self.run.id)
        frames = api.history_frames(self.run.id, after_seq=0, limit=1000)['frames']
        self.assertFalse(any(o['state'] == '已送达' for f in frames for o in f['order_changes']))
        self.assertEqual(api.history_detail(self.run.id)['metrics']['failed'], 1)

    def test_sqlite_failure_mid_transaction_cannot_leave_half_an_archive(self):
        self.run.control('start', 1); self.clock.advance(11)
        before = api.history_detail(self.run.id)
        api.store.db.set_authorizer(lambda action, table, *rest: sqlite3.SQLITE_DENY
                                    if action == sqlite3.SQLITE_INSERT and table == 'delivery_run_frames' else sqlite3.SQLITE_OK)
        try:
            with self.assertLogs('backend.delivery_api', level='ERROR'), self.assertRaises(HTTPException):
                api.save_run(self.run.id)
        finally:
            api.store.db.set_authorizer(None)
        self.assertEqual(api.history_detail(self.run.id), before)
        api.save_run(self.run.id)
        self.assertEqual(api.history_detail(self.run.id)['snapshot']['time'], 11)

    def test_old_database_migration_preserves_original_record_and_other_tables(self):
        from backend.delivery_store import DeliveryStore
        path = Path(self.directory.name) / 'legacy.sqlite3'
        old = self.run.to_record()
        for key in ('recording', 'started_at', 'ended_at'): old.pop(key)
        old = json.loads(json.dumps(old))
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE delivery_runs (id TEXT PRIMARY KEY,state TEXT,saved_at TEXT,record TEXT,summary TEXT)')
            db.execute('CREATE TABLE user_notes (note TEXT)')
            db.execute("INSERT INTO user_notes VALUES ('keep me')")
            summary = {key: api.history_detail(self.run.id)[key] for key in ('id', 'city_name', 'state', 'time', 'order_count', 'created_at', 'saved_at')}
            db.execute('INSERT INTO delivery_runs VALUES (?,?,?,?,?)', (self.run.id, old['state'], 'legacy', json.dumps(old), json.dumps(summary)))
        migrated = DeliveryStore(path)
        try:
            self.assertEqual(migrated.get(self.run.id), old)
            self.assertEqual(migrated.history_detail(self.run.id)['recording']['frame_count'], 0)
        finally: migrated.close()
        with closing(sqlite3.connect(path)) as old_reader:
            self.assertEqual(json.loads(old_reader.execute('SELECT record FROM delivery_runs').fetchone()[0]), old)
            self.assertEqual(old_reader.execute('SELECT note FROM user_notes').fetchone()[0], 'keep me')
