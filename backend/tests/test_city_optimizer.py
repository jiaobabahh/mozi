"""Independent wave-level tests with deterministic route quotes."""
from copy import deepcopy
from itertools import product
from random import Random
from types import SimpleNamespace
import unittest

from backend.charging_queue import earliest_charging_start
from backend.city_optimizer import optimize


def wave(drones='ABC', orders='123', *, grouped=False):
    fleet = [dict(id=key, capacity=3, station_id='home') for key in drones]
    rules = {key: dict(bound=None, loaded=False, priority=0, merchant='store' if grouped else key)
             for key in orders}
    run = SimpleNamespace(scene={'drones': fleet}, continuous={'tasks': rules}, jobs=[], elapsed=0,
                          emergencies={}, method='shortest', distance_tolerance=.05)
    queue = [dict(id=key, payload_kg=1, created_at=0, deadline_at=1000) for key in orders]
    return run, queue


def quote(drone, members, distance=1, *, pickup=1, start=0, duration=10):
    stops = [dict(id=o['id'], delivered_at=start + duration * (i + 1), deadline_at=o['deadline_at'])
             for i, o in enumerate(members)]
    job = dict(id=members[0]['id'], drone_id=drone['id'], distance_m=distance, pickup_m=pickup,
               start=start, charge_start=0, charge_seconds=start, delivered_at=stops[-1]['delivered_at'],
               deadline_at=stops[-1]['deadline_at'], return_at=stops[-1]['delivered_at'] + 10)
    if len(stops) > 1:
        job['manifest'] = stops
    return job


