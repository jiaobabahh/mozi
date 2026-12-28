"""Business corridors, end-of-trip reserve and charging in a continuous run."""
import unittest
from itertools import product
from math import ceil
from types import SimpleNamespace

from algorithms.city_delivery import CHARGE_PER_SECOND, LocalFrame
from backend.continuous_routes import route
from backend.fulfillment.forecast import _leg
from backend.fulfillment.routing import GOALS, LANES, RESERVE, energy_budget, km, route as corridor


class ContinuousRouteTests(unittest.TestCase):
    def setUp(self):
        self.run_model = SimpleNamespace(frame=LocalFrame(114.0524, 22.5475))
        self.drone = dict(id='SIM-01', home=(0, 0), capacity=3, alt=120)
        self.order = dict(pickup_local=(250, 300), dropoff_local=(1620, 800), payload_kg=0.5)

    def trip(self, **overrides):
        args = dict(run=self.run_model, drone=self.drone, order=self.order, ready=4.78, battery=90,
                    origin=(200.5, 0.5), loaded=False, goal='time', closed='', slots=1, reservations=[])
        return route(**dict(args, **overrides))

    def geo(self, point):
        p = self.run_model.frame.to_geo(point)
        return dict(longitude=p['lon'], latitude=p['lat'])

    def test_business_eta_and_energy_then_empty_return(self):
        origin, pickup = self.geo((200.5, 0.5)), self.geo(self.order['pickup_local'])
        target, home = self.geo(self.order['dropoff_local']), self.geo(self.drone['home'])
        approach = km(origin, pickup)
        flight = corridor(pickup, target, 500, 'time', 'express')
        outward = _leg(origin, False, flight, approach)
        budget = energy_budget(dict(telemetry_fresh=True, battery=90), flight, approach)
        job = self.trip(closed='express')
        self.assertEqual(job['lane'], 'direct')
        self.assertEqual(job['delivered_at'], 4.78 + outward['seconds'])
        self.assertEqual(job['battery_at_delivery'], budget['arrival_pct'])
        self.assertEqual(job['delivery_distance_m'], outward['distance_m'])
        self.assertEqual(job['pickup_m'], round(approach * 1000))
        self.assertEqual(job['return_at'], job['delivered_at'] + ceil(km(target, home) * 130))
        self.assertAlmostEqual(job['battery_after'], budget['arrival_pct'] - round(km(target, home) * 3, 1))
        self.assertEqual(job['timeline'][-1], dict(time=job['return_at'], **self.run_model.frame.to_geo((0, 0))))

    def test_all_lane_closures_and_both_loading_states_have_exact_waypoints(self):
        for goal, closed, loaded in product(GOALS, ['', *LANES], (False, True)):
            with self.subTest(goal=goal, closed=closed, loaded=loaded):
                job = self.trip(goal=goal, closed=closed, loaded=loaded)
                self.assertNotEqual(job['lane'], closed)
                times = [p['time'] for p in job['timeline']]
                self.assertEqual(times, sorted(set(times)))
                points = {p['time']: p for p in job['timeline']}
                for milestone, place in [('pickup_at', 'pickup'), ('depart_at', 'pickup'),
                                         ('handoff_at', 'dropoff'), ('delivered_at', 'dropoff')]:
                    at = job[milestone]
                    self.assertEqual(points[at], dict(time=at, **job[place]))
                self.assertAlmostEqual(job['delivered_at'] - job['handoff_at'], 45)
                self.assertEqual(job['timeline'][0], dict(time=4.78, **self.run_model.frame.to_geo((200.5, 0.5))))
                if loaded:
                    self.assertEqual(job['pickup_m'], 0)
                    self.assertEqual(job['depart_at'], job['start'])
                    self.assertEqual(job['pickup'], self.run_model.frame.to_geo((200.5, 0.5)))
                else:
                    self.assertAlmostEqual(job['depart_at'] - job['pickup_at'], 120)
                if closed == 'direct':
                    self.assertTrue(any(job['delivered_at'] < t < job['return_at'] for t in times))
                    if not loaded:
                        self.assertTrue(any(job['start'] < t < job['pickup_at'] for t in times))

    def test_shared_charging_and_next_launch_without_moving_the_drone(self):
        busy = [(20, 135), (150, 180)]
        job = self.trip(origin=(3, 4), battery=15, ready=1, reservations=busy)
        self.assertEqual(job['charge_start'], 180)
        self.assertEqual(job['charge_seconds'], (100 - 15) / CHARGE_PER_SECOND)
        self.assertEqual(job['start'], 180 + job['charge_seconds'])
        self.assertEqual(job['battery_at_charge'], 15)
        self.assertEqual(job['battery_before'], 100)
        self.assertEqual(job['timeline'][0], dict(time=job['start'], **self.run_model.frame.to_geo((3, 4))))
        self.assertGreaterEqual(job['battery_after'], RESERVE)
        self.assertEqual(self.trip(origin=(0, 0), battery=15, slots=2, reservations=busy)['charge_start'], 4.78)
        self.assertEqual(busy, [(20, 135), (150, 180)])
        next_job = self.trip(origin=self.drone['home'], ready=job['return_at'], battery=job['battery_after'])
        self.assertEqual(job['timeline'][-1], next_job['timeline'][0])
        self.assertEqual(next_job['battery_before'], job['battery_after'])

    def test_must_reserve_return_energy_and_cannot_invent_charging(self):
        full = self.trip(origin=(0, 0), battery=100)
        threshold = round(100 - full['battery_after'] + RESERVE, 1)
        at_limit = self.trip(origin=(0, 0), battery=threshold, slots=0)
        self.assertEqual(at_limit['battery_after'], RESERVE)
        self.assertEqual(at_limit['charge_seconds'], 0)
        with self.assertRaisesRegex(ValueError, '充电位'):
            self.trip(origin=(0, 0), battery=threshold - 0.1, slots=0)
        for loaded, origin in [(True, (0, 0)), (False, (5.1, 0))]:
            with self.assertRaisesRegex(ValueError, '返站余电'):
                self.trip(origin=origin, battery=11, loaded=loaded)

    def test_dropoff_at_base_needs_no_additional_flight(self):
        job = self.trip(order=dict(self.order, dropoff_local=(0, 0)))
        self.assertEqual(job['delivered_at'], job['return_at'])
        self.assertEqual(job['battery_after'], job['battery_at_delivery'])
        self.assertEqual(job['timeline'][-1]['time'], job['return_at'])
        self.assertEqual(job['distance_m'], job['delivery_distance_m'])

    def test_dispatch_minimum_applies_only_before_collecting_the_parcel(self):
        short = dict(self.order, pickup_local=(0, 0), dropoff_local=(50, 0))
        self.assertEqual(self.trip(origin=(0, 0), order=short, battery=20)['charge_seconds'], 0)
        self.assertGreater(self.trip(origin=(0, 0), order=short, battery=19)['charge_seconds'], 0)
        self.assertEqual(self.trip(origin=(0, 0), order=short, loaded=True, battery=19)['charge_seconds'], 0)
        with self.assertRaisesRegex(ValueError, '出发门槛'):
            self.trip(origin=(6, 0), order=short, battery=19)

    def test_impossible_round_trips_and_invalid_inputs(self):
        with self.assertRaisesRegex(ValueError, '满电'):
            self.trip(origin=(0, 0), order=dict(pickup_local=(0, 0), dropoff_local=(9500, 0), payload_kg=3))
        for args in (dict(goal='unknown'), dict(closed='other'), dict(battery=101),
                     dict(order=dict(self.order, payload_kg=4)),
                     dict(order=dict(self.order, dropoff_local=(9000, 9000)))):
            with self.assertRaises(ValueError):
                self.trip(**args)
