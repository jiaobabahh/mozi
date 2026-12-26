"""Simulation commands for one fleet. No HTTP state or hardware command channel."""

import asyncio
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from uuid import uuid4

from algorithms.a_star_3d import (
    AStar3DPlanner,
    GeoPoint,
    NoSafePathError,
    ObstacleCylinder,
)
from algorithms.task_scheduler import ContractNetScheduler
from backend.ai_decision_engine import MIN_RTH_RESERVE_PERCENT, AIDecisionEngine
from backend.compliance import FlightComplianceEngine
from backend.simulator import (
    METERS_PER_DEGREE_LAT,
    METERS_PER_DEGREE_LON,
    FleetManager,
    GuidedDroneSim,
    Waypoint,
)
from backend.ugv_simulator import AirGroundCoordinator


class DispatchError(Exception):
    """An engine returned a result that cannot be applied to the fleet."""


class InvalidIntent(DispatchError):
    """The command has no actionable intent or eligible candidate."""


class AircraftNotFound(DispatchError):
    """An explicitly requested aircraft does not exist."""


class FleetUnavailable(DispatchError):
    """The selected aircraft or its sector is unavailable."""


class DispatchConflict(DispatchError):
    """The current state or route precludes a safe assignment."""


def _horizontal_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    return math.hypot(
        (lon2 - lon1) * METERS_PER_DEGREE_LON,
        (lat2 - lat1) * METERS_PER_DEGREE_LAT,
    )


def _distance_along(drone: GuidedDroneSim, waypoints: Iterable[Waypoint]) -> float:
    previous = drone
    distance = 0.0
    for point in waypoints:
        distance += _horizontal_m(previous.lon, previous.lat, point.lon, point.lat)
        previous = point
    return distance


def remaining_route_distance_m(drone: GuidedDroneSim) -> float:
    if drone.is_forward:
        return _distance_along(drone, drone.route[drone.current_wp_idx :])
    return _distance_along(drone, reversed(drone.route[: drone.current_wp_idx + 1]))


def _coordinates(route: Iterable[GeoPoint]) -> list[dict[str, float]]:
    return [{"lon": lon, "lat": lat, "alt": alt} for lon, lat, alt in route]