class CityOptimizerTests(unittest.TestCase):
    def test_only_vehicle_for_second_order_is_not_taken_by_nearest_first(self):
        run, orders = wave('AB', '12')
        values = {('A', '1'): 1, ('B', '1'): 15, ('A', '2'): 20}

        def build(drone, members):
            key = drone['id'], members[0]['id']
            if key not in values:
                raise ValueError('ineligible')
            return quote(drone, members, values[key])

        plan, stats = optimize(run, orders, build)
        self.assertEqual(stats['greedy_assigned'], 1)
        self.assertEqual(stats['greedy_distance_m'], 1)
        self.assertEqual(stats['assigned'], 2)
        self.assertEqual(stats['distance_m'], 35)
        self.assertEqual({j['id']: j['drone_id'] for j in plan}, {'1': 'B', '2': 'A'})
        self.assertFalse(stats['limited'])
        self.assertFalse(run.jobs)

    def test_six_parcels_require_replacing_the_first_positive_pair(self):
        run, orders = wave('ABC', '123456', grouped=True)
        for order, store, weight in zip(orders, 'ABAAAB', (.5, .4, .5, 1.9, 1.9, 1.4)):
            run.continuous['tasks'][order['id']]['merchant'] = store
            order['payload_kg'] = weight
        original = deepcopy((run, orders))

        def build(drone, members, *, base=None):
            self.assertNotIn(drone['id'], [j['drone_id'] for j in run.jobs])
            self.assertLessEqual(sum(o['payload_kg'] for o in members), drone['capacity'])
            self.assertEqual(len({run.continuous['tasks'][o['id']]['merchant'] for o in members}), 1)
            if run.jobs:
                self.assertIsNotNone(base)
            ids = ''.join(o['id'] for o in members)
            return quote(drone, members, 80 if ids == '13' else 100 if len(members) == 1 else 150)

        plan, stats = optimize(run, orders, build)
        self.assertEqual((run, orders), original)
        self.assertEqual((stats['greedy_assigned'], stats['assigned']), (5, 6))
        self.assertEqual((stats['greedy_distance_m'], stats['distance_m']), (330, 450))
        self.assertCountEqual([j['drone_id'] for j in plan], 'ABC')
        self.assertCountEqual([p['id'] for j in plan for p in j['manifest']], '123456')
        self.assertFalse(stats['limited'])
        run.scene['drones'].reverse()
        self.assertEqual(optimize(run, orders, build), (plan, stats))

    def test_method_and_global_distance_eta_tolerance(self):
        run, orders = wave('ABC', '1')

        def build(drone, members):
            distance, pickup, duration = {'A': (109, 1, 5), 'B': (104, 50, 20), 'C': (100, 40, 40)}[drone['id']]
            return quote(drone, members, distance, pickup=pickup, duration=duration)

        for method, winner in [('shortest', 'C'), ('nearest', 'A'), ('distance_eta', 'B')]:
            run.method = method
            self.assertEqual(optimize(run, orders, build)[0][0]['drone_id'], winner)
        run.distance_tolerance = 0
        self.assertEqual(optimize(run, orders, build)[0][0]['drone_id'], 'C')

    def test_inflight_bound_and_urgent_precede_cheaper_larger_combinations(self):
        run, orders = wave('AB', '12345', grouped=True)
        rules = run.continuous['tasks']
        rules['1'].update(bound='A', loaded=True)
        rules['2']['priority'] = 2
        rules['3']['priority'] = 1
        orders[0]['deadline_at'] = 1

        def build(drone, members):
            ids = ''.join(m['id'] for m in members)
            if ids == '1':
                self.assertEqual(drone['id'], 'A')
            if len(ids) > 1 and ids != '45':
                raise ValueError('solo only')
            return quote(drone, members, 500 if ids in ('1', '2') else 1)

        plan, stats = optimize(run, orders, build)
        self.assertEqual([j['id'] for j in plan], ['1', '2'])
        self.assertEqual(stats['assigned'], 2)
        self.assertGreater(plan[0]['delivered_at'], plan[0]['deadline_at'])
        rules['2']['block'] = 'manual'
        self.assertEqual([j['id'] for j in optimize(run, orders, build)[0]], ['1', '3'])

    def test_charger_reservation_order_is_explored_and_templates_are_revalidated(self):
        run, orders = wave('AB', '12')
        orders[0]['deadline_at'], orders[1]['deadline_at'] = 105, 110
        run.continuous['tasks']['1']['priority'] = 2

        def build(drone, members, *, base=None):
            oid = members[0]['id']
            if (drone['id'], oid) not in [('A', '1'), ('B', '2')]:
                raise ValueError('incompatible')
            duration, flight = (70, 10) if oid == '1' else (10, 70)
            reservations = [(j['charge_start'], j['start']) for j in run.jobs]
            at = earliest_charging_start(0, duration, reservations, 1)
            if run.jobs:
                self.assertEqual(base['charge_start'], 0)
            job = quote(drone, members, start=at + duration, duration=flight)
            job.update(charge_start=at, charge_seconds=duration)
            if job['delivered_at'] > job['deadline_at']:
                raise ValueError('time window')
            return job

        plan, stats = optimize(run, orders, build)
        self.assertEqual(stats['greedy_assigned'], 1)
        self.assertEqual(stats['assigned'], 2)
        self.assertEqual([j['id'] for j in plan], ['2', '1'])
        self.assertEqual(plan[1]['charge_start'], plan[0]['start'])
        self.assertFalse(run.jobs)

    def test_preexisting_reservations_and_failed_or_busy_aircraft_are_respected(self):
        run, orders = wave('ABCD', '123', grouped=True)
        run.jobs = [dict(drone_id='A', id='old', return_at=100),
                    dict(drone_id='B', id='failed', return_at=100, cancelled_at=0, held=[])]
        run.emergencies = {'B': {}}
        original = deepcopy(run.jobs)

        def build(drone, members):
            self.assertIn(drone['id'], 'CD')
            reserved = sum(len(j.get('manifest') or [j]) for j in run.jobs if 'cancelled_at' not in j)
            if reserved + len(members) > 3:
                raise ValueError('no slots')
            return quote(drone, members)

        plan, stats = optimize(run, orders, build)
        self.assertEqual(len(plan), 1)
        self.assertEqual(stats['assigned'], 2)
        self.assertEqual(run.jobs, original)
        run.emergencies.update(C={}, D={})
        self.assertEqual(optimize(run, orders, build)[0], [])
        self.assertEqual(optimize(run, [], build)[1]['evaluated'], 0)

    def test_unexpected_builder_error_does_not_leak_speculative_jobs(self):
        run, orders = wave('AB', '12')
        ledger = run.jobs

        def build(drone, members):
            if run.jobs:
                raise RuntimeError('broken route')
            return quote(drone, members)

        with self.assertRaisesRegex(RuntimeError, 'broken route'):
            optimize(run, orders, build)
        self.assertIs(run.jobs, ledger)
        self.assertEqual(run.jobs, [])

    def test_small_wave_matches_exhaustive_assignment_oracle(self):
        random = Random(321)
        run, orders = wave('ABC', '1234')
        for _ in range(24):
            prices = {(d, o): random.randint(1, 100) for d in 'ABC' for o in '1234' if random.random() < .7}

            def build(drone, members):
                pair = drone['id'], members[0]['id']
                if pair not in prices:
                    raise ValueError('ineligible')
                return quote(drone, members, prices[pair])

            options = []
            for choice in product('1234-', repeat=3):
                keys = [(d, k) for d, k in zip('ABC', choice) if k != '-']
                if len(set(choice) - {'-'}) == len(keys) and all(key in prices for key in keys):
                    options.append((-len(keys), sum(prices[key] for key in keys)))
            _, stats = optimize(run, orders, build)
            self.assertFalse(stats['limited'])
            self.assertEqual((-stats['assigned'], stats['distance_m']), min(options))

    def test_large_uniform_wave_has_deterministic_limits_and_keeps_baseline(self):
        run, orders = wave([f'D{i:02d}' for i in range(20)], [str(i) for i in range(200)], grouped=True)
        calls = 0

        def build(drone, members):
            nonlocal calls
            calls += 1
            return quote(drone, members)

        plan, stats = optimize(run, orders, build)
        self.assertEqual(stats['evaluated'], calls)
        self.assertLess(calls, 2000)
        self.assertTrue(stats['limited'])
        self.assertGreaterEqual(stats['assigned'], stats['greedy_assigned'])
        self.assertEqual(stats['assigned'], 40)
        self.assertEqual(len({j['drone_id'] for j in plan}), 20)
        self.assertEqual(optimize(run, orders, build), (plan, stats))
        self.assertFalse(run.jobs)
