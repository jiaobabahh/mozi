import asyncio
import sys
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import HTTPException, WebSocketDisconnect

from backend import main
from backend.mavlink_bridge import Px4MavlinkBridge
from backend.simulator import FleetManager
from backend.ugv_simulator import AirGroundCoordinator


class Px4ApiStubWebSocket:
    def __init__(self) -> None:
        self.payload: dict[str, object] | None = None

    async def accept(self) -> None:
        return None

    async def send_json(self, payload: dict[str, object]) -> None:
        self.payload = payload
        raise WebSocketDisconnect(code=1000)


class Px4ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        main.fleet = FleetManager()
        main.air_ground_coord = AirGroundCoordinator()
        main.wind_hazards = []
        main.px4_bridge = Px4MavlinkBridge(enabled=True)
        main.px4_bridge.telemetry.position_valid = True
        main.px4_bridge.telemetry.latitude = 22.529
        main.px4_bridge.telemetry.longitude = 113.929
        main.px4_bridge.telemetry.relative_altitude_m = 165.0
        main.px4_bridge.telemetry.ground_speed_mps = 7.5
        main.px4_bridge.telemetry.heading_deg = 91.0
        main.px4_bridge.telemetry.roll_deg = 3.0
        main.px4_bridge.telemetry.pitch_deg = -2.0
        main.px4_bridge.telemetry.yaw_deg = 91.0
        main.px4_bridge.telemetry.battery_percent = 68.0
        main.px4_bridge.telemetry.satellites = 14
        main.px4_bridge.telemetry.armed = True
        main.px4_bridge.telemetry.flight_mode = "POSCTL"
        main.px4_bridge._last_heartbeat_monotonic = time.monotonic()
        main.px4_bridge._last_position_monotonic = time.monotonic()

    def test_websocket_mirrors_px4_and_freezes_uav001_kinematics(self) -> None:
        drone = main.fleet.get_drone("UAV-001")
        assert drone is not None
        original_battery = drone.battery
        original_route_index = drone.current_wp_idx
        websocket = Px4ApiStubWebSocket()

        asyncio.run(main.websocket_telemetry(websocket))

        assert websocket.payload is not None
        frame = next(
            item for item in websocket.payload["fleet"] if item["id"] == "UAV-001"
        )
        self.assertEqual(frame["telemetry_source"], "PX4_SITL")
        self.assertAlmostEqual(frame["lon"], 113.929)
        self.assertAlmostEqual(frame["lat"], 22.529)
        self.assertAlmostEqual(frame["alt"], 165.0)
        self.assertAlmostEqual(frame["speed"], 7.5)
        self.assertEqual(frame["attitude"], {"roll": 3.0, "pitch": -2.0, "yaw": 91.0})
        self.assertEqual(frame["px4_satellites"], 14)
        self.assertEqual(frame["battery"], 68.0)
        self.assertEqual(websocket.payload["px4_status"]["connection_state"], "ONLINE")
        self.assertTrue(drone.external_control)
        self.assertEqual(drone.current_wp_idx, original_route_index)
        self.assertEqual(drone.battery, 68.0)
        self.assertGreaterEqual(original_battery, drone.battery)

    def test_stale_px4_heartbeat_releases_kinematic_handover(self) -> None:
        main._sync_px4_to_fleet()
        drone = main.fleet.get_drone("UAV-001")
        assert drone is not None
        self.assertTrue(drone.external_control)

        main.px4_bridge._last_heartbeat_monotonic = time.monotonic() - 4.0
        self.assertEqual(main._sync_px4_to_fleet(), set())

        self.assertFalse(drone.external_control)
        self.assertEqual(drone.telemetry_source, "KINEMATICS")
        self.assertEqual(drone.flight_mode, "EN_ROUTE")
        self.assertIsNone(drone.attitude)

    def test_px4_takeover_rejects_simulation_route_and_scenario_controls(self) -> None:
        drone = main.fleet.get_drone("UAV-001")
        assert drone is not None
        drone.external_control = True

        self.assertIsNotNone(main._dispatch_unavailable_reason(drone))
        with self.assertRaises(ValueError):
            drone.set_new_route(drone.route)
        with self.assertRaises(HTTPException) as avoidance:
            asyncio.run(main.trigger_avoidance("UAV-001"))
        self.assertEqual(avoidance.exception.status_code, 409)
        with self.assertRaises(HTTPException) as headon:
            asyncio.run(main.simulate_headon())
        self.assertEqual(headon.exception.status_code, 409)

    def test_px4_status_endpoint_exposes_listener_and_position_state(self) -> None:
        status = asyncio.run(main.get_px4_status())

        self.assertEqual(status["connection_state"], "ONLINE")
        self.assertTrue(status["position_valid"])
        self.assertEqual(status["telemetry"]["flight_mode"], "POSCTL")


if __name__ == "__main__":
    unittest.main()
