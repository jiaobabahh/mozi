import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from algorithms.city_delivery import Block, LocalFrame, VisibilityPlanner, length, make_scenario, plan_scenario, simulate
from backend.delivery_api import DeliveryRequest, plan
from fastapi import HTTPException
from pydantic import ValidationError


class CityDeliveryTests(unittest.TestCase):
    def test_shortest_detour_matches_rectangle_geometry(self):
        planner = VisibilityPlanner([Block(0, 0, 100)])
        route = planner.path((-1000, 0), (1000, 0))
        self.assertAlmostEqual(length(route), 260 + 2 * math.hypot(870, 130), places=6)
        for a, b in zip(route, route[1:]):
            for i in range(101):
                x = a[0] + (b[0] - a[0]) * i / 100
                y = a[1] + (b[1] - a[1]) * i / 100
                self.assertFalse(abs(x) < 130 - 1e-6 and abs(y) < 130 - 1e-6)

    def test_straight_tangent_and_blocked_endpoints(self):
        planner = VisibilityPlanner([Block(0, 0, 100)])
        self.assertEqual(planner.path((-1000, 130), (1000, 130)), ((-1000, 130), (1000, 130)))
        self.assertAlmostEqual(length(VisibilityPlanner([]).path((0, 0), (300, 400))), 500)
        with self.assertRaises(ValueError):
            planner.path((0, 0), (1000, 0))

    def test_latitude_changes_longitude_scale(self):
        south, north = LocalFrame(114, 22), LocalFrame(116, 40)
        self.assertGreater(north.to_geo((1000, 0))['lon'] - 116, south.to_geo((1000, 0))['lon'] - 114)

    def test_shared_inputs_reproducible_and_distance_improves(self):
        result = simulate(116.4, 39.9, 42, 12)
        self.assertEqual(result, simulate(116.4, 39.9, 42, 12))
        self.assertEqual(result['optimized']['completed_count'], 12)
        self.assertLessEqual(result['optimized']['total_distance_m'], result['baseline']['total_distance_m'])
        self.assertGreater(result['optimized']['detour_m'], 0)
        previous = {}
        for job in result['optimized']['jobs']:
            self.assertGreaterEqual(job['start'], previous.get(job['drone_id'], 0))
            self.assertGreaterEqual(job['battery_after'], 25)
            self.assertLess(job['delivered_at'], job['return_at'])
            self.assertEqual(job['timeline'][0]['time'], job['start'])
            self.assertEqual(job['timeline'][-1]['time'], job['return_at'])
            previous[job['drone_id']] = job['return_at']

    def test_rejects_excess_payload_instead_of_assigning(self):
        scenario = make_scenario(104, 30, 1, 1)
        scenario['orders'][0]['payload'] = 100
        result = plan_scenario(scenario, 'shortest')
        self.assertEqual(len(result['rejected']), 1)
        self.assertEqual(result['completed_count'], 0)
        self.assertIsNone(result['average_delivery_seconds'])

    def test_larger_batch_schedules_charging_and_preserves_reserve(self):
        result = simulate(87.6, 43.8, 42, 30)['optimized']
        self.assertEqual(len(result['jobs']), 30)
        self.assertTrue(any(job['charge_seconds'] > 0 for job in result['jobs']))
        for job in result['jobs']:
            self.assertGreaterEqual(job['battery_after'], 25)
            self.assertLessEqual(job['battery_before'], 100)

    def test_rejects_trip_outside_full_battery_round_trip_budget(self):
        scenario = make_scenario(104, 30, 1, 1)
        scenario['orders'][0]['pickup'] = (60000, 0)
        scenario['orders'][0]['dropoff'] = (61000, 0)
        result = plan_scenario(scenario, 'shortest')
        self.assertEqual(result['jobs'], [])
        self.assertEqual(len(result['rejected']), 1)

    def test_city_and_custom_coordinate_validation(self):
        self.assertEqual(plan(DeliveryRequest(city_id='beijing', order_count=1))['city_name'], '北京')
        self.assertEqual(plan(DeliveryRequest(lon=87.6, lat=43.8, order_count=1))['city_name'], '自定义城市')
        with self.assertRaises(HTTPException):
            plan(DeliveryRequest(lon=87.6))
        with self.assertRaises(HTTPException):
            plan(DeliveryRequest(city_id='missing'))
        with self.assertRaises(ValidationError):
            DeliveryRequest(order_count=100)
        with self.assertRaises(ValidationError):
            DeliveryRequest(lat=float('nan'))


if __name__ == '__main__':
    unittest.main()
