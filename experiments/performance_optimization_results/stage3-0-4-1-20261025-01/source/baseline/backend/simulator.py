import math
import time
from dataclasses import dataclass
from typing import TypedDict

from backend.flight_model import BATTERY_DRAIN_PERCENT_PER_SECOND


METERS_PER_DEGREE_LON = 102600.0
METERS_PER_DEGREE_LAT = 111000.0
WAYPOINT_RADIUS_METERS = 8.0


@dataclass(frozen=True)
class Waypoint:
    lon: float
    lat: float
    alt: float


class TelemetryFrame(TypedDict):
    id: str
    task_id: str
    sector_id: str
    lon: float
    lat: float
    alt: float
    heading: float
    speed: float
    battery: float
    target_wp_index: int
    dist_to_wp: float
    flight_mode: str
    leader_id: str | None
    uom_id: str
    timestamp: float
    telemetry_source: str
    attitude: dict[str, float] | None
    px4_armed: bool | None
    px4_satellites: int | None
    px4_battery_valid: bool


class GuidedDroneSim:
    def __init__(
        self,
        drone_id: str,
        task_id: str,
        sector_id: str,
        speed_mps: float,
        route: list[Waypoint],
    ) -> None:
        if len(route) < 2:
            raise ValueError("A flight route must contain at least two waypoints")
        if speed_mps <= 0:
            raise ValueError("speed_mps must be greater than zero")

        self.id = drone_id
        self.task_id = task_id
        self.sector_id = sector_id
        self.speed = speed_mps
        self.route = route
        self.home_waypoint = route[0]
        self.current_wp_idx = 1
        self.lon = route[0].lon
        self.lat = route[0].lat
        self.alt = route[0].alt
        self.heading = 0.0
        self.battery = 100.0
        self.ground_speed = speed_mps
        self.current_drain_multiplier = 1.0
        self.current_headwind = 0.0
        self.flight_mode = "EN_ROUTE"
        self.is_forward = True
        self.target_alt = self.alt
        self.tcas_alt_offset = 0.0
        self.leader_id: str | None = None
        self.offset_x_m = 0.0
        self.offset_y_m = 0.0
        self.formation_speed = speed_mps
        self.formation_heading = 0.0
        self.formation_has_heading = False
        self.formation_return_alt: float | None = None
        self._pending_course: tuple[float, float] | None = None
        self.external_control = False
        self.px4_resume_flight_mode: str | None = None
        self.telemetry_source = "KINEMATICS"
        self.attitude: dict[str, float] | None = None
        self.px4_armed: bool | None = None
        self.px4_satellites: int | None = None
        self.px4_battery_valid = False

    def _advance_waypoint(self) -> None:
        last_index = len(self.route) - 1
        if self.is_forward and self.current_wp_idx == last_index:
            self.is_forward = False
            self.current_wp_idx -= 1
            if self.flight_mode == "AVOIDING_OBSTACLE":
                self.flight_mode = "EN_ROUTE"
        elif not self.is_forward and self.current_wp_idx == 0:
            self.is_forward = True
            self.current_wp_idx += 1
        else:
            self.current_wp_idx += 1 if self.is_forward else -1

    def set_new_route(self, new_route: list[Waypoint]) -> None:
        if self.external_control:
            raise ValueError("A PX4-controlled aircraft cannot be assigned a simulated route")
        if self.flight_mode.startswith("RTH_"):
            raise ValueError("An emergency return route cannot be replaced")
        if len(new_route) < 2:
            raise ValueError("A replacement route must contain at least two waypoints")
        if any(
            not all(math.isfinite(value) for value in (wp.lon, wp.lat, wp.alt))
            or not -180 <= wp.lon <= 180
            or not -90 <= wp.lat <= 90
            or wp.alt < 0
            for wp in new_route
        ):
            raise ValueError("A replacement route contains invalid coordinates")

        self.route = list(new_route)
        self.current_wp_idx = 1
        self.is_forward = True
        self.flight_mode = "AVOIDING_OBSTACLE"

    def trigger_rth(self, safe_route: list[Waypoint] | None = None) -> bool:
        if self.flight_mode in {"RTH_EMERGENCY", "RTH_LANDED", "RTH_HOLD"}:
            return False

        route = safe_route or [
            Waypoint(self.lon, self.lat, self.alt),
            self.home_waypoint,
        ]
        if len(route) < 2:
            raise ValueError("An RTH route must contain at least two waypoints")
        self.route = list(route)
        self.current_wp_idx = 1
        self.is_forward = True
        self.target_alt = self.route[-1].alt
        self.tcas_alt_offset = 0.0
        self.speed = 12.0
        self.ground_speed = self.speed
        self.flight_mode = "RTH_EMERGENCY"
        return True

    def apply_wind_dynamics(
        self,
        drain_multiplier: float,
        headwind: float,
        dt: float,
    ) -> float:
        if (
            not math.isfinite(drain_multiplier)
            or drain_multiplier < 0
            or not math.isfinite(headwind)
            or not math.isfinite(dt)
            or dt <= 0
        ):
            raise ValueError("Wind dynamics inputs must be finite and non-negative")

        if self.speed <= 0:
            effective_speed = 0.0
        else:
            wind_adjusted_speed = (
                self.speed
                - max(0.0, headwind) * 0.3
                + max(0.0, -headwind) * 0.1
            )
            effective_speed = min(self.speed * 1.3, max(6.0, wind_adjusted_speed))
        self.ground_speed = effective_speed
        self.battery = max(
            5.0,
            self.battery - (BATTERY_DRAIN_PERCENT_PER_SECOND * drain_multiplier) * dt,
        )
        return effective_speed

    def apply_resolution(self, action: str) -> None:
        if action not in {"CLIMB_35M", "DESCEND_35M"}:
            raise ValueError(f"Unsupported conflict resolution action: {action}")
        self.target_alt = (
            self.alt + 35.0
            if action == "CLIMB_35M"
            else max(60.0, self.alt - 35.0)
        )
        self.tcas_alt_offset = 35.0 if action == "CLIMB_35M" else -35.0
        self.flight_mode = (
            "TCAS_CLIMB_EVASION"
            if action == "CLIMB_35M"
            else "TCAS_DESCEND_EVASION"
        )

    def set_formation(
        self,
        leader_id: str,
        offset_x_m: float,
        offset_y_m: float,
    ) -> None:
        if not leader_id or not all(
            math.isfinite(value) for value in (offset_x_m, offset_y_m)
        ):
            raise ValueError("Formation leader and offsets must be valid")
        self.leader_id = leader_id
        self.offset_x_m = offset_x_m
        self.offset_y_m = offset_y_m
        self.formation_speed = self.speed
        self.formation_return_alt = self.target_alt if self.target_alt != self.alt else None
        self.flight_mode = "FORMATION_FOLLOWER"

    def clear_formation(self) -> None:
        if self.leader_id is None:
            return
        self.leader_id = None
        self.target_alt = self.formation_return_alt or self.alt
        self.formation_return_alt = None
        self.speed = self.formation_speed
        self.flight_mode = (
            "TCAS_CLIMB_EVASION"
            if self.target_alt > self.alt + 0.5
            else "TCAS_DESCEND_EVASION"
            if self.target_alt < self.alt - 0.5
            else "EN_ROUTE"
        )

    def step(
        self,
        dt: float = 0.2,
        fleet: dict[str, "GuidedDroneSim"] | None = None,
    ) -> TelemetryFrame:
        if dt <= 0:
            raise ValueError("dt must be greater than zero")
        if self.external_control:
            return self.telemetry_snapshot()

        if self.flight_mode in {"RTH_LANDED", "RTH_HOLD"}:
            self.ground_speed = 0.0
            return self._telemetry(0.0, self.current_wp_idx)

        effective_speed = self.apply_wind_dynamics(
            self.current_drain_multiplier,
            self.current_headwind,
            dt,
        )
        if self.leader_id is not None and fleet is not None and self.leader_id in fleet:
            leader = fleet[self.leader_id]
            heading = math.radians(leader.heading)
            offset_east = (
                self.offset_x_m * math.cos(heading)
                - self.offset_y_m * math.sin(heading)
            )
            offset_north = (
                -self.offset_x_m * math.sin(heading)
                - self.offset_y_m * math.cos(heading)
            )
            target_lon = leader.lon + offset_east / METERS_PER_DEGREE_LON
            target_lat = leader.lat + offset_north / METERS_PER_DEGREE_LAT
            delta_east = (target_lon - self.lon) * METERS_PER_DEGREE_LON
            delta_north = (target_lat - self.lat) * METERS_PER_DEGREE_LAT
            delta_up = leader.alt - self.alt
            distance = math.sqrt(delta_east**2 + delta_north**2 + delta_up**2)
            catchup_speed = max(leader.speed, effective_speed, self.formation_speed) + 12.0
            ratio = min(catchup_speed * dt / distance, 1.0) if distance > 0 else 0.0
            self.lon += (delta_east * ratio) / METERS_PER_DEGREE_LON
            self.lat += (delta_north * ratio) / METERS_PER_DEGREE_LAT
            self.alt += delta_up * ratio
            self.heading = leader.heading
            self.speed = leader.speed
            self.flight_mode = "FORMATION_FOLLOWER"
            offset_lon_m = (self.lon - leader.lon) * METERS_PER_DEGREE_LON
            offset_lat_m = (self.lat - leader.lat) * METERS_PER_DEGREE_LAT
            return self._telemetry(
                math.sqrt(offset_lon_m**2 + offset_lat_m**2),
                self.current_wp_idx,
            )

        vertical_difference = self.target_alt - self.alt
        if abs(vertical_difference) > 0.5:
            self.alt += math.copysign(min(8.0 * dt, abs(vertical_difference)), vertical_difference)
        else:
            self.alt = self.target_alt
            if self.flight_mode in {"TCAS_CLIMB_EVASION", "TCAS_DESCEND_EVASION"}:
                self.flight_mode = "EN_ROUTE"

        target = self.route[self.current_wp_idx]
        target_alt = max(60.0, target.alt + self.tcas_alt_offset)
        d_lon_m = (target.lon - self.lon) * METERS_PER_DEGREE_LON
        d_lat_m = (target.lat - self.lat) * METERS_PER_DEGREE_LAT
        d_alt_m = target_alt - self.alt
        distance = math.sqrt(d_lon_m**2 + d_lat_m**2 + d_alt_m**2)

        if distance <= WAYPOINT_RADIUS_METERS:
            if (
                self.flight_mode == "RTH_EMERGENCY"
                and self.current_wp_idx == len(self.route) - 1
            ):
                self.lon = target.lon
                self.lat = target.lat
                self.alt = target.alt
                self.target_alt = target.alt
                self.speed = 0.0
                self.ground_speed = 0.0
                self.flight_mode = "RTH_LANDED"
                return self._telemetry(0.0, self.current_wp_idx)
            self._advance_waypoint()
            target = self.route[self.current_wp_idx]
            d_lon_m = (target.lon - self.lon) * METERS_PER_DEGREE_LON
            d_lat_m = (target.lat - self.lat) * METERS_PER_DEGREE_LAT
            d_alt_m = target_alt - self.alt
            distance = math.sqrt(d_lon_m**2 + d_lat_m**2 + d_alt_m**2)

        self.heading = math.degrees(math.atan2(d_lon_m, d_lat_m)) % 360
        step_distance = effective_speed * dt
        ratio = min(step_distance / distance, 1.0) if distance > 0 else 0.0
        self.lon += (d_lon_m / METERS_PER_DEGREE_LON) * ratio
        self.lat += (d_lat_m / METERS_PER_DEGREE_LAT) * ratio
        self.alt += d_alt_m * ratio
        if abs(self.target_alt - self.alt) <= 0.5:
            self.alt = self.target_alt
            if self.flight_mode in {"TCAS_CLIMB_EVASION", "TCAS_DESCEND_EVASION"}:
                self.flight_mode = "EN_ROUTE"
        remaining_lon = (target.lon - self.lon) * METERS_PER_DEGREE_LON
        remaining_lat = (target.lat - self.lat) * METERS_PER_DEGREE_LAT
        remaining_alt = target_alt - self.alt
        remaining_distance = math.sqrt(
            remaining_lon**2 + remaining_lat**2 + remaining_alt**2
        )
        if self.flight_mode == "RTH_EMERGENCY" and remaining_distance <= WAYPOINT_RADIUS_METERS:
            self.lon = target.lon
            self.lat = target.lat
            self.alt = target.alt
            self.target_alt = target.alt
            self.speed = 0.0
            self.ground_speed = 0.0
            self.flight_mode = "RTH_LANDED"
            remaining_distance = 0.0

        return self._telemetry(
            remaining_distance,
            self.current_wp_idx,
        )

    def _telemetry(self, remaining_distance: float, target_index: int) -> TelemetryFrame:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "sector_id": self.sector_id,
            "lon": round(self.lon, 6),
            "lat": round(self.lat, 6),
            "alt": round(self.alt, 1),
            "heading": round(self.heading, 1),
            "speed": round(self.ground_speed, 1),
            "battery": round(self.battery, 1),
            "target_wp_index": target_index,
            "dist_to_wp": round(remaining_distance, 1),
            "flight_mode": self.flight_mode,
            "leader_id": self.leader_id,
            "uom_id": "UNREGISTERED",
            "timestamp": time.time(),
            "telemetry_source": self.telemetry_source,
            "attitude": self.attitude,
            "px4_armed": self.px4_armed,
            "px4_satellites": self.px4_satellites,
            "px4_battery_valid": self.px4_battery_valid,
        }

    def telemetry_snapshot(self) -> TelemetryFrame:
        if self.flight_mode in {"RTH_LANDED", "RTH_HOLD"}:
            distance = 0.0
        else:
            target = self.route[self.current_wp_idx]
            target_alt = max(60.0, target.alt + self.tcas_alt_offset)
            distance = math.sqrt(
                ((target.lon - self.lon) * METERS_PER_DEGREE_LON) ** 2
                + ((target.lat - self.lat) * METERS_PER_DEGREE_LAT) ** 2
                + (target_alt - self.alt) ** 2
            )
        return self._telemetry(distance, self.current_wp_idx)


