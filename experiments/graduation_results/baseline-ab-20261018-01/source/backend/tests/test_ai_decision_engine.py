import math
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.ai_decision_engine import AIDecisionEngine, WindHazardZone
from backend.simulator import GuidedDroneSim, Waypoint


def candidate(
    drone_id: str,
    category: str,
    lon: float = 114.05,
    battery: float = 90.0,
) -> dict[str, object]:
    return {
        "id": drone_id,
        "category": category,
        "lon": lon,
        "lat": 22.548,
        "speed": 20.0,
        "battery": battery,
        "flight_mode": "EN_ROUTE",
        "leader_id": None,
        "remaining_route_distance_m": 1000.0,
        "airworthiness_cert_valid": True,
        "uom_registration_id": f"UOM-{drone_id}",
    }


class AIDecisionEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = AIDecisionEngine()
        self.severe_wind = WindHazardZone(
            id="wind-test",
            lon=114.05,
            lat=22.548,
            radius_m=500.0,
            wind_speed_mps=16.5,
            direction_deg=0.0,
            name="测试强风区",
        )

    def test_intent_parser_honors_long_range_profile_and_explains_selection(self) -> None:
        plan = self.engine.parse_natural_language_intent(
            "南山急送除颤仪，请派复合翼长续航机型",
            [
                candidate("UAV-001", "多旋翼 / 轻型", lon=113.935),
                candidate("UAV-002", "复合翼 / 中型", lon=114.05),
            ],
        )

        self.assertEqual(plan["target_sector"], "SECTOR-WEST")
        self.assertEqual(plan["assigned_uav"], "UAV-002")
        self.assertIn("long_range", plan["reasoning"])
        self.assertEqual(plan["mission_name"], "南山除颤仪应急配送")

    def test_intent_parser_rejects_empty_safe_candidate_set(self) -> None:
        with self.assertRaisesRegex(ValueError, "没有满足适航"):
            self.engine.parse_natural_language_intent(
                "派复合翼长续航机型",
                [candidate("UAV-001", "多旋翼 / 轻型")],
            )

    def test_intent_parser_rejects_unrecognized_command_intent(self) -> None:
        with self.assertRaisesRegex(ValueError, "未识别到"):
            self.engine.parse_natural_language_intent(
                "请介绍一下福田的天气",
                [candidate("UAV-001", "多旋翼 / 轻型")],
            )

    def test_severe_wind_forces_rth_and_logs_once_per_aircraft(self) -> None:
        drone = candidate("UAV-001", "多旋翼 / 轻型")
        drone.update(
            {
                "heading": 0.0,
                "remaining_route_distance_m": 1000.0,
            }
        )
        first = self.engine.evaluate_wind_impact(drone, [self.severe_wind])
        second = self.engine.evaluate_wind_impact(drone, [self.severe_wind])

        self.assertEqual(first["decision"], "FORCE_RTH")
        self.assertEqual(first["drain_multiplier"], 3.5)
        self.assertEqual(first["headwind"], 16.5)
        self.assertEqual(second["decision"], "FORCE_RTH")

    def test_battery_projection_forces_rth_even_outside_wind_zone(self) -> None:
        drone = candidate("UAV-001", "多旋翼 / 轻型", lon=113.9, battery=30.0)
        drone["remaining_route_distance_m"] = 10000.0

        impact = self.engine.evaluate_wind_impact(drone, [self.severe_wind])

        self.assertFalse(impact["in_hazard"])
        self.assertEqual(impact["decision"], "FORCE_RTH")
        self.assertEqual(impact["required_battery"], 31.0)

    def test_rth_route_is_idempotent_and_wind_dynamics_affect_speed_and_battery(self) -> None:
        home = Waypoint(114.0, 22.5, 120.0)
        current = Waypoint(114.001, 22.5, 120.0)
        drone = GuidedDroneSim(
            "UAV-001",
            "TASK-1",
            "SECTOR-WEST",
            20.0,
            [home, current],
        )
        drone.lon = current.lon
        drone.lat = current.lat
        drone.alt = current.alt

        self.assertTrue(drone.trigger_rth([current, home]))
        self.assertFalse(drone.trigger_rth([current, home]))
        self.assertEqual(drone.flight_mode, "RTH_EMERGENCY")
        battery_before = drone.battery
        effective_speed = drone.apply_wind_dynamics(2.0, 10.0, 0.2)
        self.assertLess(effective_speed, 12.0)
        self.assertTrue(math.isclose(battery_before - drone.battery, 0.0048))

        for _ in range(20):
            drone.step(dt=1.0)
        self.assertEqual(drone.flight_mode, "RTH_LANDED")
        self.assertEqual(drone.ground_speed, 0.0)


if __name__ == "__main__":
    unittest.main()
