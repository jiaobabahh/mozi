import math
import time
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from backend.simulator import (
    METERS_PER_DEGREE_LAT,
    METERS_PER_DEGREE_LON,
    GuidedDroneSim,
    Waypoint,
)

UgvStatus = Literal[
    "STANDBY",
    "MOVING_TO_DOCK",
    "DOCK_READY",
    "DOCKING",
    "DELIVERING",
    "DELIVERY_COMPLETED",
]
HandshakeStatus = Literal[
    "IDLE",
    "APPROACHING",
    "TRANSFERRING",
    "DELIVERING",
    "FINISHED",
]


@dataclass(frozen=True)
class GroundWaypoint:
    lon: float
    lat: float


class UgvTelemetry(TypedDict):
    id: str
    lon: float
    lat: float
    alt: float
    heading: float
    speed: float
    battery: float
    status: UgvStatus
    has_cargo: bool
    timestamp: float


class SavedUavState(TypedDict):
    route: list[Waypoint]
    speed: float
    current_wp_idx: int
    is_forward: bool
    flight_mode: str
    target_alt: float
    tcas_alt_offset: float


class UGVSim:
    def __init__(
        self,
        ugv_id: str,
        base_lon: float,
        base_lat: float,
        speed_mps: float = 6.0,
    ) -> None:
        if not ugv_id:
            raise ValueError("A UGV identifier is required")
        if not all(math.isfinite(value) for value in (base_lon, base_lat, speed_mps)):
            raise ValueError("UGV coordinates and speed must be finite")
        if not -180 <= base_lon <= 180 or not -90 <= base_lat <= 90:
            raise ValueError("UGV base coordinates are outside valid bounds")
        if speed_mps <= 0:
            raise ValueError("UGV speed must be greater than zero")

        self.id = ugv_id
        self.lon = base_lon
        self.lat = base_lat
        self.alt = 0.0
        self.heading = 0.0
        self.speed = speed_mps
        self.battery = 95.0
        self.status: UgvStatus = "STANDBY"
        self.has_cargo = False
        self.current_route: list[GroundWaypoint] = []
        self.current_wp_idx = 0

    def assign_route(
        self,
        route: list[GroundWaypoint],
        status: Literal["MOVING_TO_DOCK", "DELIVERING"],
    ) -> None:
        if not route or any(
            not math.isfinite(point.lon)
            or not math.isfinite(point.lat)
            or not -180 <= point.lon <= 180
            or not -90 <= point.lat <= 90
            for point in route
        ):
            raise ValueError("UGV route must contain valid ground coordinates")
        self.current_route = list(route)
        self.current_wp_idx = 0
        self.status = status

    def step(self, dt: float = 0.2) -> UgvTelemetry:
        if not math.isfinite(dt) or dt <= 0:
            raise ValueError("dt must be positive and finite")

        if self.current_route and self.current_wp_idx < len(self.current_route):
            target = self.current_route[self.current_wp_idx]
            delta_x = (target.lon - self.lon) * METERS_PER_DEGREE_LON
            delta_y = (target.lat - self.lat) * METERS_PER_DEGREE_LAT
            distance = math.hypot(delta_x, delta_y)

            if distance <= 2.0:
                self.current_wp_idx += 1
                if self.current_wp_idx >= len(self.current_route):
                    self.current_route = []
                    self.current_wp_idx = 0
                    if self.status == "MOVING_TO_DOCK":
                        self.status = "DOCK_READY"
                    elif self.status == "DELIVERING":
                        self.status = "DELIVERY_COMPLETED"
            else:
                self.heading = math.degrees(math.atan2(delta_x, delta_y)) % 360
                ratio = min(self.speed * dt / distance, 1.0)
                self.lon += (target.lon - self.lon) * ratio
                self.lat += (target.lat - self.lat) * ratio

        self.battery = max(10.0, self.battery - 0.005 * dt)
        return {
            "id": self.id,
            "lon": round(self.lon, 6),
            "lat": round(self.lat, 6),
            "alt": 0.0,
            "heading": round(self.heading, 1),
            "speed": round(self.speed if self.current_route else 0.0, 1),
            "battery": round(self.battery, 1),
            "status": self.status,
            "has_cargo": self.has_cargo,
            "timestamp": time.time(),
        }