class FleetManager:
    def __init__(self) -> None:
        self.sectors: dict[str, dict[str, object]] = {
            "SECTOR-WEST": {
                "id": "SECTOR-WEST",
                "name": "南山高新技术产业片区",
                "center": {"lon": 113.9350, "lat": 22.5320, "alt": 2500},
                "radius": 4500,
                "color": "#38bdf8",
                "description": "无人机研发测试基地与海岸线常态化低空巡查",
            },
            "SECTOR-CENTRAL": {
                "id": "SECTOR-CENTRAL",
                "name": "福田核心枢纽空域",
                "center": {"lon": 114.0578, "lat": 22.5431, "alt": 2000},
                "radius": 3800,
                "color": "#34d399",
                "description": "楼宇间医疗速递与市政高架巡检",
            },
            "SECTOR-EAST": {
                "id": "SECTOR-EAST",
                "name": "盐田临港国际物流空域",
                "center": {"lon": 114.2560, "lat": 22.5850, "alt": 2800},
                "radius": 5000,
                "color": "#fbbf24",
                "description": "港区集装箱物流与远洋锚地船舶离岸补给",
            },
            "CORRIDOR-TRUNK": {
                "id": "CORRIDOR-TRUNK",
                "name": "东西向跨区重载飞行走廊",
                "center": {"lon": 114.1500, "lat": 22.5600, "alt": 18000},
                "radius": 15000,
                "color": "#f43f5e",
                "description": "连接福田与盐田的长距离大载重物流干线",
            },
        }

        routes = {
            "#TK-101": [
                Waypoint(113.9280, 22.5280, 160.0),
                Waypoint(113.9350, 22.5400, 200.0),
                Waypoint(113.9450, 22.5320, 180.0),
            ],
            "#TK-102": [
                Waypoint(114.0510, 22.5380, 150.0),
                Waypoint(114.0580, 22.5380, 150.0),
                Waypoint(114.0660, 22.5400, 160.0),
            ],
            "#TK-103": [
                Waypoint(114.2480, 22.5780, 180.0),
                Waypoint(114.2620, 22.5920, 220.0),
                Waypoint(114.2700, 22.5820, 190.0),
            ],
            "#TK-104": [
                Waypoint(114.0300, 22.5440, 320.0),
                Waypoint(114.1100, 22.5600, 350.0),
                Waypoint(114.1500, 22.5580, 350.0),
                Waypoint(114.2000, 22.5700, 350.0),
                Waypoint(114.2760, 22.5850, 300.0),
            ],
        }

        self.drones = [
            GuidedDroneSim(
                "UAV-001", "#TK-101", "SECTOR-WEST", 22.0, routes["#TK-101"]
            ),
            GuidedDroneSim(
                "UAV-002", "#TK-102", "SECTOR-CENTRAL", 18.0, routes["#TK-102"]
            ),
            GuidedDroneSim(
                "UAV-003", "#TK-103", "SECTOR-EAST", 24.0, routes["#TK-103"]
            ),
            GuidedDroneSim(
                "UAV-004", "#TK-104", "CORRIDOR-TRUNK", 38.0, routes["#TK-104"]
            ),
        ]
        self.missions = {
            "#TK-101": {
                "id": "#TK-101",
                "name": "南山高新园区海岸线红外巡查",
                "assigned_uav": "UAV-001",
                "sector_id": "SECTOR-WEST",
                "state": "RUNNING",
                "waypoints": [vars(waypoint) for waypoint in routes["#TK-101"]],
            },
            "#TK-102": {
                "id": "#TK-102",
                "name": "福田核心枢纽楼宇医疗速递",
                "assigned_uav": "UAV-002",
                "sector_id": "SECTOR-CENTRAL",
                "state": "RUNNING",
                "waypoints": [vars(waypoint) for waypoint in routes["#TK-102"]],
            },
            "#TK-103": {
                "id": "#TK-103",
                "name": "盐田港远洋货轮关键航件配给",
                "assigned_uav": "UAV-003",
                "sector_id": "SECTOR-EAST",
                "state": "RUNNING",
                "waypoints": [vars(waypoint) for waypoint in routes["#TK-103"]],
            },
            "#TK-104": {
                "id": "#TK-104",
                "name": "福田—盐田约25公里跨区高速干线调度",
                "assigned_uav": "UAV-004",
                "sector_id": "CORRIDOR-TRUNK",
                "state": "RUNNING",
                "waypoints": [vars(waypoint) for waypoint in routes["#TK-104"]],
            },
        }

    def trigger_headon_conflict(self) -> None:
        drone_a = next(drone for drone in self.drones if drone.id == "UAV-001")
        drone_b = next(drone for drone in self.drones if drone.id == "UAV-002")
        for drone in (drone_a, drone_b):
            drone.clear_formation()
            drone.target_alt = 180.0
            drone.tcas_alt_offset = 0.0
            drone.alt = 180.0
            drone.sector_id = "SECTOR-CENTRAL"
            drone.speed = 25.0
            drone.flight_mode = "EN_ROUTE"

        drone_a.lon, drone_a.lat = 114.050, 22.543
        drone_a.heading = 90.0
        drone_a.route = [
            Waypoint(114.050, 22.543, 180.0),
            Waypoint(114.070, 22.543, 180.0),
        ]
        drone_b.lon, drone_b.lat = 114.05097, 22.543
        drone_b.heading = 270.0
        drone_b.route = [
            Waypoint(114.05097, 22.543, 180.0),
            Waypoint(114.045, 22.543, 180.0),
        ]
        for drone in (drone_a, drone_b):
            drone.current_wp_idx = 1
            drone.is_forward = True
        mission_a = self.missions[drone_a.task_id]
        mission_b = self.missions[drone_b.task_id]
        for drone, mission in ((drone_a, mission_a), (drone_b, mission_b)):
            mission["sector_id"] = "SECTOR-CENTRAL"
            mission["waypoints"] = [vars(waypoint) for waypoint in drone.route]

    def activate_formation(self) -> None:
        leader = next(drone for drone in self.drones if drone.id == "UAV-001")
        follower = next(drone for drone in self.drones if drone.id == "UAV-002")
        follower.set_formation(leader.id, 60.0, 45.0)
        if leader.leader_id is None:
            leader.flight_mode = "FORMATION_LEADER"

    def disband_formation(self) -> None:
        leader = next(drone for drone in self.drones if drone.id == "UAV-001")
        follower = next(drone for drone in self.drones if drone.id == "UAV-002")
        follower.clear_formation()
        if leader.flight_mode == "FORMATION_LEADER":
            leader.flight_mode = "EN_ROUTE"

    def get_drone(self, drone_id: str) -> GuidedDroneSim | None:
        return next((drone for drone in self.drones if drone.id == drone_id), None)

    def get_telemetry_frame(
        self,
        dt: float = 0.2,
        externally_controlled_uav_ids: set[str] | None = None,
    ) -> list[TelemetryFrame]:
        fleet = {drone.id: drone for drone in self.drones}
        externally_controlled = externally_controlled_uav_ids or set()

        def frame_for(drone: GuidedDroneSim) -> TelemetryFrame:
            if drone.id in externally_controlled:
                return drone.telemetry_snapshot()
            return drone.step(dt, fleet)

        frames = [
            frame_for(drone)
            for drone in self.drones
            if drone.leader_id is None
        ]
        frames.extend(
            frame_for(drone)
            for drone in self.drones
            if drone.leader_id is not None
        )
        return frames

    def get_missions(self) -> dict[str, dict[str, object]]:
        return self.missions

    def get_sectors(self) -> dict[str, dict[str, object]]:
        return self.sectors
