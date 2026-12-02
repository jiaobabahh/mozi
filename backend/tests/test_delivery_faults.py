"""Deterministic software-fault lifecycle tests; no real waiting or aircraft."""
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from backend import delivery_api as api
from backend.delivery_runtime import DeliveryRun
from backend.tests.test_delivery_runtime import Clock


class FaultTests(unittest.TestCase):
    def make_run(self, count=1, **kwargs):
        clock = Clock()
        run = DeliveryRun(114.0579, 22.5431, order_count=count, clock=clock, **kwargs)
        return run, clock

    def finish(self, run, clock):
        clock.advance(1000000)
        return run.snapshot()

    def schedule(self, run, *, kind='DRONE_FAILURE', at=10, order=True, fault_id='fault-1'):
        job = run.jobs[0]
        return run.schedule_fault(fault_id, kind, at,
                                  order_id=job['id'] if order else None,
                                  drone_id=None if order else job['drone_id'])

    def test_normal_flow_for_every_strategy_is_unchanged(self):
        for method in ('shortest', 'nearest', 'distance_eta'):
            run, clock = self.make_run(3, method=method)
            expected = max(j['return_at'] for j in run.jobs)
            run.control('start', 1)
            result = self.finish(run, clock)
            self.assertEqual(result['time'], expected)
            self.assertEqual((result['metrics']['delivered'], result['metrics']['failed']), (3, 0))
            self.assertEqual(result['faults'], [])

    def test_drone_target_fault_captures_position_and_descends_before_finishing(self):
        run, clock = self.make_run()
        drone_id = run.jobs[0]['drone_id']
        expected, _ = run._flight(run.jobs[0], 10)
        self.schedule(run, order=False)
        run.control('start', 1)
        clock.advance(10)
        frame = run.snapshot()
        drone = next(d for d in frame['drones'] if d['id'] == drone_id)
        self.assertEqual((frame['state'], frame['metrics']['failed'], frame['metrics']['delivered']), ('RUNNING', 1, 0))
        self.assertEqual(drone['position'], expected)
        self.assertEqual(drone['phase'], '模拟应急下降中')
        self.assertNotEqual(drone['position'], run.frame.to_geo(run.scene['drones'][0]['home'], run.scene['drones'][0]['alt']))
        clock.advance(15)
        midway = next(d for d in run.snapshot()['drones'] if d['id'] == drone_id)
        self.assertAlmostEqual(midway['position']['alt'], expected['alt'] / 2)
        terminal = self.finish(run, clock)
        stopped = next(d for d in terminal['drones'] if d['id'] == drone_id)
        self.assertEqual((terminal['time'], terminal['end_reason'], stopped['position']['alt']), (40, 'COMPLETED', 0))
        self.assertTrue(stopped['faulted'])
        self.assertFalse(any(e['kind'] in ('DELIVERED', 'RETURNED') for e in terminal['events']))

    def test_route_fault_at_exact_takeoff_prevents_departure_and_releases_drone(self):
        run, clock = self.make_run()
        drone_id = run.jobs[0]['drone_id']
        self.schedule(run, kind='ROUTE_UNREACHABLE', at=run.jobs[0]['start'])
        run.pending_order_count = 1  # A known future order keeps the stream open.
        run.control('start', 1)
        frame = run.snapshot()
        self.assertEqual(frame['metrics']['failed'], 1)
        self.assertFalse(any(e['kind'] == 'DEPARTED' for e in frame['events']))
        self.assertEqual(next(d for d in frame['drones'] if d['id'] == drone_id)['phase'], '站内待命')
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        self.assertEqual(run.jobs[-1]['start'], 0)
        self.assertEqual(self.finish(run, clock)['metrics']['delivered'], 1)

    def test_mixed_success_failure_and_rejection_remain_distinct(self):
        run, clock = self.make_run(4)
        self.schedule(run)
        run.add_order((0, 0), (100, 100), 99, 3600)
        run.control('start', 1)
        result = self.finish(run, clock)
        self.assertGreater(result['metrics']['delivered'], 0)
        self.assertGreater(result['metrics']['failed'], 0)
        self.assertEqual(result['metrics']['rejected'], 1)
        self.assertEqual(result['metrics']['accepted'], result['metrics']['delivered'] + result['metrics']['failed'])

    def test_all_queued_orders_on_failed_aircraft_end_explicitly(self):
        run, clock = self.make_run(8)
        self.schedule(run)
        drone = run.jobs[0]['drone_id']
        queue = [j['id'] for j in run.jobs if j['drone_id'] == drone]
        self.assertGreater(len(queue), 1)
        run.control('start', 1)
        result = self.finish(run, clock)
        self.assertTrue(all(o.get('outcome') == 'FAILED' for o in result['orders'] if o['id'] in queue))
        self.assertEqual(sum(e['kind'] == 'ORDER_FAILED' for e in result['events']), len(queue))

    def test_failed_drone_is_excluded_from_new_dispatch_without_changing_strategy(self):
        run, clock = self.make_run()
        self.schedule(run)
        run.pending_order_count = 1
        run.control('start', 1)
        clock.advance(11)
        run.sync()
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        order = run.orders[-1]
        self.assertNotEqual(order['drone_id'], run.jobs[0]['drone_id'])
        candidate = next(c for c in order['candidates'] if c['drone_id'] == run.jobs[0]['drone_id'])
        self.assertFalse(candidate['eligible'])
        self.assertIn('故障停用', candidate['reason'])

    def test_pause_does_not_fire_fault_and_resume_preserves_trigger_time(self):
        run, clock = self.make_run()
        self.schedule(run)
        run.control('start', 1)
        clock.advance(5)
        run.control('pause')
        before = run.snapshot()
        clock.advance(10000)
        self.assertEqual(run.snapshot(), before)
        run.control('resume')
        clock.advance(5)
        self.assertEqual(run.snapshot()['faults'][0]['processed_at'], 10)

    def test_registration_and_processing_are_idempotent_including_after_stop(self):
        run, clock = self.make_run()
        self.schedule(run)
        self.schedule(run)
        run.control('start', 1)
        first = self.finish(run, clock)
        for _ in range(3):
            self.schedule(run)
            clock.advance(10000)
            run.control('stop')
            self.assertEqual(run.snapshot(), first)
        self.assertEqual(sum(e['kind'] == 'FAULT_TRIGGERED' for e in first['events']), 1)
        self.assertEqual(sum(e['kind'] == 'EMERGENCY_ENDED' for e in first['events']), 1)
        with self.assertRaises(ValueError):
            self.schedule(run, at=11)

    def test_large_and_small_clock_steps_produce_identical_events_and_metrics(self):
        results = []
        for step in (1, 1000000):
            run, clock = self.make_run(4)
            self.schedule(run)
            run.control('start', 1)
            while run.state != 'STOPPED':
                clock.advance(step)
                run.sync()
            frame = run.snapshot()
            results.append({key: frame[key] for key in ('time', 'orders', 'drones', 'events', 'metrics', 'faults')})
        self.assertEqual(*results)

    def test_future_or_stage_mismatched_faults_are_skipped_without_extending_run(self):
        for kind, at in [('DRONE_FAILURE', 99999), ('ROUTE_UNREACHABLE', 10)]:
            run, clock = self.make_run()
            expected = run.jobs[0]['return_at']
            self.schedule(run, kind=kind, at=at)
            run.control('start', 1)
            frame = self.finish(run, clock)
            self.assertEqual(frame['faults'][0]['status'], 'SKIPPED')
            self.assertEqual((frame['time'], frame['metrics']['delivered']), (expected, 1))

    def test_equal_time_faults_have_stable_id_order_and_no_second_emergency(self):
        run, clock = self.make_run()
        self.schedule(run, fault_id='z')
        self.schedule(run, fault_id='a')
        run.control('start', 1)
        frame = self.finish(run, clock)
        self.assertEqual({f['id']: f['status'] for f in frame['faults']}, {'a': 'TRIGGERED', 'z': 'SKIPPED'})
        self.assertEqual(len(run.emergencies), 1)

    def test_return_leg_failure_does_not_undo_success(self):
        run, clock = self.make_run()
        job = run.jobs[0]
        self.schedule(run, at=(job['delivered_at'] + job['return_at']) / 2)
        run.control('start', 1)
        frame = self.finish(run, clock)
        self.assertEqual((frame['metrics']['delivered'], frame['metrics']['failed']), (1, 0))
        self.assertEqual(frame['orders'][0]['state'], '已送达')
        self.assertFalse(any(e['kind'] == 'RETURNED' for e in frame['events']))

    def test_route_fault_cannot_retroactively_cancel_an_emitted_takeoff(self):
        run, clock = self.make_run()
        run.control('start', 1)  # Departure at time zero is already committed.
        self.schedule(run, kind='ROUTE_UNREACHABLE', at=0)
        run.sync()
        self.assertEqual(run.faults[0]['status'], 'SKIPPED')
        self.assertEqual(self.finish(run, clock)['metrics']['delivered'], 1)

    def test_inflight_fault_scheduled_before_takeoff_is_skipped(self):
        run, clock = self.make_run()
        self.schedule(run, at=0)
        run.control('start', 1)
        frame = self.finish(run, clock)
        self.assertEqual(frame['faults'][0]['status'], 'SKIPPED')
        self.assertEqual(frame['metrics']['failed'], 0)

    def test_fault_at_delivery_boundary_fails_before_delivery_is_committed(self):
        run, clock = self.make_run()
        self.schedule(run, at=run.jobs[0]['delivered_at'])
        run.control('start', 1)
        frame = self.finish(run, clock)
        self.assertEqual((frame['metrics']['failed'], frame['metrics']['delivered']), (1, 0))
        self.assertFalse(any(e['kind'] == 'DELIVERED' for e in frame['events']))

    def test_manual_stop_freezes_emergency_and_skips_future_faults(self):
        run, clock = self.make_run()
        self.schedule(run)
        self.schedule(run, fault_id='later', at=20)
        run.control('start', 1)
        clock.advance(15)
        run.control('stop')
        before = run.snapshot()
        self.assertEqual(before['end_reason'], 'MANUAL')
        self.assertEqual(before['faults'][1]['status'], 'SKIPPED')
        clock.advance(10000)
        self.assertEqual(run.snapshot(), before)

    def test_reroute_lateness_is_success_plus_late_not_failure(self):
        run, clock = self.make_run(0)
        preview, _ = self.make_run(0)
        preview.add_order((-3400, 100), (-2400, 500), 1, 3600)
        deadline = preview.jobs[0]['delivered_at'] + .1
        run.add_order((-3400, 100), (-2400, 500), 1, deadline)
        run.change_zone('detour', -2800, 300, 150)
        self.assertFalse(run.blocked)
        self.assertGreater(run.jobs[0]['delivered_at'], deadline)
        run.control('start', 1)
        clock.advance(deadline + .01)
        self.assertTrue(run.snapshot()['orders'][0]['overdue'])
        frame = self.finish(run, clock)
        self.assertEqual((frame['metrics']['delivered'], frame['metrics']['late_delivered'], frame['metrics']['on_time'], frame['metrics']['failed']), (1, 1, 0, 0))
        self.assertTrue(frame['orders'][0]['late_delivered'])
        self.assertEqual(frame['orders'][0]['state'], '已送达')

    def test_old_checkpoints_without_fault_fields_still_load(self):
        run, _ = self.make_run()
        record = run.to_record()
        record.pop('faults'); record.pop('emergencies')
        restored = DeliveryRun.from_record(json.loads(json.dumps(record)))
        self.assertEqual(restored.faults, [])
        self.assertEqual(restored.emergencies, {})
        self.assertEqual(restored.snapshot()['metrics'], run.snapshot()['metrics'])

    def test_invalid_targets_and_times_are_rejected(self):
        for changes in ({'order_id': None, 'drone_id': None}, {'order_id': 'unknown'},
                        {'drone_id': 'unknown', 'order_id': None}, {'at': float('nan')},
                        {'at': -1}, {'kind': 'REAL_AIRCRAFT_COMMAND'}, {'drone_id': 'x'}):
            run, _ = self.make_run()
            spec = {'fault_id': 'one', 'kind': 'DRONE_FAILURE', 'at': 10, 'order_id': run.jobs[0]['id']}
            spec.update(changes)
            with self.assertRaises(ValueError): run.schedule_fault(**spec)
            self.assertEqual(run.faults, [])


class FaultPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'faults.sqlite3'
        api.close_storage()
        api.initialize_storage(self.path)
        self.clock = Clock()
        self.run = DeliveryRun(114.0579, 22.5431, order_count=1, clock=self.clock)
        api.register_run(self.run, 'test', {})
        self.request = api.FaultRequest(id='one', kind='DRONE_FAILURE', at=10, order_id=self.run.jobs[0]['id'])

    def tearDown(self):
        api.close_storage()
        self.directory.cleanup()

    def restart(self):
        api.close_storage(); api.initialize_storage(self.path)
        run = api.get_run(self.run.id)
        run.clock = self.clock; run.anchor = self.clock()
        return run

    def test_pending_fault_survives_restart_and_does_not_fire_while_recovered_paused(self):
        api.schedule_run_fault(self.run.id, self.request)
        self.run.control('start', 1)
        self.clock.advance(5)
        api.save_run(self.run.id)
        restored = self.restart()
        self.clock.advance(1000)
        self.assertEqual(restored.snapshot()['faults'][0]['status'], 'PENDING')
        self.assertEqual(restored.elapsed, 5)
        restored.control('resume')
        self.clock.advance(5)
        self.assertEqual(restored.snapshot()['metrics']['failed'], 1)

    def test_mid_emergency_and_terminal_restore_preserve_position_metrics_and_idempotency(self):
        api.schedule_run_fault(self.run.id, self.request)
        self.run.control('start', 1)
        self.clock.advance(20)
        before = api.save_run(self.run.id)
        restored = self.restart()
        after = api.run_snapshot(restored.id)
        for key in ('time', 'orders', 'drones', 'metrics', 'faults'):
            self.assertEqual(before[key], after[key])
        api.schedule_run_fault(restored.id, self.request)
        restored.control('resume')
        self.clock.advance(100000)
        terminal = api.save_run(restored.id)
        self.restart()
        self.clock.advance(100000)
        reloaded = api.run_snapshot(restored.id)
        for key in ('time', 'orders', 'drones', 'metrics', 'faults', 'end_reason'):
            self.assertEqual(terminal[key], reloaded[key])
        self.assertEqual(sum(e['kind'] == 'FAULT_TRIGGERED' for e in reloaded['events']), 1)

    def test_failed_storage_rolls_back_fault_before_retry(self):
        with self.assertLogs('backend.delivery_api', level='ERROR'), patch.object(api.store, 'save', side_effect=sqlite3.OperationalError('disk full')):
            with self.assertRaises(HTTPException): api.schedule_run_fault(self.run.id, self.request)
        self.assertEqual(self.run.faults, [])
        self.assertEqual(len(api.schedule_run_fault(self.run.id, self.request)['faults']), 1)

    def test_conflicting_request_is_409_and_does_not_change_fault(self):
        api.schedule_run_fault(self.run.id, self.request)
        with self.assertRaises(HTTPException) as error:
            api.schedule_run_fault(self.run.id, self.request.model_copy(update={'at': 11}))
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.run.faults[0]['at'], 10)

    def test_version_four_export_import_preserves_fault_and_legacy_exports_remain_readable(self):
        api.schedule_run_fault(self.run.id, self.request)
        self.run.control('start', 1)
        self.clock.advance(20)
        document = api.export_run(self.run.id)
        self.assertEqual(document['schema_version'], 4)
        imported = api.import_scene(api.ImportRequest(request_id='fault-copy', scene=json.loads(json.dumps(document))))
        self.assertNotEqual(imported['id'], self.run.id)
        self.assertEqual(imported['state'], 'PAUSED')
        before = self.run.snapshot()
        for key in ('time', 'orders', 'drones', 'metrics', 'faults'):
            self.assertEqual(imported[key], before[key])
        self.assertEqual(api.import_scene(api.ImportRequest(request_id='fault-copy', scene=document))['id'], imported['id'])
        legacy = DeliveryRun(114, 22, order_count=1).export()
        self.assertEqual(legacy['schema_version'], 1)
        self.assertEqual(len(api.import_scene(api.ImportRequest(request_id='legacy', scene=legacy))['orders']), 1)

    def test_invalid_fault_checkpoint_is_rejected(self):
        api.schedule_run_fault(self.run.id, self.request)
        doc = self.run.export()
        for corrupt in ({}, {**copy.deepcopy(doc['checkpoint']), 'state': 'FLYING'},
                        {**copy.deepcopy(doc['checkpoint']), 'elapsed': -1}):
            with self.assertRaises(HTTPException) as error:
                api.import_scene(api.ImportRequest(request_id='bad', scene={**doc, 'checkpoint': corrupt}))
            self.assertEqual(error.exception.status_code, 422)
