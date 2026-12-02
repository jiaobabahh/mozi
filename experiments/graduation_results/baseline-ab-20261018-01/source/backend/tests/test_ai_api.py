import asyncio
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import WebSocketDisconnect

from backend import main
from backend.ai_decision_engine import AIDecisionEngine, WindHazardZone
from backend.simulator import FleetManager
from backend.ugv_simulator import AirGroundCoordinator


class AIAPIStubWebSocket:
    def __init__(self) -> None:
        self.payload: dict[str, object] | None = None

    async def accept(self) -> None:
        return None

    async def send_json(self, payload: dict[str, object]) -> None:
        self.payload = payload
        raise WebSocketDisconnect(code=1000)


class AIApiTests(unittest.TestCase):
    def setUp(self) -> None:
        main.fleet = FleetManager()
        main.air_ground_coord = AirGroundCoordinator()
        main.ai_engine = AIDecisionEngine()
        main.wind_hazards = [
            WindHazardZone(
                id="WIND-TEST",
                lon=114.0620,
                lat=22.5450,
                radius_m=1200.0,
                wind_speed_mps=16.5,
                direction_deg=45.0,
                name="测试风场",
            )
        ]

    def test_natural_dispatch_creates_mission_and_audited_route(self) -> None:
        result = asyncio.run(
            main.dispatch_natural_language_command(
                main.AICommandRequest(
                    command="南山高新园区急需除颤仪，调派复合翼长续航机型前往"
                )
            )
        )

        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(result["assigned_uav"], "UAV-001")
        self.assertTrue(result["clearance_token"])
        self.assertGreaterEqual(len(result["planned_waypoints"]), 2)
        mission = main.fleet.missions[result["task_id"]]
        self.assertEqual(mission["assigned_uav"], result["assigned_uav"])
        self.assertEqual(mission["state"], "RUNNING")

    def test_natural_dispatch_returns_explicit_error_without_eligible_uavs(self) -> None:
        main.fleet.drones = []

        with self.assertRaises(main.HTTPException) as raised:
            asyncio.run(
                main.dispatch_natural_language_command(
                    main.AICommandRequest(command="派送一件应急物资")
                )
            )
        self.assertIn("没有可用于意图调度", raised.exception.detail)

    def test_demo_wind_toggle_and_ai_log_api(self) -> None:
        first = asyncio.run(main.toggle_demo_wind_hazard())
        second = asyncio.run(main.toggle_demo_wind_hazard())
        logs = asyncio.run(main.get_ai_logs())

        self.assertEqual(first["wind_hazards"][0]["wind_speed_mps"], 8.0)
        self.assertEqual(second["wind_hazards"][0]["wind_speed_mps"], 16.5)
        self.assertEqual(logs["logs"][0]["title"], "微气象演示风场已切换")

    def test_emergency_rth_aborts_active_air_ground_handoff(self) -> None:
        drones = {drone.id: drone for drone in main.fleet.drones}
        main.air_ground_coord.trigger_joint_delivery(drones)
        uav = drones["UAV-002"]
        uav.flight_mode = "RTH_PLANNING"

        aborted = main.air_ground_coord.abort_for_emergency(drones, uav.id)
        main.air_ground_coord.update_handshake(drones)

        self.assertTrue(aborted)
        self.assertEqual(main.air_ground_coord.mission_state, "FINISHED")
        self.assertEqual(uav.flight_mode, "RTH_PLANNING")
        self.assertEqual(main.air_ground_coord.ugvs[0].status, "STANDBY")

    def test_forced_rth_uses_audited_safe_route_and_emits_one_emergency_log(self) -> None:
        drone = main.fleet.get_drone("UAV-001")
        assert drone is not None
        drone.lon = 114.0620
        drone.lat = 22.5450
        drone.alt = 160.0
        impact = main.ai_engine.evaluate_wind_impact(
            {
                "id": drone.id,
                "lon": drone.lon,
                "lat": drone.lat,
                "heading": drone.heading,
                "battery": drone.battery,
                "remaining_route_distance_m": 1000.0,
            },
            main.wind_hazards,
        )

        asyncio.run(main._trigger_emergency_rth(drone, impact))
        asyncio.run(main._trigger_emergency_rth(drone, impact))
        route = [
            {"lon": waypoint.lon, "lat": waypoint.lat, "alt": waypoint.alt}
            for waypoint in drone.route
        ]
        compliant, _, _ = main.compliance_engine.audit_flight_plan(
            route,
            main.NFZ_DATABASE,
        )

        self.assertEqual(drone.flight_mode, "RTH_EMERGENCY")
        self.assertTrue(compliant)
        self.assertEqual(
            sum(log["level"] == "EMERGENCY" for log in main.ai_engine.logs),
            1,
        )

    def test_websocket_broadcasts_wind_and_ai_log_fields(self) -> None:
        websocket = AIAPIStubWebSocket()
        asyncio.run(main.websocket_telemetry(websocket))

        assert websocket.payload is not None
        self.assertIn("wind_hazards", websocket.payload)
        self.assertIn("ai_latest_log", websocket.payload)
        self.assertEqual(websocket.payload["wind_hazards"][0]["id"], "WIND-TEST")
        self.assertIsNotNone(websocket.payload["ai_latest_log"])

    def test_websocket_triggers_rth_when_aircraft_enters_over_limit_wind(self) -> None:
        drone = main.fleet.get_drone("UAV-001")
        assert drone is not None
        drone.lon = main.wind_hazards[0].lon
        drone.lat = main.wind_hazards[0].lat
        drone.alt = 160.0
        websocket = AIAPIStubWebSocket()

        asyncio.run(main.websocket_telemetry(websocket))

        assert websocket.payload is not None
        drone_frame = next(
            frame
            for frame in websocket.payload["fleet"]
            if frame["id"] == drone.id
        )
        self.assertEqual(drone_frame["flight_mode"], "RTH_EMERGENCY")
        self.assertEqual(websocket.payload["ai_latest_log"]["level"], "EMERGENCY")

    def test_websocket_keeps_broadcasting_when_aircraft_is_in_terminal_rth_state(self) -> None:
        for drone in main.fleet.drones:
            drone.flight_mode = "RTH_LANDED"
            drone.speed = 0.0
            drone.ground_speed = 0.0
        websocket = AIAPIStubWebSocket()

        asyncio.run(main.websocket_telemetry(websocket))

        assert websocket.payload is not None
        self.assertEqual(len(websocket.payload["fleet"]), 4)
        self.assertTrue(
            all(item["flight_mode"] == "RTH_LANDED" for item in websocket.payload["fleet"])
        )

    def test_websocket_keeps_broadcasting_when_aircraft_has_zero_speed(self) -> None:
        drone = main.fleet.get_drone("UAV-001")
        assert drone is not None
        drone.speed = 0.0
        drone.ground_speed = 0.0
        websocket = AIAPIStubWebSocket()

        asyncio.run(main.websocket_telemetry(websocket))

        assert websocket.payload is not None
        frame = next(
            item for item in websocket.payload["fleet"] if item["id"] == drone.id
        )
        self.assertEqual(frame["speed"], 0.0)
        self.assertEqual(frame["flight_mode"], "EN_ROUTE")
        self.assertEqual(main.ai_engine.logs[0]["level"], "WARNING")


if __name__ == "__main__":
    unittest.main()
