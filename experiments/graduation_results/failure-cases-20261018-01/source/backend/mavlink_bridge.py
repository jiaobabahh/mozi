import asyncio
import logging
import math
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Literal

from pymavlink import mavutil

logger = logging.getLogger(__name__)

ConnectionState = Literal["DISABLED", "LISTENING", "ONLINE", "STALE", "ERROR"]


@dataclass
class Px4Telemetry:
    position_valid: bool = False
    latitude: float | None = None
    longitude: float | None = None
    relative_altitude_m: float | None = None
    ground_speed_mps: float | None = None
    heading_deg: float | None = None
    roll_deg: float | None = None
    pitch_deg: float | None = None
    yaw_deg: float | None = None
    battery_percent: float | None = None
    satellites: int | None = None
    armed: bool | None = None
    flight_mode: str = "UNKNOWN"


class Px4MavlinkBridge:
    def __init__(
        self,
        connection_url: str = "udpin:127.0.0.1:14550",
        enabled: bool = True,
        heartbeat_timeout_seconds: float = 3.0,
        poll_interval_seconds: float = 0.005,
        reconnect_interval_seconds: float = 2.0,
        connection_factory: Callable[..., Any] | None = None,
        mode_decoder: Callable[[Any], str] | None = None,
    ) -> None:
        if heartbeat_timeout_seconds <= 0 or poll_interval_seconds <= 0:
            raise ValueError("MAVLink timeouts must be greater than zero")
        if reconnect_interval_seconds <= 0:
            raise ValueError("The MAVLink reconnect interval must be greater than zero")

        self.connection_url = connection_url
        self.enabled = enabled
        self.heartbeat_timeout_seconds = heartbeat_timeout_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self.reconnect_interval_seconds = reconnect_interval_seconds
        self.telemetry = Px4Telemetry()
        self._connection_factory = connection_factory or mavutil.mavlink_connection
        self._mode_decoder = mode_decoder or mavutil.mode_string_v10
        self._connection: Any | None = None
        self._last_heartbeat_monotonic: float | None = None
        self._last_heartbeat_timestamp: float | None = None
        self._last_position_monotonic: float | None = None
        self._system_id: int | None = None
        self._error: str | None = None

    @property
    def is_online(self) -> bool:
        return self._connection_state() == "ONLINE"

    @property
    def has_fresh_position(self) -> bool:
        return (
            self.telemetry.position_valid
            and self._last_position_monotonic is not None
            and time.monotonic() - self._last_position_monotonic
            <= self.heartbeat_timeout_seconds
        )

    def _connection_state(self, now: float | None = None) -> ConnectionState:
        if not self.enabled:
            return "DISABLED"
        if self._error is not None:
            return "ERROR"
        if self._last_heartbeat_monotonic is None:
            return "LISTENING"
        elapsed = (time.monotonic() if now is None else now) - self._last_heartbeat_monotonic
        return "ONLINE" if elapsed <= self.heartbeat_timeout_seconds else "STALE"

    def status(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "connection_state": self._connection_state(),
            "connection_url": self.connection_url,
            "last_heartbeat": self._last_heartbeat_timestamp,
            "error": self._error,
            "position_valid": self.has_fresh_position,
            "telemetry": asdict(self.telemetry),
        }

    def process_message(self, message: Any, received_at: float | None = None) -> None:
        """Apply one decoded MAVLink message; unknown packet types are ignored."""
        message_type = message.get_type()
        if message_type == "HEARTBEAT":
            if int(message.autopilot) != mavutil.mavlink.MAV_AUTOPILOT_PX4:
                return
            get_source_system = getattr(message, "get_srcSystem", None)
            source_system = get_source_system() if callable(get_source_system) else None
            if self._system_id is not None and source_system not in {
                None,
                self._system_id,
            }:
                return
            mode = self._mode_decoder(message)
            self._last_heartbeat_monotonic = (
                time.monotonic() if received_at is None else received_at
            )
            self._last_heartbeat_timestamp = time.time()
            if source_system is not None:
                self._system_id = int(source_system)
            armed_flag = mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED
            self.telemetry.armed = bool(int(message.base_mode) & armed_flag)
            self.telemetry.flight_mode = str(mode)[:64] or "UNKNOWN"
            self._error = None
        else:
            get_source_system = getattr(message, "get_srcSystem", None)
            source_system = get_source_system() if callable(get_source_system) else None
            if (
                self._system_id is not None
                and source_system is not None
                and int(source_system) != self._system_id
            ):
                return

        if message_type == "ATTITUDE":
            roll = float(message.roll)
            pitch = float(message.pitch)
            yaw = float(message.yaw)
            if not all(math.isfinite(value) for value in (roll, pitch, yaw)):
                raise ValueError("ATTITUDE contains a non-finite angle")
            self.telemetry.roll_deg = math.degrees(roll)
            self.telemetry.pitch_deg = math.degrees(pitch)
            self.telemetry.yaw_deg = math.degrees(yaw) % 360.0
            self.telemetry.heading_deg = self.telemetry.yaw_deg
        elif message_type == "GLOBAL_POSITION_INT":
            latitude = int(message.lat) / 10_000_000.0
            longitude = int(message.lon) / 10_000_000.0
            altitude = int(message.relative_alt) / 1000.0
            if (
                not math.isfinite(latitude)
                or not math.isfinite(longitude)
                or not math.isfinite(altitude)
                or not -90.0 <= latitude <= 90.0
                or not -180.0 <= longitude <= 180.0
                or altitude < 0.0
            ):
                raise ValueError("GLOBAL_POSITION_INT contains an invalid position")

            self.telemetry.position_valid = True
            self._last_position_monotonic = time.monotonic()
            self.telemetry.latitude = latitude
            self.telemetry.longitude = longitude
            self.telemetry.relative_altitude_m = altitude
            self.telemetry.ground_speed_mps = math.hypot(
                float(message.vx), float(message.vy)
            ) / 100.0
            heading = int(message.hdg)
            if heading != 65535:
                self.telemetry.heading_deg = (heading / 100.0) % 360.0
        elif message_type == "GPS_RAW_INT":
            satellites = int(message.satellites_visible)
            if satellites != 255:
                self.telemetry.satellites = satellites
        elif message_type == "SYS_STATUS":
            battery_remaining = int(message.battery_remaining)
            if 0 <= battery_remaining <= 100:
                self.telemetry.battery_percent = float(battery_remaining)

    async def run(self) -> None:
        if not self.enabled:
            return

        try:
            while True:
                if self._connection is None:
                    try:
                        self._connection = self._connection_factory(
                            self.connection_url,
                            source_system=255,
                        )
                        self._error = None
                        logger.info("MAVLink listener opened on %s", self.connection_url)
                    except (OSError, TypeError, ValueError) as error:
                        self._error = f"Unable to open MAVLink listener: {error}"
                        logger.error("%s", self._error)
                        await asyncio.sleep(self.reconnect_interval_seconds)
                        continue

                try:
                    message = self._connection.recv_match(blocking=False)
                except (OSError, ValueError) as error:
                    self._error = f"MAVLink receive failed: {error}"
                    logger.error("%s", self._error)
                    self._close_connection()
                    self._last_heartbeat_monotonic = None
                    self._last_position_monotonic = None
                    self.telemetry.position_valid = False
                    await asyncio.sleep(self.reconnect_interval_seconds)
                    continue

                if message is not None:
                    try:
                        self.process_message(message)
                    except (AttributeError, TypeError, ValueError) as error:
                        logger.warning("Dropped invalid MAVLink message: %s", error)

                await asyncio.sleep(self.poll_interval_seconds)
        except asyncio.CancelledError:
            self._close_connection()
            raise

    def _close_connection(self) -> None:
        connection, self._connection = self._connection, None
        if connection is None:
            return
        try:
            connection.close()
        except OSError as error:
            logger.warning("Unable to close MAVLink listener cleanly: %s", error)