class AirGroundCoordinator:
    DOCK_ALTITUDE_M = 3.0
    RENDEZVOUS_RADIUS_M = 5.0
    CARGO_TRANSFER_SECONDS = 4.0

    def __init__(self) -> None:
        self.vertiport: dict[str, Any] = {
            "id": "VERTIPORT-01",
            "name": "福田 CBD 低空空地接驳枢纽",
            "lon": 114.0510,
            "lat": 22.5420,
            "radius_m": 25.0,
        }
        self.ugvs = [
            UGVSim("UGV-01", 114.0515, 22.5410, speed_mps=7.0),
            UGVSim("UGV-02", 114.0575, 22.5440, speed_mps=6.5),
        ]
        self.mission_state: HandshakeStatus = "IDLE"
        self.transfer_progress = 0.0
        self.active_uav_id: str | None = None
        self.active_ugv_id: str | None = None
        self._saved_uav_state: SavedUavState | None = None
        self._transfer_elapsed = 0.0
        self._uav_returned = False

    def trigger_joint_delivery(
        self,
        drones: dict[str, GuidedDroneSim],
        uav_id: str = "UAV-002",
        ugv_id: str = "UGV-01",
    ) -> dict[str, str]:
        if self.mission_state in {"APPROACHING", "TRANSFERRING", "DELIVERING"}:
            raise ValueError("已有空地接驳任务正在运行")
        uav = drones.get(uav_id)
        ugv = next((vehicle for vehicle in self.ugvs if vehicle.id == ugv_id), None)
        if uav is None or ugv is None:
            raise ValueError("指定的无人机或地面机器人不可用")
        if (
            uav.leader_id is not None
            or uav.flight_mode.startswith(("TCAS_", "RTH_"))
            or uav.flight_mode
            in {
                "DESCENT_TO_VERTIPORT",
                "HOVER_TRANSFER",
                "RETURNING_TO_BASE",
                "RETURNED_TO_BASE",
            }
        ):
            raise ValueError("无人机正处于安全处置、编队或接驳状态，暂不可执行接驳")

        self._saved_uav_state = {
            "route": list(uav.route),
            "speed": uav.speed,
            "current_wp_idx": uav.current_wp_idx,
            "is_forward": uav.is_forward,
            "flight_mode": uav.flight_mode,
            "target_alt": uav.target_alt,
            "tcas_alt_offset": uav.tcas_alt_offset,
        }
        uav.speed = 0.0
        uav.tcas_alt_offset = 0.0
        self.active_uav_id = uav_id
        self.active_ugv_id = ugv_id
        self.mission_state = "APPROACHING"
        self.transfer_progress = 0.0
        self._transfer_elapsed = 0.0
        self._uav_returned = False

        dock = GroundWaypoint(self.vertiport["lon"], self.vertiport["lat"])
        ugv.assign_route(
            [
                GroundWaypoint(114.0525, 22.5415),
                dock,
            ],
            "MOVING_TO_DOCK",
        )
        ugv.has_cargo = False
        return {
            "status": "SUCCESS",
            "mission_state": self.mission_state,
            "active_uav": uav_id,
            "active_ugv": ugv_id,
        }

    @staticmethod
    def _horizontal_distance_m(
        first_lon: float,
        first_lat: float,
        second_lon: float,
        second_lat: float,
    ) -> float:
        return math.hypot(
            (second_lon - first_lon) * METERS_PER_DEGREE_LON,
            (second_lat - first_lat) * METERS_PER_DEGREE_LAT,
        )

    def _begin_return(self, uav: GuidedDroneSim) -> None:
        if self._saved_uav_state is None:
            raise RuntimeError("Cannot return a UAV without its saved flight state")
        home = self._saved_uav_state["route"][0]
        uav.set_new_route(
            [
                Waypoint(uav.lon, uav.lat, max(self.DOCK_ALTITUDE_M, uav.alt)),
                home,
            ]
        )
        uav.speed = self._saved_uav_state["speed"]
        uav.tcas_alt_offset = 0.0
        uav.target_alt = home.alt
        uav.flight_mode = "RETURNING_TO_BASE"
        self._uav_returned = False

    def _restore_uav(self, uav: GuidedDroneSim) -> None:
        if self._saved_uav_state is None:
            return
        uav.route = self._saved_uav_state["route"]
        uav.speed = self._saved_uav_state["speed"]
        uav.current_wp_idx = self._saved_uav_state["current_wp_idx"]
        uav.is_forward = self._saved_uav_state["is_forward"]
        uav.flight_mode = self._saved_uav_state["flight_mode"]
        uav.target_alt = self._saved_uav_state["target_alt"]
        uav.tcas_alt_offset = self._saved_uav_state["tcas_alt_offset"]
        self._uav_returned = True

    def abort_for_emergency(
        self,
        drones: dict[str, GuidedDroneSim],
        uav_id: str,
    ) -> bool:
        if (
            self.active_uav_id != uav_id
            or self.mission_state not in {"APPROACHING", "TRANSFERRING", "DELIVERING"}
        ):
            return False

        if uav_id not in drones:
            raise ValueError(f"Cannot abort air-ground mission: UAV {uav_id} is unavailable")
        ugv = next(
            (vehicle for vehicle in self.ugvs if vehicle.id == self.active_ugv_id),
            None,
        )
        if ugv is None:
            raise RuntimeError("Cannot abort air-ground mission: active UGV is unavailable")
        ugv.current_route = []
        ugv.current_wp_idx = 0
        ugv.status = "STANDBY"
        self._saved_uav_state = None
        self._transfer_elapsed = 0.0
        self._uav_returned = False
        self.mission_state = "FINISHED"
        return True

    def update_handshake(
        self,
        drones: dict[str, GuidedDroneSim],
        dt: float = 0.2,
    ) -> None:
        if not math.isfinite(dt) or dt <= 0:
            raise ValueError("dt must be positive and finite")

        ugv_frames = {ugv.id: ugv.step(dt) for ugv in self.ugvs}
        if self.mission_state in {"IDLE", "FINISHED"}:
            return
        if self.active_uav_id is None or self.active_ugv_id is None:
            raise RuntimeError("Active air-ground mission is missing its participants")

        uav = drones.get(self.active_uav_id)
        ugv = next((vehicle for vehicle in self.ugvs if vehicle.id == self.active_ugv_id), None)
        if uav is None or ugv is None:
            raise RuntimeError("An active air-ground participant is unavailable")

        if self.mission_state == "APPROACHING":
            dx = (self.vertiport["lon"] - uav.lon) * METERS_PER_DEGREE_LON
            dy = (self.vertiport["lat"] - uav.lat) * METERS_PER_DEGREE_LAT
            distance = math.hypot(dx, dy)
            approach_distance = min(distance, 12.0 * dt)
            approach_ratio = approach_distance / distance if distance > 0 else 0.0
            uav.lon += (self.vertiport["lon"] - uav.lon) * approach_ratio
            uav.lat += (self.vertiport["lat"] - uav.lat) * approach_ratio
            if uav.alt > self.DOCK_ALTITUDE_M:
                uav.alt = max(self.DOCK_ALTITUDE_M, uav.alt - 15.0 * dt)
            uav.flight_mode = "DESCENT_TO_VERTIPORT"

            distance_after_approach = self._horizontal_distance_m(
                uav.lon,
                uav.lat,
                self.vertiport["lon"],
                self.vertiport["lat"],
            )
            docked_ugv = ugv_frames[self.active_ugv_id]
            ugv_at_dock = (
                docked_ugv["status"] in {"DOCK_READY", "STANDBY"}
                and self._horizontal_distance_m(
                    ugv.lon,
                    ugv.lat,
                    self.vertiport["lon"],
                    self.vertiport["lat"],
                )
                <= self.RENDEZVOUS_RADIUS_M
            )
            if (
                distance_after_approach <= self.RENDEZVOUS_RADIUS_M
                and uav.alt <= self.DOCK_ALTITUDE_M
                and ugv_at_dock
            ):
                self.mission_state = "TRANSFERRING"
                uav.flight_mode = "HOVER_TRANSFER"
                ugv.status = "DOCKING"
            elif distance > self.RENDEZVOUS_RADIUS_M:
                uav.heading = math.degrees(math.atan2(dx, dy)) % 360

        elif self.mission_state == "TRANSFERRING":
            uav.lon = self.vertiport["lon"]
            uav.lat = self.vertiport["lat"]
            uav.alt = self.DOCK_ALTITUDE_M
            uav.flight_mode = "HOVER_TRANSFER"
            ugv.status = "DOCKING"
            self._transfer_elapsed += dt
            self.transfer_progress = min(
                100.0,
                self._transfer_elapsed / self.CARGO_TRANSFER_SECONDS * 100.0,
            )
            if self.transfer_progress >= 100.0:
                ugv.has_cargo = True
                ugv.assign_route(
                    [
                        GroundWaypoint(114.0500, 22.5400),
                        GroundWaypoint(114.0480, 22.5350),
                    ],
                    "DELIVERING",
                )
                self._begin_return(uav)
                self.mission_state = "DELIVERING"

        elif self.mission_state == "DELIVERING":
            home = self._saved_uav_state["route"][0] if self._saved_uav_state else None
            if (
                not self._uav_returned
                and home is not None
                and self._horizontal_distance_m(uav.lon, uav.lat, home.lon, home.lat)
                <= 12.0
                and abs(uav.alt - home.alt) <= 10.0
            ):
                uav.lon = home.lon
                uav.lat = home.lat
                uav.alt = home.alt
                uav.speed = 0.0
                uav.target_alt = home.alt
                uav.flight_mode = "RETURNED_TO_BASE"
                self._uav_returned = True

            if self._uav_returned and home is not None:
                uav.lon = home.lon
                uav.lat = home.lat
                uav.alt = home.alt
                uav.speed = 0.0
                uav.target_alt = home.alt
                uav.flight_mode = "RETURNED_TO_BASE"

            if ugv.status == "DELIVERY_COMPLETED" and self._uav_returned:
                self._restore_uav(uav)
                self.mission_state = "FINISHED"

    def get_state(self) -> dict[str, Any]:
        return {
            "mission_state": self.mission_state,
            "transfer_progress": round(self.transfer_progress, 1),
            "vertiport": dict(self.vertiport),
            "active_uav": self.active_uav_id,
            "active_ugv": self.active_ugv_id,
            "ugvs": [
                {
                    "id": ugv.id,
                    "lon": round(ugv.lon, 6),
                    "lat": round(ugv.lat, 6),
                    "alt": 0.0,
                    "heading": round(ugv.heading, 1),
                    "speed": round(ugv.speed if ugv.current_route else 0.0, 1),
                    "battery": round(ugv.battery, 1),
                    "status": ugv.status,
                    "has_cargo": ugv.has_cargo,
                    "timestamp": time.time(),
                }
                for ugv in self.ugvs
            ],
        }