@dataclass(frozen=True)
class FlightDispatch:
    fleet: FleetManager
    air_ground: AirGroundCoordinator
    engine: AIDecisionEngine
    scheduler: ContractNetScheduler
    planner: AStar3DPlanner
    compliance: FlightComplianceEngine
    certificates: Mapping[str, Mapping[str, object]]
    obstacles: list[ObstacleCylinder]
    sync_telemetry: Callable[[], set[str]]

    def _in_handoff(self, drone: GuidedDroneSim) -> bool:
        return self.air_ground.active_uav_id == drone.id and self.air_ground.mission_state in {
            "APPROACHING",
            "TRANSFERRING",
            "DELIVERING",
        }

    def unavailable_reason(self, drone: GuidedDroneSim) -> str | None:
        if drone.external_control:
            return "REJECTED: UAV-001 正由 PX4 SITL 接管；只读遥测桥不接受仿真派单"
        if drone.flight_mode.startswith("RTH_"):
            return "REJECTED: 飞行器正执行紧急返航，不能接收新任务"
        if drone.flight_mode.startswith("TCAS_"):
            return "REJECTED: 飞行器正执行 TCAS 冲突解脱"
        if drone.flight_mode.startswith("FORMATION_") or drone.leader_id is not None:
            return "REJECTED: 飞行器正处于双机编队"
        if drone.flight_mode in {
            "DESCENT_TO_VERTIPORT",
            "HOVER_TRANSFER",
            "RETURNING_TO_BASE",
            "RETURNED_TO_BASE",
        }:
            return "REJECTED: 飞行器正执行空地接驳或返航流程"
        if self._in_handoff(drone):
            return "REJECTED: 飞行器正参与空地接驳"
        return None

    def _active_task_load_penalty(self, drone: GuidedDroneSim) -> float:
        mission = self.fleet.missions.get(drone.task_id)
        if mission is None or mission.get("state") != "RUNNING":
            return 0.0
        # Contract bids score the outstanding forward leg, unlike the wind and
        # natural-language models which follow the actual direction of travel.
        index = min(drone.current_wp_idx, len(drone.route) - 1)
        distance = _distance_along(drone, drone.route[index:])
        return min(30.0, distance / 1000.0 * 1.2)

    def _candidates(self, *, tender: bool) -> list[dict[str, object]]:
        self.sync_telemetry()
        candidates = []
        for drone in self.fleet.drones:
            reason = self.unavailable_reason(drone)
            candidate: dict[str, object] = {
                "id": drone.id,
                "lon": drone.lon,
                "lat": drone.lat,
                "heading": drone.heading,
                "battery": drone.battery,
                "is_available": reason is None,
            }
            if tender:
                candidate.update(
                    task_id=drone.task_id,
                    alt=drone.alt,
                    speed=drone.speed,
                    task_load_penalty=self._active_task_load_penalty(drone),
                    availability_reason=reason,
                )
            else:
                candidate.update(
                    flight_mode=drone.flight_mode,
                    leader_id=drone.leader_id,
                    speed=drone.ground_speed,
                    remaining_route_distance_m=remaining_route_distance_m(drone),
                )
            candidate.update(self.certificates.get(drone.id, {}))
            candidates.append(candidate)
        return candidates

    def _assign(
        self,
        drone: GuidedDroneSim,
        *,
        task_id: str,
        name: str,
        sector_id: str,
        route: list[dict[str, float]],
        clearance: str,
        mode: str,
    ) -> None:
        # set_new_route validates the entire route before changing the aircraft.
        # Do not suspend its previous mission until those checks have succeeded.
        if not clearance:
            raise DispatchError("任务缺少空域审查凭证")
        points = [Waypoint(float(p["lon"]), float(p["lat"]), float(p["alt"])) for p in route]
        try:
            drone.set_new_route(points)
        except ValueError as error:
            raise DispatchConflict(str(error)) from error
        previous = self.fleet.missions.get(drone.task_id)
        if previous is not None:
            previous["state"] = "QUEUEING"
        drone.task_id = task_id
        drone.flight_mode = mode
        self.fleet.missions[task_id] = {
            "id": task_id,
            "name": name,
            "assigned_uav": drone.id,
            "sector_id": sector_id,
            "state": "RUNNING",
            "waypoints": [vars(point).copy() for point in points],
            "clearance_token": clearance,
        }

    async def _plan(
        self,
        drone: GuidedDroneSim,
        goal: GeoPoint,
        *,
        avoidance: bool = False,
    ) -> list[GeoPoint]:
        # Planning yields to the event loop. A concurrent assignment, emergency
        # return or PX4 takeover must win over a late result from the worker.
        task_id, active_route = drone.task_id, drone.route
        mode, leader, handoff = drone.flight_mode, drone.leader_id, self._in_handoff(drone)
        for attempt in range(2):
            start = (drone.lon, drone.lat, drone.alt)
            try:
                route = await asyncio.to_thread(self.planner.plan, start, goal, self.obstacles)
            except NoSafePathError as error:
                if not avoidance and not attempt:
                    self.engine.record_log(
                        "WARNING",
                        "AI 派单因安全航路取消",
                        f"{drone.id} 至目标区域不存在可审查的无障碍航路。",
                    )
                raise DispatchConflict(str(error)) from error
            self.sync_telemetry()
            if avoidance:
                self._require_avoidance(drone)
                # Formation and handoff can take ownership without replacing the route.
                if (drone.flight_mode, drone.leader_id, self._in_handoff(drone)) != (
                    mode,
                    leader,
                    handoff,
                ):
                    raise DispatchConflict("规划期间飞行状态已变化，请重新规划")
            else:
                reason = self.unavailable_reason(drone)
                if reason is not None:
                    raise DispatchConflict(reason)
            if (
                self.fleet.get_drone(drone.id) is not drone
                or drone.task_id != task_id
                or drone.route is not active_route
            ):
                raise DispatchConflict("规划期间任务或航路已变化，请重新规划")
            if avoidance or _horizontal_m(start[0], start[1], drone.lon, drone.lat) <= 25.0:
                return route
        raise DispatchConflict("重新规划期间飞行器已偏离航路起点，请重新规划")

    async def natural(self, command: str) -> dict[str, object]:
        candidates = self._candidates(tender=False)
        try:
            intent = self.engine.parse_natural_language_intent(command, candidates)
        except ValueError as error:
            raise InvalidIntent(str(error)) from error
        winner_id = str(intent["assigned_uav"])
        winner = self.fleet.get_drone(winner_id)
        if winner is None:
            raise FleetUnavailable("AI 选派的飞行器当前不可用")
        coordinates = intent["target_coordinates"]
        if not isinstance(coordinates, dict):
            raise DispatchError("AI 目标坐标格式无效")
        goal = (float(coordinates["lon"]), float(coordinates["lat"]), float(coordinates["alt"]))
        route = await self._plan(winner, goal)
        distance_km = _horizontal_m(winner.lon, winner.lat, goal[0], goal[1]) / 1000.0
        required_battery = min(
            100.0,
            MIN_RTH_RESERVE_PERCENT
            + distance_km * 2.0 * self.engine.estimated_battery_percent_per_km(winner.speed),
        )
        if winner.battery < required_battery:
            raise DispatchConflict("规划期间电量已低于任务往返航程储备，任务未派发")

        points = _coordinates(route)
        compliant, reason, clearance = self.compliance.audit_flight_plan(points, self.obstacles)
        if not compliant or clearance is None:
            self.engine.record_log(
                "WARNING",
                "AI 派单未通过空域审查",
                f"{winner_id} 的规划航路未获本地仿真空域批准：{reason}",
            )
            raise DispatchConflict(reason)

        task_id = f"AI-{uuid4().hex[:10].upper()}"
        self._assign(
            winner,
            task_id=task_id,
            name=str(intent["mission_name"]),
            sector_id=str(intent["target_sector"]),
            route=points,
            clearance=clearance,
            mode="AI_DISPATCHED",
        )
        self.engine.record_log(
            "INFO",
            "AI 安全审查与派单完成",
            f"{winner_id} 已通过适航、电量和禁飞区航路审查，执行任务 {task_id}。",
        )
        return {
            **intent,
            "task_id": task_id,
            "clearance_token": clearance,
            "planned_waypoints": points,
            "status": "SUCCESS",
        }

    def _mission_sector_id(self, lon: float, lat: float) -> str:
        centers = [
            (key, sector["center"])
            for key, sector in self.fleet.sectors.items()
            if isinstance(sector["center"], dict)
        ]
        if not centers:
            raise FleetUnavailable("没有可用空域分区")
        return min(
            centers,
            key=lambda item: _horizontal_m(lon, lat, float(item[1]["lon"]), float(item[1]["lat"])),
        )[0]

    def tender(
        self,
        *,
        task_id: str,
        task_name: str,
        target_lon: float,
        target_lat: float,
        target_alt: float,
        payload_kg: float,
    ) -> dict[str, object]:
        if task_id in self.fleet.missions:
            raise DispatchConflict("任务编号已存在，不能重复派单")
        task = {
            "id": task_id,
            "name": task_name,
            "payload_kg": payload_kg,
            "waypoints": [
                {"lon": target_lon - 0.02, "lat": target_lat - 0.015, "alt": target_alt},
                {"lon": target_lon, "lat": target_lat, "alt": target_alt},
            ],
        }
        result = self.scheduler.dispatch_tender(task, self._candidates(tender=True), self.obstacles)
        if result["status"] != "SUCCESS":
            return result
        winner = self.fleet.get_drone(str(result["winner_id"]))
        route = result.pop("awarded_waypoints", None)
        if winner is None or not isinstance(route, list):
            raise DispatchError("拍卖结果无法应用到机队")
        self._assign(
            winner,
            task_id=task_id,
            name=task_name,
            sector_id=self._mission_sector_id(target_lon, target_lat),
            route=route,
            clearance=result["clearance_token"],
            mode="DISPATCHED_CONTRACT",
        )
        return result

    @staticmethod
    def _require_avoidance(drone: GuidedDroneSim) -> None:
        if drone.external_control:
            raise DispatchConflict("PX4 遥测接管期间不能修改仿真航路")
        if drone.flight_mode.startswith("RTH_"):
            raise DispatchConflict("紧急返航航路不能被普通避障请求覆盖")

    async def avoid(self, uav_id: str) -> dict[str, object]:
        self.sync_telemetry()
        drone = self.fleet.get_drone(uav_id)
        if drone is None:
            raise AircraftNotFound(f"未找到无人机 {uav_id}")
        self._require_avoidance(drone)
        start = (drone.lon, drone.lat, drone.alt)
        destination = drone.route[-1]
        goal = (destination.lon, destination.lat, destination.alt)
        route = await self._plan(drone, goal, avoidance=True)
        try:
            drone.set_new_route([Waypoint(*point) for point in route])
        except ValueError as error:
            raise DispatchConflict(str(error)) from error
        mission = self.fleet.missions.get(drone.task_id)
        if mission is not None:
            mission["waypoints"] = _coordinates(route)
        return {
            "status": "SUCCESS",
            "uav_id": uav_id,
            "original_waypoints": _coordinates([start, goal]),
            "planned_waypoints": _coordinates(route),
        }
