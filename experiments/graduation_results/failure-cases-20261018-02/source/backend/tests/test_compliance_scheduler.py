import asyncio
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from algorithms.a_star_3d import ObstacleCylinder
from algorithms.task_scheduler import ContractNetScheduler
from backend import main
from backend.compliance import FlightComplianceEngine
from backend.simulator import FleetManager


class FlightComplianceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = {
            "uom_registration_id": "UOM-TEST-001",
            "airworthiness_cert_valid": True,
            "battery": 25.0,
            "speed": 40.0,
        }

    def test_minimum_battery_and_maximum_speed_are_accepted(self) -> None:
        self.assertTrue(FlightComplianceEngine.audit_uav_qualification(self.profile)[0])

    def test_battery_outside_valid_range_and_speed_limit_are_rejected(self) -> None:
        for battery in (24.99, 100.01, -1.0):
            with self.subTest(battery=battery):
                profile = {**self.profile, "battery": battery}
                self.assertFalse(
                    FlightComplianceEngine.audit_uav_qualification(profile)[0]
                )

        profile = {**self.profile, "speed": 40.01}
        self.assertIn(
            "空速超过",
            FlightComplianceEngine.audit_uav_qualification(profile)[1],
        )

    def test_route_segment_crossing_no_fly_zone_is_rejected(self) -> None:
        obstacle = ObstacleCylinder(
            lon=114.0,
            lat=22.5,
            radius_m=100.0,
            min_alt=0.0,
            max_alt=200.0,
            name="test-zone",
        )
        route = [
            {"lon": 113.99, "lat": 22.5, "alt": 100.0},
            {"lon": 114.01, "lat": 22.5, "alt": 100.0},
        ]

        approved, reason, token = FlightComplianceEngine.audit_flight_plan(
            route, [obstacle]
        )

        self.assertFalse(approved)
        self.assertIn("test-zone", reason)
        self.assertIsNone(token)


class ContractNetSchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = FlightComplianceEngine()
        self.scheduler = ContractNetScheduler(self.engine)
        self.task = {
            "id": "#EMG-TEST",
            "payload_kg": 2.0,
            "waypoints": [
                {"lon": 114.0, "lat": 22.5, "alt": 100.0},
                {"lon": 114.01, "lat": 22.5, "alt": 100.0},
            ],
        }

    @staticmethod
    def candidate(uav_id: str, lon: float, battery: float = 90.0) -> dict[str, object]:
        return {
            "id": uav_id,
            "lon": lon,
            "lat": 22.5,
            "alt": 100.0,
            "speed": 20.0,
            "battery": battery,
            "uom_registration_id": f"UOM-{uav_id}",
            "airworthiness_cert_valid": True,
            "payload_capacity_kg": 5.0,
        }

    def test_lowest_cost_eligible_uav_wins_and_ineligible_bids_are_reported(self) -> None:
        candidates = [
            self.candidate("UAV-NEAR", 114.0),
            self.candidate("UAV-FAR", 114.03),
            {
                **self.candidate("UAV-LOW-BATTERY", 114.0, battery=20.0),
            },
            {
                **self.candidate("UAV-OVERLOAD", 114.0),
                "payload_capacity_kg": 1.0,
            },
        ]

        result = self.scheduler.dispatch_tender(self.task, candidates, [])

        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(result["winner_id"], "UAV-NEAR")
        self.assertTrue(result["clearance_token"].startswith("CAAC-UTM-"))
        bid_by_id = {bid["uav_id"]: bid for bid in result["all_bids"]}
        self.assertFalse(bid_by_id["UAV-LOW-BATTERY"]["qualified"])
        self.assertFalse(bid_by_id["UAV-OVERLOAD"]["qualified"])
        self.assertGreater(
            bid_by_id["UAV-FAR"]["bid_cost"], bid_by_id["UAV-NEAR"]["bid_cost"]
        )

    def test_candidate_beyond_bid_radius_is_eliminated(self) -> None:
        result = self.scheduler.dispatch_tender(
            self.task,
            [self.candidate("UAV-TOO-FAR", 114.3)],
            [],
        )

        self.assertEqual(result["status"], "DISPATCH_FAILED")
        self.assertIn("超出竞标范围", result["all_bids"][0]["disqualify_reason"])

    def test_unavailable_candidate_is_rejected_before_contract_audit(self) -> None:
        candidate = {
            **self.candidate("UAV-RTH", 114.0),
            "is_available": False,
            "availability_reason": "REJECTED: 飞行器正执行紧急返航",
        }

        result = self.scheduler.dispatch_tender(self.task, [candidate], [])

        self.assertEqual(result["status"], "DISPATCH_FAILED")
        self.assertEqual(
            result["all_bids"][0]["disqualify_reason"],
            "REJECTED: 飞行器正执行紧急返航",
        )

    def test_existing_route_workload_increases_the_bid(self) -> None:
        task_origin = self.task["waypoints"][0]
        unloaded = self.candidate("UAV-AVAILABLE", 114.0)
        loaded = {**unloaded, "task_load_penalty": 24.0}

        available_cost = self.scheduler._calculate_bid_cost(unloaded, task_origin)
        loaded_cost = self.scheduler._calculate_bid_cost(loaded, task_origin)

        self.assertEqual(loaded_cost - available_cost, 24.0)


