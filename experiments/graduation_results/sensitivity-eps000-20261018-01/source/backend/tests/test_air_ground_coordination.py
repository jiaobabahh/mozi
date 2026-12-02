import asyncio
import sys
from pathlib import Path
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import main
from backend.simulator import FleetManager
from backend.ugv_simulator import AirGroundCoordinator, GroundWaypoint, UGVSim


class UGVSimulatorTests(unittest.TestCase):
    def test_ground_robot_follows_route_and_enters_dock_ready_state(self) -> None:
        ugv = UGVSim("UGV-TEST", 114.0, 22.5, speed_mps=5.0)
        ugv.assign_route([GroundWaypoint(114.0001, 22.5001)], "MOVING_TO_DOCK")

        for _ in range(200):
            telemetry = ugv.step(0.2)
            if telemetry["status"] == "DOCK_READY":
                break

        self.assertEqual(telemetry["status"], "DOCK_READY")
        self.assertEqual(telemetry["alt"], 0.0)
        self.assertEqual(telemetry["speed"], 0.0)
        self.assertGreater(telemetry["battery"], 10.0)

    def test_invalid_motion_parameters_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            UGVSim("UGV-TEST", 114.0, 22.5, speed_mps=0.0)
        ugv = UGVSim("UGV-TEST", 114.0, 22.5)
        with self.assertRaises(ValueError):
            ugv.step(0.0)
        with self.assertRaises(ValueError):
            ugv.assign_route([], "MOVING_TO_DOCK")


class AirGroundCoordinatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fleet = FleetManager()
        self.drones = {drone.id: drone for drone in self.fleet.drones}
        self.coordinator = AirGroundCoordinator()

    def test_joint_delivery_completes_all_handshake_phases_and_restores_uav(self) -> None:
        uav = self.drones["UAV-002"]
        home = uav.route[0]
        original_route = list(uav.route)
        self.coordinator.trigger_joint_delivery(self.drones)
        observed_states: list[str] = []

        for _ in range(1500):
            self.fleet.get_telemetry_frame(0.2)
            self.coordinator.update_handshake(self.drones, 0.2)
            state = self.coordinator.get_state()
            mission_state = state["mission_state"]
            if not observed_states or observed_states[-1] != mission_state:
                observed_states.append(mission_state)
            if mission_state == "FINISHED":
                break

        self.assertEqual(
            observed_states,
            ["APPROACHING", "TRANSFERRING", "DELIVERING", "FINISHED"],
        )
        self.assertEqual(state["transfer_progress"], 100.0)
        ugv = next(item for item in state["ugvs"] if item["id"] == "UGV-01")
        self.assertEqual(ugv["status"], "DELIVERY_COMPLETED")
        self.assertTrue(ugv["has_cargo"])
        self.assertLessEqual(
            self.coordinator._horizontal_distance_m(
                uav.lon,
                uav.lat,
                home.lon,
                home.lat,
            ),
            1.0,
        )
        self.assertEqual(uav.route, original_route)
        self.assertEqual(uav.flight_mode, "EN_ROUTE")
        self.assertEqual(uav.speed, 18.0)

    def test_active_mission_cannot_be_started_twice(self) -> None:
        self.coordinator.trigger_joint_delivery(self.drones)

        with self.assertRaises(ValueError):
            self.coordinator.trigger_joint_delivery(self.drones)

    def test_formation_follower_is_not_taken_from_its_leader(self) -> None:
        follower = self.drones["UAV-002"]
        follower.set_formation("UAV-001", 30.0, 20.0)

        with self.assertRaises(ValueError):
            self.coordinator.trigger_joint_delivery(self.drones)


class AirGroundApiTests(unittest.TestCase):
    def setUp(self) -> None:
        main.fleet = FleetManager()
        main.air_ground_coord = AirGroundCoordinator()

    def test_trigger_and_status_endpoints_expose_the_active_pipeline(self) -> None:
        triggered = asyncio.run(main.trigger_air_ground_mission())
        status = asyncio.run(main.get_air_ground_status())

        self.assertEqual(triggered["mission_state"], "APPROACHING")
        self.assertEqual(status["mission_state"], "APPROACHING")
        self.assertEqual(status["active_uav"], "UAV-002")
        self.assertEqual(status["active_ugv"], "UGV-01")
        self.assertEqual(len(status["ugvs"]), 2)

        with self.assertRaises(main.HTTPException) as context:
            asyncio.run(main.trigger_air_ground_mission())
        self.assertEqual(context.exception.status_code, 409)

    def test_websocket_includes_ugvs_and_handshake(self) -> None:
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
        self.assertEqual(len(websocket.frame["ugvs"]), 2)
        self.assertEqual(
            websocket.frame["air_ground_handshake"]["mission_state"],
            "IDLE",
        )


if __name__ == "__main__":
    unittest.main()
