"""End-to-end coordination on the rolling simulation clock and isolated stores."""
from collections import Counter
import json
import unittest

from algorithms.city_delivery import DRAIN_PER_KM
from backend import delivery_api as api, platform_bridge as bridge
from backend.delivery_rolling import advance
from backend.delivery_runtime import DeliveryRun
from backend.tests import test_platform_continuous as fixtures


def pooled(run):
    return next(job for job in run.jobs if job.get('manifest'))


def events(run, kind):
    return [event['order_id'] for event in run.events if event['kind'] == kind]


class CoordinationRuntimeTests(unittest.TestCase):
    setUp = fixtures.ContinuousTests.setUp
    tickets = fixtures.ContinuousTests.tickets
    start = fixtures.ContinuousTests.start
    request = fixtures.ContinuousTests.request

    def sample(self, **settings):
        return bridge.Selection(source='sample', mode='continuous', coordinated=True, **settings)

    def test_three_methods_match_review_with_one_physical_trip_per_manifest(self):
        before = self.tickets()
        sample = self.sample()
        review = bridge.preview(sample, self.observer)
        self.assertTrue(review['continuous']['coordinated'])
        self.assertEqual({p['method'] for p in review['plans']}, {'shortest', 'nearest', 'distance_eta'})
        for plan in review['plans']:
            with self.subTest(method=plan['method']):
                request = self.request(sample, review).model_copy(update={
                    'strategy': plan['method'], 'request_id': 'strategy-' + plan['method']})
                run = api.get_run(bridge.save(request, self.dispatch)['id'])
                run.clock = lambda: 0
                run.anchor = 0
                self.assertEqual(run.jobs, [])
                run.control('start')
                self.assertEqual(len(run.jobs), 2)
                self.assertEqual(len(run.orders), 3)
                self.assertEqual(plan['completed_count'], 3)
                self.assertEqual(len(pooled(run)['manifest']), 2)
                stats = plan['coordination']
                self.assertEqual((stats['trips'], stats['pooled_trips'], stats['pooled_orders']), (2, 1, 2))
                self.assertGreater(stats['saved_m'], 0)
                self.assertEqual(stats['staggered_trips'], 1)
                self.assertEqual(stats['delay_seconds'], run.jobs[1]['start'] - run.jobs[0]['start'])
                advance(run, 9000)
                self.assertEqual(run.snapshot()['plan']['optimized'], plan)
                self.assertEqual(run.end_reason, 'COMPLETED')
                self.assertEqual(run.metrics()['on_time'], 3)
        self.assertEqual(before, self.tickets())

    def test_independent_handoffs_one_pickup_one_return_and_physical_metrics(self):
        run, _ = self.start(self.sample())
        trip = pooled(run)
        a, b = trip['manifest']
        self.assertLess(a['delivered_at'], b['handoff_at'])

        def inspect(at):
            advance(run, at)
            state = run.snapshot()
            drone = next(d for d in state['drones'] if d['id'] == trip['drone_id'])
            return drone, {o['id']: o for o in state['orders']}

        drone, orders = inspect(a['handoff_at'])
        self.assertEqual(drone['order_id'], a['id'])
        self.assertEqual(drone['phase'], '交付中')
        self.assertEqual(orders[a['id']]['state'], '交付中')
        self.assertEqual(orders[b['id']]['state'], '配送中')
        drone, orders = inspect(a['delivered_at'])
        self.assertEqual(drone['position'], a['dropoff'])
        self.assertAlmostEqual(drone['battery'], a['battery_at_delivery'])
        self.assertEqual(drone['order_id'], b['id'])
        self.assertEqual(orders[a['id']]['state'], '已送达')
        self.assertEqual(orders[b['id']]['estimated_delivery_at'], b['delivered_at'])
        self.assertNotIn(b['id'], events(run, 'DELIVERED'))
        drone, orders = inspect(b['delivered_at'])
        self.assertEqual(orders[b['id']]['state'], '已送达')
        self.assertEqual(drone['position'], b['dropoff'])
        self.assertAlmostEqual(drone['battery'], b['battery_at_delivery'])
        self.assertEqual(drone['phase'], '返站中')
        self.assertEqual(run.state, 'RUNNING')
        advance(run, 9000)
        self.assertCountEqual(events(run, 'DELIVERED'), [o['id'] for o in run.orders])
        for kind in ('DEPARTED', 'PICKUP', 'DELIVERING', 'RETURNING', 'RETURNED'):
            self.assertCountEqual(events(run, kind), [j['id'] for j in run.jobs], kind)
        final = run.snapshot()
        stats = final['coordination']
        self.assertEqual(final['continuous']['returned'], 2)
        distance = sum(j['distance_m'] for j in run.jobs)
        speed = {d['id']: d['speed'] for d in run.scene['drones']}
        empty = sum((j['pickup_at'] - j['start'] + j['return_at'] - j['delivered_at']) * speed[j['drone_id']]
                    for j in run.jobs)
        busy = sum(j['return_at'] - j['start'] for j in run.jobs)
        self.assertAlmostEqual(final['metrics']['planned_distance_m'], distance)
        self.assertEqual(stats['flown_m'], round(distance, 1))
        self.assertEqual(stats['empty_m'], round(empty, 1))
        self.assertEqual(stats['energy_pct'], round(distance * DRAIN_PER_KM / 1000, 1))
        self.assertEqual(stats['utilization_pct'], round(busy * 100 / (len(speed) * run.elapsed), 1))

    def test_paused_failure_before_pickup_waits_for_other_aircraft_and_reassigns_both_once(self):
        run, _ = self.start(self.sample())
        trip = pooled(run)
        ids = [p['id'] for p in trip['manifest']]
        other = next(j for j in run.jobs if j is not trip)
        advance(run, trip['pickup_at'] - 0.1)
        run.control('pause')
        before = run.snapshot()
        for _ in range(2):
            run.schedule_fault('early', 'DRONE_FAILURE', run.elapsed, drone_id=trip['drone_id'])
        frozen = run.snapshot()
        self.assertEqual(frozen['drones'], before['drones'])
        self.assertEqual(frozen['orders'], before['orders'])
        self.assertEqual([f['status'] for f in frozen['faults']], ['PENDING'])
        run.control('resume')
        advance(run, run.elapsed + 1)
        self.assertEqual(run.faults[0]['status'], 'TRIGGERED')
        self.assertCountEqual(events(run, 'REQUEUED'), ids)
        self.assertEqual(run.snapshot()['dispatch']['waiting_count'], 2)
        self.assertEqual(events(run, 'REASSIGNED'), [])
        self.assertEqual(trip['held'], [])
        advance(run, 9000)
        final = run.snapshot()
        self.assertEqual(final['metrics']['delivered'], 3)
        self.assertEqual(final['coordination']['manual'], 0)
        self.assertEqual(final['coordination']['reassigned'], 2)
        self.assertCountEqual(events(run, 'REASSIGNED'), ids)
        self.assertCountEqual(events(run, 'DELIVERED'), ids + [other['id']])
        self.assertEqual(final['continuous']['returned'], 2)
        self.assertGreater(final['coordination']['flown_m'], final['metrics']['planned_distance_m'])
        self.assertTrue(next(d for d in final['drones'] if d['id'] == trip['drone_id'])['faulted'])
        for order in final['orders']:
            if order['id'] in ids:
                self.assertEqual(order['reassigned_from'], trip['drone_id'])
                self.assertEqual(order['drone_id'], other['drone_id'])
                self.assertGreaterEqual(order['assigned_at'], other['return_at'])

    def test_failure_respects_custody_and_preserves_only_completed_receipts(self):
        original, _ = self.start(self.sample())
        trip = pooled(original)
        a, b = trip['manifest']
        cases = [(trip['pickup_at'], []), (trip['depart_at'] + 1, []),
                 (a['delivered_at'] + 1, [a['id']]), (b['delivered_at'] + 1, [a['id'], b['id']])]
        for at, preserved in cases:
            with self.subTest(at=at):
                run = DeliveryRun.from_record(original.to_record(), clock=lambda: 0)
                run.schedule_fault('late', 'DRONE_FAILURE', at, drone_id=trip['drone_id'])
                advance(run, 9000)
                final = run.snapshot()
                missing = {a['id'], b['id']} - set(preserved)
                self.assertEqual(pooled(run)['preserved'], preserved)
                self.assertCountEqual(pooled(run)['held'], [a['id'], b['id']])
                self.assertCountEqual(events(run, 'ORDER_FAILED'), missing)
                self.assertEqual(events(run, 'REASSIGNED'), [])
                self.assertEqual(events(run, 'REQUEUED'), [])
                self.assertNotIn(trip['id'], events(run, 'RETURNED'))
                self.assertCountEqual(events(run, 'DELIVERED'), [o['id'] for o in run.orders if o['id'] not in missing])
                self.assertEqual(final['coordination']['manual'], len(missing))
                self.assertEqual(final['metrics']['failed'], len(missing))
                self.assertEqual(final['metrics']['delivered'], 3 - len(missing))
                self.assertEqual(final['continuous']['returned'], 1)
                for order in final['orders']:
                    self.assertEqual(bool(order.get('manual_review')), order['id'] in missing)
                    self.assertEqual(order['state'], '已失败' if order['id'] in missing else '已送达')

    def test_no_substitute_after_two_simultaneous_failures_does_not_fabricate_a_delivery(self):
        run, _ = self.start(self.sample())
        for job in run.jobs:
            run.schedule_fault('fault-' + job['drone_id'], 'DRONE_FAILURE', 1, drone_id=job['drone_id'])
        advance(run, 9000)
        state = run.snapshot()
        self.assertEqual(state['state'], 'STOPPED')
        self.assertEqual(state['coordination']['manual'], 3)
        self.assertEqual(state['coordination']['reassigned'], 0)
        self.assertEqual(state['metrics']['failed'], 3)
        self.assertEqual(state['metrics']['delivered'], 0)
        self.assertCountEqual(events(run, 'ORDER_FAILED'), [o['id'] for o in run.orders])
        self.assertFalse(events(run, 'RETURNED'))
        self.assertTrue(all(d['faulted'] for d in state['drones']))
        # The staggered aircraft was still on its pad. Only the first one flew.
        self.assertEqual(sum(e['grounded'] for e in run.emergencies.values()), 1)
        self.assertEqual(state['time'], max(e['until'] for e in run.emergencies.values()))

    def test_between_waypoint_crossing_needs_a_delay_only_at_close_altitudes(self):
        # Orthogonal flights share no pads or waypoints. Both pass through
        # the origin midway between pickup and delivery at the same instant.
        scene = dict(name='交叉航段', city_name='示例', center=dict(lon=114, lat=22),
                     stations=[dict(id='X', name='X', x=-1000, y=0), dict(id='Y', name='Y', x=0, y=-1000)],
                     drones=[dict(id='D1', station_id='X'), dict(id='D2', station_id='Y')],
                     orders=[dict(id='A', pickup=[-500, 0], dropoff=[500, 0]),
                             dict(id='B', pickup=[0, -500], dropoff=[0, 500])], obstacles=[])
        config = dict(source='sample', coordinated=True, slots={'X': 1, 'Y': 1}, free={},
                      origins={'D1': [-1000, 0], 'D2': [0, -1000]},
                      tasks={key: dict(at=0, deadline=900) for key in ('A', 'B')})
        for gap in (40, 0):
            with self.subTest(vertical_meters=gap):
                run = DeliveryRun(114, 22, scenario=scene, continuous=config, dispatch_mode='rolling', clock=lambda: 0)
                # The platform normally assigns distinct 40 m layers. Force a
                # shared layer to exercise horizontal separation independently.
                run.scene['drones'][1]['alt'] = run.scene['drones'][0]['alt'] + gap
                run.control('start')
                advance(run, 9000)
                self.assertEqual(run.metrics()['delivered'], 2)
                self.assertEqual(run.jobs[0]['start'], 0)
                if gap:
                    self.assertEqual(run.jobs[1]['start'], 0)
                else:
                    self.assertIn('航段接近', run.jobs[1]['separation_reason'])
                    self.assertGreater(run.jobs[1]['start'], 0)

    def test_stagger_rechecks_deadline_and_never_shifts_an_existing_trip(self):
        # Mirror paths take 80 seconds to deliver. The second launch needs
        # another 20 seconds at the shared base even at separate altitudes.
        scene = dict(name='错峰边界', city_name='示例', center=dict(lon=114, lat=22),
                     stations=[dict(id='H', name='H', x=0, y=0)],
                     drones=[dict(id=key, station_id='H', speed_mps=14) for key in ('D1', 'D2')],
                     orders=[dict(id=key, pickup=[sign * 140, 0], dropoff=[sign * 280, 0])
                             for key, sign in [('A', 1), ('B', -1)]], obstacles=[])
        first = None
        for deadline, delivered in [(100, 2), (99, 1)]:
            with self.subTest(deadline=deadline):
                config = dict(source='sample', coordinated=True, slots={'H': 1}, free={},
                              origins={'D1': [0, 0], 'D2': [0, 0]},
                              tasks={'A': dict(at=0, deadline=90), 'B': dict(at=0, deadline=deadline)})
                run = DeliveryRun(114, 22, scenario=scene, continuous=config, dispatch_mode='rolling', clock=lambda: 0)
                run.control('start')
                advance(run, 9000)
                self.assertEqual(run.metrics()['delivered'], delivered)
                if delivered == 2:
                    first, second = run.jobs
                    self.assertEqual(second['separation_seconds'], 20)
                    self.assertEqual(second['delivered_at'], deadline)
                    self.assertEqual(events(run, 'STAGGERED'), ['B'])
                else:
                    self.assertEqual(run.jobs, [first])
                    self.assertEqual(events(run, 'REJECTED'), ['B'])
                    self.assertIn('超时', run.orders[1]['explanation'])

    def test_import_rejects_duplicate_receipts_and_unlinked_sync_data(self):
        from backend.delivery_inputs import _import_checkpoint
        run, _ = self.start(self.sample())
        run.control('pause')
        checkpoint = run.export()['checkpoint']
        manifest = next(j['manifest'] for j in checkpoint['jobs'] if j.get('manifest'))
        manifest[1]['id'] = manifest[0]['id']
        with self.assertRaisesRegex(ValueError, '两笔不同订单'):
            _import_checkpoint(checkpoint)
        checkpoint = run.export()['checkpoint']
        checkpoint['rolling']['sync'] = {'orders': []}
        with self.assertRaisesRegex(ValueError, '同步记录'):
            _import_checkpoint(checkpoint)

    def test_portable_export_during_emergency_continues_without_resurrecting_cancelled_trip(self):
        run, _ = self.start(self.sample())
        run.schedule_fault('early', 'DRONE_FAILURE', 1, drone_id=pooled(run)['drone_id'])
        advance(run, 10)
        run.control('pause')
        scene = json.loads(json.dumps(run.export()))
        imported = api.import_scene(api.ImportRequest(request_id='recovery', scene=scene))
        self.assertNotEqual(imported['id'], run.id)
        for key in ('coordination', 'continuous', 'faults', 'drones', 'orders', 'metrics'):
            self.assertEqual(imported[key], run.snapshot()[key], key)
        restored = api.get_run(imported['id'])
        for trial in (run, restored):
            trial.clock = lambda: 0
            trial.control('resume')
            advance(trial, 9000)
            self.assertEqual(trial.end_reason, 'COMPLETED')
            self.assertEqual(trial.snapshot()['coordination']['reassigned'], 2)
            self.assertEqual(len(events(trial, 'FAULT_TRIGGERED')), 1)
        self.assertEqual(restored.jobs, run.jobs)
        self.assertEqual(restored.metrics(), run.metrics())
        self.assertEqual(restored.snapshot()['coordination'], run.snapshot()['coordination'])

    def test_restart_between_handoffs_keeps_pending_fault_and_receipt(self):
        run, _ = self.start(self.sample())
        trip = pooled(run)
        a, b = trip['manifest']
        run.schedule_fault('between', 'DRONE_FAILURE', b['handoff_at'] - 1, drone_id=trip['drone_id'])
        advance(run, a['delivered_at'] + 1)
        before = run.snapshot()
        api.initialize_storage().save(run)
        api.close_storage()
        archive = api.initialize_storage(self.path)
        restored = api.get_run(run.id)
        self.assertEqual(restored.state, 'PAUSED')
        for key in ('orders', 'drones', 'coordination', 'faults'):
            self.assertEqual(restored.snapshot()[key], before[key], key)
        restored.clock = lambda: 0
        restored.control('resume')
        advance(restored, 9000)
        advance(run, 9000)
        self.assertEqual(restored.jobs, run.jobs)
        self.assertEqual(restored.metrics(), run.metrics())
        self.assertEqual(restored.snapshot()['coordination']['manual'], 1)
        self.assertEqual(Counter(events(restored, 'DELIVERED'))[a['id']], 1)
        self.assertEqual(events(restored, 'ORDER_FAILED'), [b['id']])
        archive.save(restored)
        linked = bridge.link(restored.id, self.observer)['linked']
        self.assertTrue(linked['coordinated'])
        self.assertEqual(linked['delivered'], 2)
        self.assertEqual(linked['coordination']['manual'], 1)
