import sys
import unittest
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.delivery_runtime import DeliveryRun
from backend.delivery_api import RunRequest, ImportRequest, create_run, import_scene, runs, creation_keys
from backend import delivery_api


class Clock:
    def __init__(self): self.value = 0.0
    def __call__(self): return self.value
    def advance(self, seconds): self.value += seconds


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        delivery_api.close_storage()
        delivery_api.initialize_storage(Path(self.directory.name) / 'delivery.sqlite3')

    def tearDown(self):
        delivery_api.close_storage()
        self.directory.cleanup()

    def make_run(self, **kwargs):
        clock = Clock()
        return DeliveryRun(114.0579, 22.5431, clock=clock, **kwargs), clock

    def test_clock_pause_resume_and_speed_are_server_owned(self):
        run, clock = self.make_run(order_count=2)
        clock.advance(10)
        self.assertEqual(run.snapshot()['time'], 0)
        run.control('start', 10)
        clock.advance(5)
        first = run.snapshot()
        self.assertEqual(first['time'], 50)
        run.control('pause')
        clock.advance(200)
        self.assertEqual(first['drones'], run.snapshot()['drones'])
        self.assertEqual(run.snapshot()['time'], 50)
        run.control('resume', 2)
        clock.advance(5)
        self.assertEqual(run.snapshot()['time'], 60)
        run.control('stop')
        clock.advance(100)
        self.assertEqual(run.snapshot()['time'], 60)
        with self.assertRaises(ValueError): run.control('resume')

    def test_new_order_never_rewrites_flying_job_and_queue_respects_return(self):
        run, clock = self.make_run(order_count=1)
        original = run.snapshot()['plan']['optimized']['jobs'][0]
        run.control('start', 1)
        clock.advance(20)
        run.add_order((-3400, 100), (-3200, 200), 1, 3600, 'new-order')
        self.assertEqual(run.jobs[0], original)
        assigned = run.jobs[-1]
        for previous in run.jobs[:-1]:
            if assigned['drone_id'] == previous['drone_id']:
                self.assertGreaterEqual(assigned['start'], previous['return_at'])
        self.assertEqual(run.orders[-1]['created_at'], 20)
        self.assertIn('预计等待', run.orders[-1]['explanation'])

    def test_deadline_and_payload_rejections_have_candidate_reasons(self):
        run, _ = self.make_run()
        run.add_order((4000, 3000), (-4000, -3000), 1, 60, 'deadline')
        self.assertFalse(run.orders[-1]['accepted'])
        self.assertTrue(all('时限' in c['reason'] for c in run.orders[-1]['candidates']))
        run.add_order((0, 500), (100, 500), 4, 3600)
        self.assertIn('载重不足', run.orders[-1]['explanation'])

    def test_deadline_excludes_shorter_but_busy_aircraft(self):
        run, _ = self.make_run()
        # Keep one aircraft at each station so the western candidate cannot be
        # replaced by an identical idle aircraft at the same home.
        run.scene['drones'] = run.scene['drones'][:2]
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        run.jobs[0]['return_at'] = 10000
        run.add_order((-3400, 100), (-3200, 500), 1, 1800)
        decision = run.orders[-1]
        self.assertTrue(decision['accepted'])
        self.assertEqual(decision['drone_id'], run.scene['drones'][1]['id'])
        west, east = decision['candidates']
        self.assertLess(west['distance_m'], east['distance_m'])
        self.assertFalse(west['eligible'])
        self.assertIn('时限', west['reason'])

    def test_order_idempotency_and_invalid_values(self):
        run, _ = self.make_run()
        args = ((-3400, 100), (-3200, 200), 1, 3600, 'same')
        self.assertEqual(run.add_order(*args), run.add_order(*args))
        self.assertEqual(len(run.orders), 1)
        with self.assertRaises(ValueError): run.add_order((-3400, 100), (-3200, 200), 2, 3600, 'same')
        with self.assertRaises(ValueError): run.add_order((float('nan'), 0), (0, 0), 1, 3600)
        with self.assertRaises(ValueError): run.control('start', float('nan'))
        self.assertEqual(run.state, 'READY')

    def test_milestone_events_delivered_before_return_and_no_duplicates(self):
        run, clock = self.make_run(order_count=1)
        job = run.jobs[0]
        run.control('start', 1)
        clock.advance(job['delivered_at'])
        snapshot = run.snapshot()
        self.assertEqual(snapshot['metrics']['delivered'], 1)
        self.assertEqual(snapshot['orders'][0]['state'], '已送达')
        self.assertFalse(any(e['kind'] == 'RETURNED' for e in snapshot['events']))
        events = run.snapshot()['events']
        self.assertEqual(events, run.snapshot()['events'])
        clock.advance(job['return_at'] - job['delivered_at'] + 1)
        self.assertEqual(sum(e['kind'] == 'RETURNED' for e in run.snapshot()['events']), 1)
        self.assertGreaterEqual(run.snapshot()['drones'][0]['battery'], 25)

    def test_creation_retry_reuses_instance(self):
        request = RunRequest(order_count=0, request_id='unit-test-create')
        first = create_run(request)
        try:
            self.assertEqual(first['id'], create_run(request)['id'])
        finally:
            runs.pop(first['id'], None)
            creation_keys.pop(request.request_id, None)

    def test_temporary_zone_replans_future_route_without_position_jump(self):
        run, clock = self.make_run()
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        run.control('start', 1)
        clock.advance(5)
        before = run.snapshot()
        distance = run.jobs[0]['distance_m']
        run.change_zone('zone', -3300, 300, 60)
        after = run.snapshot()
        self.assertFalse(run.blocked)
        self.assertGreater(run.jobs[0]['distance_m'], distance)
        for key in ('lon', 'lat'):
            self.assertAlmostEqual(before['drones'][0]['position'][key], after['drones'][0]['position'][key])
        points = run.jobs[0]['timeline']
        for a, b in zip(points, points[1:]):
            if a['time'] >= run.elapsed:
                self.assertTrue(run.planner.visible(run._geo_to_local(a), run._geo_to_local(b)))
        self.assertGreaterEqual(run.jobs[0]['battery_after'], 25)

    def test_unreachable_dropoff_pauses_run_and_removal_recovers(self):
        run, clock = self.make_run()
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        run.control('start', 1)
        clock.advance(5)
        run.change_zone('blocked', -3200, 500, 100)
        self.assertTrue(run.blocked)
        self.assertEqual(run.state, 'PAUSED')
        clock.advance(100)
        self.assertEqual(run.snapshot()['time'], 5)
        with self.assertRaises(ValueError): run.control('resume')
        run.change_zone('blocked', remove=True)
        self.assertFalse(run.blocked)
        self.assertEqual(run.state, 'PAUSED')
        run.control('resume')

    def test_zone_covering_aircraft_rejected_without_changing_airspace(self):
        run, _ = self.make_run()
        with self.assertRaises(ValueError): run.change_zone('unsafe', -3500, 0, 100)
        self.assertEqual(run.zones, [])

    def test_saved_scene_reproduces_schedule_and_restores_paused(self):
        run, clock = self.make_run(order_count=3)
        run.control('start', 1)
        clock.advance(10)
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        document = run.export()
        restored = import_scene(ImportRequest(request_id='unit-test-import', scene=document))
        try:
            self.assertEqual(restored['state'], 'PAUSED')
            self.assertEqual(restored['time'], document['time'])
            self.assertEqual(restored['plan']['optimized']['jobs'], run.jobs)
            self.assertEqual(restored['metrics'], run.metrics())
        finally:
            runs.pop(restored['id'], None)
            creation_keys.pop('scene:unit-test-import', None)

    def test_saved_scene_with_airspace_changes_replays_same_remaining_routes(self):
        run, clock = self.make_run()
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        run.control('start', 1)
        clock.advance(5)
        run.change_zone('saved-zone', -3300, 300, 60)
        document = run.export()
        restored = import_scene(ImportRequest(request_id='unit-test-zone-import', scene=document))
        try:
            self.assertEqual(restored['plan']['optimized']['jobs'], run.jobs)
            self.assertEqual(restored['zones'], run.zones)
            self.assertEqual(restored['drones'], run.snapshot()['drones'])
        finally:
            runs.pop(restored['id'], None)
            creation_keys.pop('scene:unit-test-zone-import', None)


if __name__ == '__main__': unittest.main()
