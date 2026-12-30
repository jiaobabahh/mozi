"""Compare the optional broad phase with the production conflict walk."""
import copy
import random
import unittest
from types import SimpleNamespace

from backend import delivery_rolling, trip_coordination as trips
from backend.delivery_runtime import DeliveryRun
from experiments.urban_audit import audit
from experiments.urban_separation import accelerated


def leg(drone, p, q, z=120, at=0., duration=60.):
    def point(t, xy):
        return dict(time=t, xy=xy, alt=z)

    first, last = point(at, p), point(at + duration, q)
    return dict(drone_id=drone, start=at, pickup_at=at, depart_at=at,
                handoff_at=at + duration, delivered_at=at + duration,
                return_at=at + duration, pickup=first, dropoff=last,
                timeline=[first, last])


def schedule(separate, run, candidate):
    result = copy.deepcopy(candidate)
    try:
        separate(run, result)
    except ValueError as error:
        return str(error)
    return result


def short_run():
    # Shared launch pad, simultaneous pairs, heterogeneous batteries, an
    # overloaded order and a second wave while the first fleet is in flight.
    fleet = ['A', 'B', 'C', 'D']
    scenario = dict(name='小型城市压测', city_name='深圳', center=dict(lon=114.06, lat=22.54),
                    stations=[dict(id='S', name='基地', x=0, y=0, charging_slots=1)],
                    drones=[dict(id=d, station_id='S', battery_percent=15 if i == 3 else 90)
                            for i, d in enumerate(fleet)], orders=[], obstacles=[])
    config = dict(source='sample', coordinated=True, city_network=True, tasks={},
                  origins={d: [0, 0] for d in fleet}, slots={'S': 1}, free={})
    run = DeliveryRun(114.06, 22.54, scenario=scenario, dispatch_mode='rolling',
                      continuous=config, clock=lambda: 0)
    run.recording.preview = True
    for i, x in enumerate([300, 300, -300, 100, 100, 300, 100, -300]):
        delivery_rolling.submit(run, [x, 200], [x, -200], 8 if i == 7 else 1,
                                1200, order_id=str(i), release_at=[0, 0, 1, 3, 3, 60, 90, 91][i],
                                batch=True)
    run.control('start')
    delivery_rolling.advance(run, 5000)
    return run


class UrbanSeparationTests(unittest.TestCase):
    def setUp(self):
        self.normal = trips.separate
        self.run = SimpleNamespace(city_network=True, continuous={'source': 'sample'},
                                   faults=[], rolling={'airways': {'closed': []}},
                                   elapsed=0, jobs=[], _geo_to_local=lambda p: p['xy'])
        self.candidate = leg('A', (-300, 0), (300, 0))

    def compare(self, peers, job=None):
        self.run.jobs = peers
        candidate = self.candidate if job is None else job
        expected = schedule(self.normal, self.run, candidate)
        actual = schedule(trips.separate, self.run, candidate)
        self.assertEqual(actual, expected)
        return actual

    def test_pad_thresholds_and_last_legal_start(self):
        with accelerated():
            for y, t, delay in [(10, 0, 0), (9.999, 0, 20), (0, -20, 0),
                                (0, -19.999, 5), (0, -15, 5)]:
                result = self.compare([leg('B', (-300, y), (0, 700), 160, t)])
                self.assertEqual(result.get('separation_seconds', 0), delay)
            for end in (160, 160.001):
                peer = leg('B', (-300, 0), (0, 700), 160, duration=200)
                peer['depart_at'] = end
                result = self.compare([peer])
                if end == 160:
                    self.assertEqual(result['separation_seconds'], 180)
                else:
                    self.assertEqual(result, '三分钟内没有可用的错峰起飞时隙')

    def test_tangent_trajectories_and_vertical_layer_boundary(self):
        with accelerated():
            for offset, altitude, conflict in [(30, 135, True), (30, 135.001, False),
                                                (30.001, 120, False), (29.999, 120, True)]:
                peer = leg('B', (-300, offset), (300, offset), altitude)
                result = self.compare([peer])
                self.assertEqual(bool(result.get('separation_seconds')), conflict)

    def test_simultaneous_reasons_and_changed_trial_prefix(self):
        pad = leg('B', (-300, 0), (0, 700), 160)
        crossing = leg('C', (0, -300), (0, 300))
        with accelerated():
            both = self.compare([pad, crossing])
            self.assertEqual(both['separation_reason'], '相邻起降或交接时隙、航段接近')
            self.assertEqual(self.compare([pad])['separation_reason'], '相邻起降或交接时隙')
            self.assertEqual(self.compare([crossing])['separation_reason'], '航段接近')
            self.assertEqual(self.compare([pad, crossing]), both)
            self.assertEqual(self.compare([dict(crossing, drone_id='A')]), self.candidate)
            self.assertEqual(self.compare([dict(crossing, cancelled_at=0)]), self.candidate)

    def test_repeated_seeded_crossings_and_unsupported_inputs(self):
        rng = random.Random(586)
        with accelerated():
            for _ in range(100):
                peers = [leg(str(i), (x, -300), (x, 300), rng.choice([120, 120, 160]),
                             rng.uniform(-100, 180), rng.uniform(20, 90))
                         for i, x in enumerate(rng.choices(range(-300, 301, 50), k=6))]
                self.compare(peers)
            peer = leg('B', (0, -300), (0, 300))
            held = self.compare([peer], dict(self.candidate, loaded=True))
            self.assertIn('review_reason', held)
            self.run.rolling['airways']['closed'] = ['E001']
            self.compare([peer])

    def test_short_shared_fleet_produces_identical_ledger(self):
        original = short_run()
        with accelerated():
            trial = short_run()
        self.assertIs(trips.separate, self.normal)
        self.assertTrue(any(job.get('manifest') for job in trial.jobs))
        self.assertTrue(any(job.get('separation_seconds') for job in trial.jobs))
        self.assertGreaterEqual(len({job['drone_id'] for job in trial.jobs}), 3)
        self.assertEqual(trial.jobs, original.jobs)
        self.assertEqual(trial.events, original.events)
        self.assertEqual(trial.orders, original.orders)
        self.assertEqual(audit(trial), [])
