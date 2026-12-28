"""A pooled candidate represents one physical flight with two service deadlines."""
import unittest
from copy import deepcopy
from math import dist
from types import SimpleNamespace

from algorithms.city_delivery import CHARGE_PER_SECOND, DRAIN_PER_KM, LocalFrame, VisibilityPlanner
from backend.continuous_routes import route as business_leg
from backend.coordinated_routes import pair_route
from backend.delivery_runtime import DeliveryRun
from backend.fulfillment.dispatching import PAIR_LOADING_SECONDS


class PairRoutes(unittest.TestCase):
    def setUp(self):
        self.drone = dict(id='D', station_id='H', home=(0, 0), capacity=2, alt=120, speed=14)
        self.a = dict(id='A', pickup_local=(500, 300), dropoff_local=(2550, 600), payload_kg=.8,
                      deadline_at=4800, created_at=0)
        self.b = dict(self.a, id='B', dropoff_local=(2000, -400), payload_kg=.4)
        self.rules = {k:dict(bound=None, block='', loaded=False, closed='', goal='time', station=k)
                      for k in ('A','B')}
        self.fleet = dict(source='orders', tasks=self.rules, origins={'D':[0,0]},
                          free={'A':2,'B':1}, slots={'H':1})
        self.model = SimpleNamespace(frame=LocalFrame(114.05,22.56), continuous=self.fleet,
                                     jobs=[], scene={'drones':[self.drone]}, planner=VisibilityPlanner([]))

    def trip(self, **changes):
        args = dict(run=self.model, drone=self.drone, first=self.a, second=self.b,
                    ready=13.2, battery=80, tail=None)
        return pair_route(**{**args, **changes})

    def same_stop(self):
        self.rules['B']['station'] = 'A'
        self.b['dropoff_local'] = self.a['dropoff_local']

    def check_path(self, job):
        path = job['timeline']
        self.assertEqual([p['time'] for p in path],sorted(set(p['time'] for p in path)))
        self.assertEqual(path[0]['time'],job['start'])
        self.assertEqual(path[-1]['time'],job['return_at'])
        self.assertEqual(path[-1]['battery'],job['battery_after'])
        self.assertAlmostEqual(path[0]['battery'],job['battery_before'])
        self.assertTrue(all(p['battery'] >= q['battery'] - 1e-9 for p,q in zip(path,path[1:])))
        points = {p['time']:p for p in path}
        for parcel in job['manifest']:
            for key in ('handoff_at','delivered_at'):
                waypoint = points[parcel[key]]
                self.assertEqual({k:waypoint[k] for k in ('lon','lat','alt')},parcel['dropoff'])
            self.assertAlmostEqual(points[parcel['delivered_at']]['battery'],parcel['battery_at_delivery'])
        self.assertEqual(job['dropoff'],job['manifest'][-1]['dropoff'])
        self.assertEqual(job['delivered_at'],job['manifest'][-1]['delivered_at'])
        self.assertEqual(job['battery_at_delivery'],job['manifest'][-1]['battery_at_delivery'])

    def test_combined_weight_then_second_parcel_and_one_empty_return(self):
        self.rules['B']['closed'] = 'express'
        before = deepcopy((self.fleet, self.drone, self.a, self.b))
        job = self.trip()
        self.check_path(job)
        self.assertEqual((self.fleet, self.drone, self.a, self.b),before)
        self.assertEqual(job['payload_kg'],1.2)
        self.assertEqual(job['lane'],'direct')
        p,q = job['manifest']
        self.assertEqual([p['id'],q['id']],['A','B'])
        first = business_leg(self.model,dict(self.drone,home=self.a['dropoff_local']),
                             dict(self.a,payload_kg=1.2),13.2,80,(0,0),False,'time','express',1,[])
        self.assertAlmostEqual(p['delivered_at'], first['delivered_at'] + PAIR_LOADING_SECONDS)
        self.assertEqual(p['battery_at_delivery'],first['battery_after'])
        last = business_leg(self.model,self.drone,self.b,p['delivered_at'],p['battery_at_delivery'],
                            self.a['dropoff_local'],True,'time','express',1,[])
        self.assertEqual(job['distance_m'],first['distance_m']+last['distance_m'])
        self.assertAlmostEqual(job['return_at'],last['return_at'])
        self.assertEqual(job['battery_after'],last['battery_after'])

    def test_same_site_one_handoff_but_two_pickup_slots(self):
        self.same_stop()
        job = self.trip()
        self.check_path(job)
        self.assertEqual(job['manifest'][0]['delivered_at'],job['manifest'][1]['delivered_at'])
        self.fleet['free']['A'] = 1
        with self.assertRaisesRegex(ValueError,'取餐位'):
            self.trip()

    def test_fractional_charge_and_business_return_reserve(self):
        job = self.trip(battery=79.876)
        self.check_path(job)
        self.assertEqual(job['timeline'][0]['battery'],79.876)
        full = self.trip(battery=100)
        minimum = round(100 - full['battery_after'] + 10,1)
        exact = self.trip(battery=minimum)
        self.assertEqual(exact['charge_seconds'],0)
        self.assertEqual(exact['battery_after'],10)
        below = self.trip(battery=minimum-.1)
        self.assertGreater(below['charge_seconds'],0)
        self.assertEqual(below['battery_after'],full['battery_after'])

    def test_prior_pair_and_interrupted_custody_deduct_slot_by_parcel(self):
        self.same_stop()
        self.rules.update(C=dict(self.rules['A']),D=dict(self.rules['A']))
        self.model.jobs.append(dict(id='C',manifest=[dict(id='C'),dict(id='D')]))
        self.fleet['free']['A'] = 3
        with self.assertRaisesRegex(ValueError,'取餐位'):
            self.trip()
        self.model.jobs[0].update(cancelled_at=5,held=['D'])
        self.trip()
        self.fleet['free']['A'] = 2
        with self.assertRaisesRegex(ValueError,'取餐位'):
            self.trip()
        self.model.jobs[0]['held'] = []
        self.trip()

    def test_deadlines_are_checked_independently_for_each_order(self):
        for source in ('sample','orders'):
            self.fleet['source'] = source
            job = self.trip()
            due = job['manifest'][0]['delivered_at']
            self.trip(first=dict(self.a,deadline_at=due))
            with self.assertRaisesRegex(ValueError,'时限'):
                self.trip(first=dict(self.a,deadline_at=due-.01))
            with self.assertRaisesRegex(ValueError,'时限'):
                self.trip(second=dict(self.b,deadline_at=job['delivered_at']-.01))
            reverse = self.trip(first=self.b,second=self.a)
            self.assertEqual([p['id'] for p in reverse['manifest']],['B','A'])

    def test_shared_charging_expiry_and_next_round_preserve_position(self):
        self.rules['C'] = dict(self.rules['A'],bound='E')
        self.model.scene['drones'].append(dict(self.drone,id='E'))
        self.model.jobs.append(dict(id='C',drone_id='E',charge_start=0,charge_seconds=170))
        for source in ('orders','sample'):
            self.fleet['source'] = source
            job = self.trip(battery=8)
            self.check_path(job)
            self.assertEqual(job['charge_start'],170)
            self.assertEqual(job['charge_seconds'],92/CHARGE_PER_SECOND)
            self.assertEqual(job['battery_before'],100)
            self.fleet['origins']['D'] = [8,0]
            with self.assertRaisesRegex(ValueError,'基地'):
                self.trip(battery=8)
            again = self.trip(ready=job['return_at'],battery=job['battery_after'],tail=job)
            self.assertEqual(again['timeline'][0],job['timeline'][-1])
            self.fleet['origins']['D'] = [0,0]
            self.fleet['slots']['H'] = 0
            with self.assertRaisesRegex(ValueError,'充电位'):
                self.trip(battery=8)
            self.fleet['slots']['H'] = 1

    def test_sample_timing_and_energy_use_standard_visibility_planner(self):
        self.fleet['source'] = 'sample'
        job = self.trip()
        self.check_path(job)
        points = [(0,0),self.a['pickup_local'],self.a['dropoff_local'],self.b['dropoff_local'],(0,0)]
        self.assertAlmostEqual(job['distance_m'],sum(dist(p,q) for p,q in zip(points,points[1:])))
        self.assertAlmostEqual(job['battery_after'],80-job['distance_m']/1000*DRAIN_PER_KM)
        self.same_stop()
        pair = self.trip()
        self.check_path(pair)
        single = DeliveryRun._route(self.model,self.drone,self.a['pickup_local'],self.a['dropoff_local'],13.2,80)
        self.assertAlmostEqual(pair['return_at'],single['return_at']+PAIR_LOADING_SECONDS)
        self.assertAlmostEqual(pair['battery_after'],single['battery_after'])

    def test_reject_out_of_scope_and_occupied_candidates(self):
        for replacement in [dict(id='A'),dict(dropoff_local=(5100,800)),dict(pickup_local=(50,10)),
                            dict(payload_kg=1.3),dict(dispatch_status='ASSIGNED'),dict(created_at=99)]:
            with self.subTest(replacement=replacement),self.assertRaises(ValueError):
                self.trip(second=dict(self.b,**replacement))
        for attr in [dict(loaded=True),dict(bound='E'),dict(block='人工复核')]:
            self.rules['B'] = dict(self.rules['A'],station='B',**attr)
            with self.assertRaisesRegex(ValueError,'不能合送'):
                self.trip()
        self.rules['A']['closed'] = 'direct'
        self.rules['B'] = dict(self.rules['A'],station='B',closed='express')
        with self.assertRaisesRegex(ValueError,'关闭'):
            self.trip()

    def test_zero_distance_handoffs_and_exact_load_limit(self):
        self.drone['capacity'] = .3
        self.a.update(pickup_local=(0,0),dropoff_local=(0,0),payload_kg=.1)
        self.b.update(pickup_local=(0,0),dropoff_local=(0,0),payload_kg=.2)
        self.same_stop()
        for source in ('orders','sample'):
            self.fleet['source'] = source
            job = self.trip()
            self.check_path(job)
            self.assertEqual(job['return_at'],job['delivered_at'])
            self.assertEqual(job['payload_kg'],.3)
            self.assertEqual(job['distance_m'],0)