class TenderApiTests(unittest.TestCase):
    def setUp(self) -> None:
        main.fleet = FleetManager()

    def test_successful_tender_updates_mission_route_and_flight_mode(self) -> None:
        original_task_by_uav = {
            drone.id: drone.task_id for drone in main.fleet.drones
        }
        request = main.TenderRequest(
            task_id="#EMG-API-TEST",
            task_name="API 派单集成测试",
            target_lon=113.95,
            target_lat=22.55,
            target_alt=200.0,
            payload_kg=2.0,
        )

        result = asyncio.run(main.tender_and_dispatch(request))

        self.assertEqual(result["status"], "SUCCESS")
        winner_id = result["winner_id"]
        winner = main.fleet.get_drone(winner_id)
        self.assertIsNotNone(winner)
        self.assertEqual(winner.task_id, request.task_id)
        self.assertEqual(winner.flight_mode, "DISPATCHED_CONTRACT")
        self.assertEqual(
            main.fleet.missions[original_task_by_uav[winner_id]]["state"],
            "QUEUEING",
        )
        mission = main.fleet.missions[request.task_id]
        self.assertEqual(mission["assigned_uav"], winner_id)
        self.assertGreaterEqual(len(mission["waypoints"]), 3)
        self.assertTrue(result["clearance_token"].startswith("CAAC-UTM-"))

    def test_existing_task_id_cannot_be_replaced(self) -> None:
        request = main.TenderRequest(
            task_id="#TK-101",
            task_name="重复任务编号",
            target_lon=113.95,
            target_lat=22.55,
            target_alt=200.0,
        )

        with self.assertRaises(main.HTTPException) as context:
            asyncio.run(main.tender_and_dispatch(request))

        self.assertEqual(context.exception.status_code, 409)

    def test_tender_cannot_replace_an_emergency_rth_route(self) -> None:
        drone = main.fleet.get_drone("UAV-001")
        assert drone is not None
        drone.flight_mode = "RTH_EMERGENCY"
        original_route = list(drone.route)
        request = main.TenderRequest(
            task_id="#EMG-RTH-TEST",
            task_name="返航期间派单保护",
            target_lon=113.95,
            target_lat=22.55,
            target_alt=200.0,
        )

        asyncio.run(main.tender_and_dispatch(request))

        self.assertEqual(drone.flight_mode, "RTH_EMERGENCY")
        self.assertEqual(drone.route, original_route)

    def test_websocket_frames_include_registered_uom_ids(self) -> None:
        class DisconnectAfterFrame:
            frame: dict[str, object] | None = None

            async def accept(self) -> None:
                return None

            async def send_json(self, frame: dict[str, object]) -> None:
                self.frame = frame
                raise main.WebSocketDisconnect()

        websocket = DisconnectAfterFrame()
        asyncio.run(main.websocket_telemetry(websocket))

        self.assertIsNotNone(websocket.frame)
        fleet_frame = websocket.frame["fleet"]
        self.assertEqual(len(fleet_frame), 4)
        self.assertTrue(all(item["uom_id"].startswith("UOM-") for item in fleet_frame))


if __name__ == "__main__":
    unittest.main()
