import asyncio
import math
import sys
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.mavlink_bridge import Px4MavlinkBridge
from pymavlink import mavutil


class Message:
    def __init__(
        self,
        message_type: str,
        source_system: int | None = 1,
        **fields: object,
    ) -> None:
        self.message_type = message_type
        self.source_system = source_system
        self.__dict__.update(fields)

    def get_type(self) -> str:
        return self.message_type

    def get_srcSystem(self) -> int | None:
        return self.source_system


class FakeConnection:
    def __init__(self) -> None:
        self.closed = False

    def recv_match(self, blocking: bool = False) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class Px4MavlinkBridgeTests(unittest.TestCase):
    def test_decodes_heartbeat_attitude_position_gps_and_battery(self) -> None:
        bridge = Px4MavlinkBridge(mode_decoder=lambda _: "POSCTL")
        bridge.process_message(
            Message(
                "HEARTBEAT",
                autopilot=mavutil.mavlink.MAV_AUTOPILOT_PX4,
                base_mode=128,
            ),
            received_at=time.monotonic(),
        )
        bridge.process_message(
            Message("ATTITUDE", roll=0.1, pitch=-0.2, yaw=math.pi / 2)
        )
        bridge.process_message(
            Message(
                "GLOBAL_POSITION_INT",
                lat=225280000,
                lon=1139280000,
                relative_alt=160000,
                vx=300,
                vy=400,
                hdg=9000,
            )
        )
        bridge.process_message(Message("GPS_RAW_INT", satellites_visible=12))
        bridge.process_message(Message("SYS_STATUS", battery_remaining=73))

        status = bridge.status()
        telemetry = status["telemetry"]
        self.assertEqual(status["connection_state"], "ONLINE")
        self.assertTrue(status["position_valid"])
        self.assertEqual(telemetry["flight_mode"], "POSCTL")
        self.assertTrue(telemetry["armed"])
        self.assertAlmostEqual(telemetry["latitude"], 22.528)
        self.assertAlmostEqual(telemetry["longitude"], 113.928)
        self.assertAlmostEqual(telemetry["relative_altitude_m"], 160.0)
        self.assertAlmostEqual(telemetry["ground_speed_mps"], 5.0)
        self.assertAlmostEqual(telemetry["heading_deg"], 90.0)
        self.assertAlmostEqual(telemetry["yaw_deg"], 90.0)
        self.assertEqual(telemetry["satellites"], 12)
        self.assertEqual(telemetry["battery_percent"], 73.0)

    def test_rejects_invalid_position_and_ignores_unknown_battery(self) -> None:
        bridge = Px4MavlinkBridge(mode_decoder=lambda _: "POSCTL")
        with self.assertRaisesRegex(ValueError, "invalid position"):
            bridge.process_message(
                Message(
                    "GLOBAL_POSITION_INT",
                    lat=990000000,
                    lon=1139280000,
                    relative_alt=160000,
                    vx=0,
                    vy=0,
                    hdg=65535,
                )
            )

        bridge.process_message(Message("SYS_STATUS", battery_remaining=-1))
        bridge.process_message(Message("UNRECOGNIZED"))
        self.assertFalse(bridge.telemetry.position_valid)
        self.assertIsNone(bridge.telemetry.battery_percent)

    def test_bridge_reports_disabled_and_stale_states(self) -> None:
        disabled = Px4MavlinkBridge(enabled=False)
        self.assertEqual(disabled.status()["connection_state"], "DISABLED")

        bridge = Px4MavlinkBridge(
            heartbeat_timeout_seconds=1.0,
            mode_decoder=lambda _: "POSCTL",
        )
        bridge.process_message(
            Message(
                "HEARTBEAT",
                autopilot=mavutil.mavlink.MAV_AUTOPILOT_PX4,
                base_mode=0,
            ),
            received_at=time.monotonic() - 2.0,
        )
        self.assertEqual(bridge.status()["connection_state"], "STALE")

    def test_new_heartbeat_does_not_reuse_a_stale_position(self) -> None:
        bridge = Px4MavlinkBridge(mode_decoder=lambda _: "POSCTL")
        bridge.process_message(
            Message(
                "HEARTBEAT",
                autopilot=mavutil.mavlink.MAV_AUTOPILOT_PX4,
                base_mode=0,
            ),
            received_at=time.monotonic(),
        )
        bridge.process_message(
            Message(
                "GLOBAL_POSITION_INT",
                lat=225280000,
                lon=1139280000,
                relative_alt=160000,
                vx=0,
                vy=0,
                hdg=65535,
            )
        )
        bridge._last_position_monotonic = time.monotonic() - 4.0
        bridge.process_message(
            Message(
                "HEARTBEAT",
                autopilot=mavutil.mavlink.MAV_AUTOPILOT_PX4,
                base_mode=0,
            ),
            received_at=time.monotonic(),
        )

        self.assertEqual(bridge.status()["connection_state"], "ONLINE")
        self.assertFalse(bridge.status()["position_valid"])
        self.assertFalse(bridge.has_fresh_position)

    def test_ignores_non_px4_heartbeat_and_other_system_telemetry(self) -> None:
        bridge = Px4MavlinkBridge(mode_decoder=lambda _: "POSCTL")
        bridge.process_message(
            Message(
                "HEARTBEAT",
                autopilot=mavutil.mavlink.MAV_AUTOPILOT_INVALID,
                base_mode=128,
            ),
            received_at=time.monotonic(),
        )
        self.assertIsNone(bridge._last_heartbeat_monotonic)

        bridge.process_message(
            Message(
                "HEARTBEAT",
                autopilot=mavutil.mavlink.MAV_AUTOPILOT_PX4,
                base_mode=0,
                source_system=1,
            ),
            received_at=time.monotonic(),
        )
        bridge.process_message(
            Message(
                "GLOBAL_POSITION_INT",
                source_system=2,
                lat=225280000,
                lon=1139280000,
                relative_alt=160000,
                vx=0,
                vy=0,
                hdg=0,
            )
        )
        self.assertFalse(bridge.telemetry.position_valid)

    def test_run_closes_udp_connection_when_lifecycle_is_cancelled(self) -> None:
        connection = FakeConnection()
        bridge = Px4MavlinkBridge(
            connection_factory=lambda *_args, **_kwargs: connection,
            poll_interval_seconds=0.001,
        )

        async def run_and_cancel() -> None:
            task = asyncio.create_task(bridge.run())
            await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        asyncio.run(run_and_cancel())
        self.assertTrue(connection.closed)


if __name__ == "__main__":
    unittest.main()
