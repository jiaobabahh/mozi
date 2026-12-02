import asyncio
import math
import os
import sys
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from typing import AsyncIterator
from uuid import uuid4

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from algorithms.a_star_3d import AStar3DPlanner, NoSafePathError, ObstacleCylinder
from algorithms.conflict_resolver import AirspaceConflictResolver, RA_CRITICAL
from algorithms.task_scheduler import ContractNetScheduler
from backend.ai_decision_engine import AIDecisionEngine, WindHazardZone
from backend.compliance import FlightComplianceEngine
from backend.flight_model import BATTERY_DRAIN_PERCENT_PER_SECOND, BATTERY_DRAIN_SOURCE
from backend.delivery_api import router as delivery_router, initialize_storage, checkpoint_runs, close_storage
from backend.delivery_workbench import router as workbench_router, shutdown_experiments
from backend.delivery_benchmark_api import router as benchmark_router
from backend.build_info import capture_build_info
from backend.mavlink_bridge import Px4MavlinkBridge
from backend.ugv_simulator import AirGroundCoordinator
from backend.simulator import (
    METERS_PER_DEGREE_LAT,
    METERS_PER_DEGREE_LON,
    FleetManager,
    GuidedDroneSim,
    Waypoint,
)

TICK_INTERVAL = 0.2
RUNTIME_BUILD_INFO = capture_build_info()


def _environment_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be set to a boolean value")


px4_bridge = Px4MavlinkBridge(
    connection_url=os.getenv(
        "MOZI_MAVLINK_CONNECTION_URL",
        "udpin:127.0.0.1:14550",
    ),
    enabled=_environment_flag("MOZI_PX4_ENABLED", False),
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    initialize_storage()
    checkpoint_stop = asyncio.Event()

    async def checkpoint_loop():
        while not checkpoint_stop.is_set():
            try:
                await asyncio.wait_for(checkpoint_stop.wait(), timeout=2)
            except asyncio.TimeoutError:
                await asyncio.to_thread(checkpoint_runs)

    checkpoint_task = asyncio.create_task(checkpoint_loop())
    bridge_task = asyncio.create_task(px4_bridge.run())
    try:
        yield
    finally:
        checkpoint_stop.set()
        await checkpoint_task
        await asyncio.to_thread(checkpoint_runs)
        await asyncio.to_thread(shutdown_experiments)
        close_storage()
        bridge_task.cancel()
        try:
            await bridge_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="MOZI AI 意图调度与微气象仿真服务",
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(delivery_router)
from backend.conflict_analysis_api import router as conflict_analysis_router
app.include_router(conflict_analysis_router)
app.include_router(workbench_router)
app.include_router(benchmark_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost",
        "http://127.0.0.1",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

fleet = FleetManager()
planner = AStar3DPlanner(grid_res_xy=100.0, grid_res_z=20.0)
rth_planner = AStar3DPlanner(
    grid_res_xy=150.0,
    grid_res_z=30.0,
    max_iterations=100_000,
)
conflict_resolver = AirspaceConflictResolver(
    ta_dist_m=380.0,
    ra_dist_m=130.0,
    time_horizon_s=15.0,
)
compliance_engine = FlightComplianceEngine()
scheduler = ContractNetScheduler(compliance_engine)
air_ground_coord = AirGroundCoordinator()
ai_engine = AIDecisionEngine()
wind_hazards = [
    WindHazardZone(
        id="WIND-FUTIAN-01",
        lon=114.0620,
        lat=22.5450,
        radius_m=1200.0,
        wind_speed_mps=16.5,
        direction_deg=45.0,
        name="福田强对流风切变区",
    )
]
FLEET_CERTIFICATES: dict[str, dict[str, object]] = {
    "UAV-001": {
        "uom_registration_id": "UOM-GD-2026-0091",
        "airworthiness_cert_valid": True,
        "category": "垂直起降复合翼 / 轻型",
        "payload_capacity_kg": 5.0,
    },
    "UAV-002": {
        "uom_registration_id": "UOM-GD-2026-0142",
        "airworthiness_cert_valid": True,
        "category": "复合翼 / 中型",
        "payload_capacity_kg": 12.0,
    },
    "UAV-003": {
        "uom_registration_id": "UOM-GD-2026-0588",
        "airworthiness_cert_valid": True,
        "category": "重载运输 / 大型",
        "payload_capacity_kg": 30.0,
    },
    "UAV-004": {
        "uom_registration_id": "UOM-GD-2026-0701",
        "airworthiness_cert_valid": True,
        "category": "长航时干线机",
        "payload_capacity_kg": 20.0,
    },
}
NFZ_DATABASE = [
    ObstacleCylinder(
        lon=114.0580,
        lat=22.5420,
        radius_m=380.0,
        min_alt=0.0,
        max_alt=320.0,
        name="市民中心核心低空管制柱",
    ),
    ObstacleCylinder(
        lon=114.1500,
        lat=22.5650,
        radius_m=550.0,
        min_alt=0.0,
        max_alt=450.0,
        name="梧桐山雷达基站微波净空区",
    ),
]


class TenderRequest(BaseModel):
    task_id: str = Field(min_length=3, max_length=48, pattern=r"^[A-Za-z0-9#_-]+$")
    task_name: str = Field(min_length=2, max_length=120)
    target_lon: float = Field(ge=-180, le=180)
    target_lat: float = Field(ge=-90, le=90)
    target_alt: float = Field(ge=0, le=5000)
    payload_kg: float = Field(default=2.0, ge=0, le=1000)


class AICommandRequest(BaseModel):
    command: str = Field(min_length=4, max_length=500)


@app.get("/api/health")
async def health_check() -> dict[str, str]:
    return {"status": "online", "stage": "stage_10_px4_sitl_telemetry"}


@app.get('/api/build')
async def build_info() -> dict:
    return RUNTIME_BUILD_INFO


@app.get("/api/model/config")
async def get_model_config() -> dict[str, object]:
    return {
        "battery_drain_percent_per_second": BATTERY_DRAIN_PERCENT_PER_SECOND,
        "battery_drain_source": BATTERY_DRAIN_SOURCE,
        "wind_source": "demo_assumption",
        "obstacle_source": "demo_assumption",
    }


@app.get("/api/missions")
async def get_missions() -> dict[str, dict[str, object]]:
    return fleet.get_missions()


@app.get("/api/sectors")
async def get_sectors() -> dict[str, dict[str, object]]:
    return fleet.get_sectors()


@app.get("/api/fleet/certificates")
async def get_fleet_certificates() -> dict[str, dict[str, object]]:
    return FLEET_CERTIFICATES


@app.get("/api/px4/status")
async def get_px4_status() -> dict[str, object]:
    _sync_px4_to_fleet()
    return px4_bridge.status()


def _sync_px4_to_fleet() -> set[str]:
    drone = fleet.get_drone("UAV-001")
    telemetry = px4_bridge.telemetry
    position_values = (
        telemetry.latitude,
        telemetry.longitude,
        telemetry.relative_altitude_m,
    )
    controlled = (
        drone is not None
        and px4_bridge.is_online
        and px4_bridge.has_fresh_position
        and all(value is not None for value in position_values)
    )
    if drone is None:
        return set()

    if controlled:
        if not drone.external_control:
            drone.px4_resume_flight_mode = drone.flight_mode
        drone.external_control = True
        drone.telemetry_source = "PX4_SITL"
        drone.lon = float(telemetry.longitude)
        drone.lat = float(telemetry.latitude)
        drone.alt = float(telemetry.relative_altitude_m)
        if telemetry.heading_deg is not None:
            drone.heading = telemetry.heading_deg
        elif telemetry.yaw_deg is not None:
            drone.heading = telemetry.yaw_deg
        if telemetry.ground_speed_mps is not None:
            drone.ground_speed = telemetry.ground_speed_mps
        if telemetry.battery_percent is not None:
            drone.battery = telemetry.battery_percent
            drone.px4_battery_valid = True
        else:
            drone.px4_battery_valid = False
        if all(
            value is not None
            for value in (
                telemetry.roll_deg,
                telemetry.pitch_deg,
                telemetry.yaw_deg,
            )
        ):
            drone.attitude = {
                "roll": float(telemetry.roll_deg),
                "pitch": float(telemetry.pitch_deg),
                "yaw": float(telemetry.yaw_deg),
            }
        else:
            drone.attitude = None
        drone.px4_armed = telemetry.armed
        drone.px4_satellites = telemetry.satellites
        drone.flight_mode = f"PX4_{telemetry.flight_mode}"
        return {drone.id}

    if drone.external_control:
        drone.external_control = False
        drone.telemetry_source = "KINEMATICS"
        drone.flight_mode = drone.px4_resume_flight_mode or "EN_ROUTE"
        drone.px4_resume_flight_mode = None
        drone.ground_speed = drone.speed
        drone.attitude = None
        drone.px4_armed = None
        drone.px4_satellites = None
        drone.px4_battery_valid = False
    return set()


def _dispatch_unavailable_reason(drone: GuidedDroneSim) -> str | None:
    _sync_px4_to_fleet()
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
    if (
        air_ground_coord.active_uav_id == drone.id
        and air_ground_coord.mission_state in {"APPROACHING", "TRANSFERRING", "DELIVERING"}
    ):
        return "REJECTED: 飞行器正参与空地接驳"
    return None


@app.post("/api/ai/natural-dispatch")
async def dispatch_natural_language_command(
    request: AICommandRequest,
) -> dict[str, object]:
    candidates: list[dict[str, object]] = []
    for drone in fleet.drones:
        candidate: dict[str, object] = {
            "id": drone.id,
            "lon": drone.lon,
            "lat": drone.lat,
            "heading": drone.heading,
            "speed": drone.ground_speed,
            "battery": drone.battery,
            "flight_mode": drone.flight_mode,
            "leader_id": drone.leader_id,
            "remaining_route_distance_m": _remaining_route_distance_m(drone),
            "is_available": _dispatch_unavailable_reason(drone) is None,
        }
        candidate.update(FLEET_CERTIFICATES.get(drone.id, {}))
        candidates.append(candidate)

    try:
        intent = ai_engine.parse_natural_language_intent(
            request.command,
            candidates,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    winner_id = str(intent["assigned_uav"])
    winner = fleet.get_drone(winner_id)
    if winner is None:
        raise HTTPException(status_code=503, detail="AI 选派的飞行器当前不可用")

    coordinates = intent["target_coordinates"]
    if not isinstance(coordinates, dict):
        raise HTTPException(status_code=500, detail="AI 目标坐标格式无效")
    start = (winner.lon, winner.lat, winner.alt)
    goal = (
        float(coordinates["lon"]),
        float(coordinates["lat"]),
        float(coordinates["alt"]),
    )
    try:
        planned_route = await asyncio.to_thread(
            planner.plan,
            start,
            goal,
            NFZ_DATABASE,
        )
    except NoSafePathError as error:
        ai_engine.record_log(
            "WARNING",
            "AI 派单因安全航路取消",
            f"{winner_id} 至目标区域不存在可审查的无障碍航路。",
        )
        raise HTTPException(status_code=409, detail=str(error)) from error

    unavailable_reason = _dispatch_unavailable_reason(winner)
    if unavailable_reason is not None:
        raise HTTPException(status_code=409, detail=unavailable_reason)
    if math.hypot(
        (winner.lon - start[0]) * METERS_PER_DEGREE_LON,
        (winner.lat - start[1]) * METERS_PER_DEGREE_LAT,
    ) > 25.0:
        start = (winner.lon, winner.lat, winner.alt)
        try:
            planned_route = await asyncio.to_thread(
                planner.plan,
                start,
                goal,
                NFZ_DATABASE,
            )
        except NoSafePathError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        unavailable_reason = _dispatch_unavailable_reason(winner)
        if unavailable_reason is not None:
            raise HTTPException(status_code=409, detail=unavailable_reason)
    mission_distance_km = math.hypot(
        (goal[0] - winner.lon) * METERS_PER_DEGREE_LON,
        (goal[1] - winner.lat) * METERS_PER_DEGREE_LAT,
    ) / 1000.0
    required_mission_battery = min(
        100.0,
        25.0
        + mission_distance_km
        * 2.0
        * ai_engine.estimated_battery_percent_per_km(winner.speed),
    )
    if winner.battery < required_mission_battery:
        raise HTTPException(
            status_code=409,
            detail="规划期间电量已低于任务往返航程储备，任务未派发",
        )

    route_coordinates = [
        {"lon": lon, "lat": lat, "alt": alt}
        for lon, lat, alt in planned_route
    ]
    compliant, audit_reason, clearance_token = compliance_engine.audit_flight_plan(
        route_coordinates,
        NFZ_DATABASE,
    )
    if not compliant or clearance_token is None:
        ai_engine.record_log(
            "WARNING",
            "AI 派单未通过空域审查",
            f"{winner_id} 的规划航路未获本地仿真空域批准：{audit_reason}",
        )
        raise HTTPException(status_code=409, detail=audit_reason)

    task_id = f"AI-{uuid4().hex[:10].upper()}"
    previous_mission = fleet.missions.get(winner.task_id)
    if previous_mission is not None:
        previous_mission["state"] = "QUEUEING"
    waypoints = [Waypoint(lon, lat, alt) for lon, lat, alt in planned_route]
    winner.task_id = task_id
    winner.set_new_route(waypoints)
    winner.flight_mode = "AI_DISPATCHED"
    fleet.missions[task_id] = {
        "id": task_id,
        "name": str(intent["mission_name"]),
        "assigned_uav": winner_id,
        "sector_id": str(intent["target_sector"]),
        "state": "RUNNING",
        "waypoints": route_coordinates,
        "clearance_token": clearance_token,
    }
    ai_engine.record_log(
        "INFO",
        "AI 安全审查与派单完成",
        f"{winner_id} 已通过适航、电量和禁飞区航路审查，执行任务 {task_id}。",
    )
    intent["task_id"] = task_id
    intent["clearance_token"] = clearance_token
    intent["planned_waypoints"] = route_coordinates
    intent["status"] = "SUCCESS"
    return intent


@app.get("/api/ai/logs")
async def get_ai_logs() -> dict[str, list[dict[str, str]]]:
    return {"logs": list(ai_engine.logs)}


@app.get("/api/wind-hazards")
async def get_wind_hazards() -> list[dict[str, object]]:
    return [asdict(hazard) for hazard in wind_hazards]


@app.post("/api/wind-hazards/demo-toggle")
async def toggle_demo_wind_hazard() -> dict[str, object]:
    hazard = wind_hazards[0]
    hazard.wind_speed_mps = 8.0 if hazard.wind_speed_mps > 12.0 else 16.5
    state = "安全演示风速" if hazard.wind_speed_mps <= 12.0 else "强对流威胁"
    ai_engine.record_log(
        "WARNING" if hazard.wind_speed_mps > 12.0 else "INFO",
        "微气象演示风场已切换",
        f"{hazard.name} 当前风速 {hazard.wind_speed_mps:.1f} m/s（{state}）。",
    )
    return {"status": "SUCCESS", "wind_hazards": [asdict(hazard)]}


def _remaining_route_distance_m(drone: GuidedDroneSim) -> float:
    if drone.is_forward:
        waypoints = drone.route[drone.current_wp_idx :]
    else:
        waypoints = list(reversed(drone.route[: drone.current_wp_idx + 1]))
    previous_lon, previous_lat = drone.lon, drone.lat
    distance_m = 0.0
    for waypoint in waypoints:
        distance_m += math.hypot(
            (waypoint.lon - previous_lon) * METERS_PER_DEGREE_LON,
            (waypoint.lat - previous_lat) * METERS_PER_DEGREE_LAT,
        )
        previous_lon, previous_lat = waypoint.lon, waypoint.lat
    return distance_m


async def _trigger_emergency_rth(
    drone: GuidedDroneSim,
    impact: dict[str, object],
) -> None:
    if drone.external_control:
        ai_engine.record_log(
            "WARNING",
            f"{drone.id} 的 PX4 返航建议未下发",
            "当前 MAVLink 桥仅接收遥测，不会向 PX4 发送返航或飞行控制指令。",
            dedupe_key=f"px4-read-only-rth:{drone.id}",
        )
        return
    if drone.flight_mode.startswith("RTH_"):
        return

    if drone.leader_id is not None:
        leader = fleet.get_drone(drone.leader_id)
        drone.clear_formation()
        if leader is not None and leader.flight_mode == "FORMATION_LEADER":
            leader.flight_mode = "EN_ROUTE"
    elif drone.id == "UAV-001":
        follower = fleet.get_drone("UAV-002")
        if follower is not None and follower.leader_id == drone.id:
            fleet.disband_formation()
    drone.flight_mode = "RTH_PLANNING"
    air_ground_coord.abort_for_emergency(
        {item.id: item for item in fleet.drones},
        drone.id,
    )

    start = (drone.lon, drone.lat, drone.alt)
    home = drone.home_waypoint
    try:
        safe_route = await asyncio.to_thread(
            rth_planner.plan,
            start,
            (home.lon, home.lat, home.alt),
            NFZ_DATABASE,
        )
    except NoSafePathError as error:
        safe_route = []
        route_error = str(error)
    else:
        route_error = ""

    if not route_error and len(safe_route) < 2:
        route_error = "A* 未返回足够的返航航点"
    if safe_route and not rth_planner.route_is_safe(safe_route, NFZ_DATABASE):
        route_error = "A* 航路未通过线段级禁飞区复核"
    if safe_route and not route_error:
        route_coordinates = [
            {"lon": lon, "lat": lat, "alt": alt}
            for lon, lat, alt in safe_route
        ]
        compliant, audit_reason, _ = compliance_engine.audit_flight_plan(
            route_coordinates,
            NFZ_DATABASE,
        )
        if not compliant:
            route_error = audit_reason

    if route_error:
        drone.flight_mode = "RTH_HOLD"
        drone.speed = 0.0
        drone.ground_speed = 0.0
        ai_engine.record_log(
            "EMERGENCY",
            f"{drone.id} 无法生成安全返航航路",
            f"{impact.get('warning')}；返航规划失败，飞行器已进入原地等待：{route_error}",
            dedupe_key=f"rth-route-failed:{drone.id}",
        )
        mission = fleet.missions.get(drone.task_id)
        if mission is not None:
            mission["state"] = "QUEUEING"
            mission["waypoints"] = [
                {"lon": waypoint.lon, "lat": waypoint.lat, "alt": waypoint.alt}
                for waypoint in drone.route
            ]
        return

    waypoints = [Waypoint(lon, lat, alt) for lon, lat, alt in safe_route]
    if not drone.trigger_rth(waypoints):
        return
    mission = fleet.missions.get(drone.task_id)
    if mission is not None:
        mission["state"] = "QUEUEING"
        mission["waypoints"] = [
            {"lon": waypoint.lon, "lat": waypoint.lat, "alt": waypoint.alt}
            for waypoint in drone.route
        ]
    ai_engine.record_log(
        "EMERGENCY",
        f"{drone.id} 触发 AI 强制返航 (RTH)",
        f"{impact.get('warning')}；原任务已挂起，返航航路已通过本地禁飞区审查。",
        dedupe_key=f"rth-triggered:{drone.id}",
    )


@app.post("/api/air-ground/trigger")
async def trigger_air_ground_mission() -> dict[str, str]:
    drones = {drone.id: drone for drone in fleet.drones}
    try:
        return air_ground_coord.trigger_joint_delivery(
            drones,
            uav_id="UAV-002",
            ugv_id="UGV-01",
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.get("/api/air-ground/status")
async def get_air_ground_status() -> dict[str, object]:
    return air_ground_coord.get_state()


def _mission_sector_id(lon: float, lat: float) -> str:
    closest_sector: str | None = None
    closest_distance = float("inf")
    for sector_id, sector in fleet.sectors.items():
        center = sector["center"]
        if not isinstance(center, dict):
            continue
        distance = math.hypot(
            (lon - float(center["lon"])) * 102600.0,
            (lat - float(center["lat"])) * 111000.0,
        )
        if distance < closest_distance:
            closest_sector = sector_id
            closest_distance = distance
    if closest_sector is None:
        raise HTTPException(status_code=503, detail="没有可用空域分区")
    return closest_sector


def _active_task_load_penalty(drone: GuidedDroneSim) -> float:
    mission = fleet.missions.get(drone.task_id)
    if mission is None or mission.get("state") != "RUNNING":
        return 0.0

    route = drone.route
    next_index = min(drone.current_wp_idx, len(route) - 1)
    previous = (drone.lon, drone.lat)
    remaining_distance_m = 0.0
    for waypoint in route[next_index:]:
        remaining_distance_m += math.hypot(
            (waypoint.lon - previous[0]) * METERS_PER_DEGREE_LON,
            (waypoint.lat - previous[1]) * METERS_PER_DEGREE_LAT,
        )
        previous = (waypoint.lon, waypoint.lat)
    return min(30.0, remaining_distance_m / 1000.0 * 1.2)


@app.post("/api/dispatch/tender-task")
async def tender_and_dispatch(request: TenderRequest) -> dict[str, object]:
    if request.task_id in fleet.missions:
        raise HTTPException(status_code=409, detail="任务编号已存在，不能重复派单")

    task_origin = {
        "lon": request.target_lon - 0.02,
        "lat": request.target_lat - 0.015,
        "alt": request.target_alt,
    }
    task_destination = {
        "lon": request.target_lon,
        "lat": request.target_lat,
        "alt": request.target_alt,
    }
    task = {
        "id": request.task_id,
        "name": request.task_name,
        "payload_kg": request.payload_kg,
        "waypoints": [task_origin, task_destination],
    }
    candidates = []
    for drone in fleet.drones:
        unavailable_reason = _dispatch_unavailable_reason(drone)
        candidate: dict[str, object] = {
            "id": drone.id,
            "task_id": drone.task_id,
            "lon": drone.lon,
            "lat": drone.lat,
            "alt": drone.alt,
            "heading": drone.heading,
            "speed": drone.speed,
            "battery": drone.battery,
            "task_load_penalty": _active_task_load_penalty(drone),
            "is_available": unavailable_reason is None,
            "availability_reason": unavailable_reason,
        }
        candidate.update(FLEET_CERTIFICATES.get(drone.id, {}))
        candidates.append(candidate)

    result = scheduler.dispatch_tender(task, candidates, NFZ_DATABASE)
    if result["status"] != "SUCCESS":
        return result

    winner_id = str(result["winner_id"])
    winner = fleet.get_drone(winner_id)
    awarded_waypoints = result.get("awarded_waypoints")
    if winner is None or not isinstance(awarded_waypoints, list):
        raise HTTPException(status_code=500, detail="拍卖结果无法应用到机队")
    sector_id = _mission_sector_id(request.target_lon, request.target_lat)

    previous_mission = fleet.missions.get(winner.task_id)
    if previous_mission is not None:
        previous_mission["state"] = "QUEUEING"
    winner.task_id = request.task_id
    winner.set_new_route(
        [
            Waypoint(
                float(point["lon"]),
                float(point["lat"]),
                float(point["alt"]),
            )
            for point in awarded_waypoints
        ]
    )
    winner.flight_mode = "DISPATCHED_CONTRACT"
    fleet.missions[request.task_id] = {
        "id": request.task_id,
        "name": request.task_name,
        "assigned_uav": winner_id,
        "sector_id": sector_id,
        "state": "RUNNING",
        "waypoints": [
            {
                "lon": waypoint.lon,
                "lat": waypoint.lat,
                "alt": waypoint.alt,
            }
            for waypoint in winner.route
        ],
        "clearance_token": result["clearance_token"],
    }
    result.pop("awarded_waypoints", None)
    return result


def _current_fleet_telemetry() -> list[dict[str, object]]:
    _sync_px4_to_fleet()
    return [
        {
            "id": drone.id,
            "lon": drone.lon,
            "lat": drone.lat,
            "alt": drone.alt,
            "heading": drone.heading,
            "speed": drone.speed,
        }
        for drone in fleet.drones
    ]


@app.get("/api/tcas/conflicts")
async def get_conflicts() -> list[dict[str, object]]:
    return conflict_resolver.detect_all(_current_fleet_telemetry())


@app.post("/api/tcas/simulate-headon")
async def simulate_headon() -> dict[str, str]:
    _sync_px4_to_fleet()
    if any(drone.external_control for drone in fleet.drones):
        raise HTTPException(status_code=409, detail="PX4 遥测接管期间不能注入仿真冲突场景")
    if any(drone.flight_mode.startswith("RTH_") for drone in fleet.drones):
        raise HTTPException(status_code=409, detail="紧急返航期间不能注入对头冲突场景")
    fleet.trigger_headon_conflict()
    return {"status": "SUCCESS", "scenario": "HEADON_INJECTED"}


@app.post("/api/tcas/resolve-auto")
async def resolve_conflicts_auto() -> dict[str, object]:
    _sync_px4_to_fleet()
    conflicts = conflict_resolver.detect_all(_current_fleet_telemetry())
    resolved_pairs = []
    reserved_uavs: set[str] = set()
    for conflict in sorted(
        conflicts,
        key=lambda item: (
            item["severity"] != RA_CRITICAL,
            item["tcpa_seconds"],
        ),
    ):
        if conflict["severity"] != RA_CRITICAL:
            continue
        uav_a = str(conflict["uav_a"])
        uav_b = str(conflict["uav_b"])
        if uav_a in reserved_uavs or uav_b in reserved_uavs:
            continue
        drone_a = fleet.get_drone(uav_a)
        drone_b = fleet.get_drone(uav_b)
        if drone_a is None or drone_b is None:
            continue
        if drone_a.external_control or drone_b.external_control:
            continue
        if drone_a.flight_mode.startswith("RTH_") or drone_b.flight_mode.startswith("RTH_"):
            continue
        drone_a.apply_resolution(str(conflict["suggested_action_a"]))
        drone_b.apply_resolution(str(conflict["suggested_action_b"]))
        reserved_uavs.update((uav_a, uav_b))
        resolved_pairs.append(
            {"uav_a": drone_a.id, "uav_b": drone_b.id, "severity": conflict["severity"]}
        )
    return {
        "status": "SUCCESS",
        "resolved_pairs": resolved_pairs,
        "resolved_count": len(resolved_pairs),
    }


@app.post("/api/formation/toggle")
async def toggle_formation() -> dict[str, str]:
    _sync_px4_to_fleet()
    leader = fleet.get_drone("UAV-001")
    follower = fleet.get_drone("UAV-002")
    if follower is None:
        raise HTTPException(status_code=503, detail="编队从机 UAV-002 不可用")
    if leader is None:
        raise HTTPException(status_code=503, detail="编队长机 UAV-001 不可用")
    if leader.external_control and follower.leader_id is None:
        raise HTTPException(status_code=409, detail="PX4 遥测接管期间不能将 UAV-001 编入仿真编队")
    if leader.flight_mode.startswith("RTH_") or follower.flight_mode.startswith("RTH_"):
        raise HTTPException(status_code=409, detail="紧急返航期间不能调整双机编队")
    if follower.leader_id is not None:
        fleet.disband_formation()
        return {"status": "SUCCESS", "formation": "DISBANDED"}
    fleet.activate_formation()
    return {"status": "SUCCESS", "formation": "ACTIVE"}


@app.get("/api/obstacles")
async def get_obstacles() -> list[dict[str, object]]:
    return [
        {
            "id": f"OBS-{index:03d}",
            "name": obstacle.name,
            "lon": obstacle.lon,
            "lat": obstacle.lat,
            "radius": obstacle.radius_m,
            "min_alt": obstacle.min_alt,
            "max_alt": obstacle.max_alt,
        }
        for index, obstacle in enumerate(NFZ_DATABASE, start=1)
    ]


@app.post("/api/plan-avoidance/{uav_id}")
async def trigger_avoidance(uav_id: str) -> dict[str, object]:
    _sync_px4_to_fleet()
    target_drone = next((drone for drone in fleet.drones if drone.id == uav_id), None)
    if target_drone is None:
        raise HTTPException(status_code=404, detail=f"未找到无人机 {uav_id}")
    if target_drone.external_control:
        raise HTTPException(status_code=409, detail="PX4 遥测接管期间不能修改仿真航路")
    if target_drone.flight_mode.startswith("RTH_"):
        raise HTTPException(status_code=409, detail="紧急返航航路不能被普通避障请求覆盖")

    start = (target_drone.lon, target_drone.lat, target_drone.alt)
    final_waypoint = target_drone.route[-1]
    goal = (final_waypoint.lon, final_waypoint.lat, final_waypoint.alt)
    original_route = [
        {"lon": start[0], "lat": start[1], "alt": start[2]},
        {"lon": goal[0], "lat": goal[1], "alt": goal[2]},
    ]
    try:
        safe_route = await asyncio.to_thread(planner.plan, start, goal, NFZ_DATABASE)
    except NoSafePathError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

    new_waypoints = [Waypoint(lon, lat, alt) for lon, lat, alt in safe_route]
    target_drone.set_new_route(new_waypoints)
    mission = fleet.get_missions().get(target_drone.task_id)
    if mission is not None:
        mission["waypoints"] = [vars(waypoint) for waypoint in new_waypoints]

    return {
        "status": "SUCCESS",
        "uav_id": uav_id,
        "original_waypoints": original_route,
        "planned_waypoints": [
            {"lon": lon, "lat": lat, "alt": alt} for lon, lat, alt in safe_route
        ],
    }


_telemetry_lock = asyncio.Lock()
_latest_telemetry_payload: dict[str, object] | None = None
_latest_telemetry_at = 0.0
_latest_telemetry_fleet: FleetManager | None = None


async def _telemetry_payload() -> dict[str, object]:
    """Advance the shared simulator at most once per tick for all viewers."""
    global _latest_telemetry_payload, _latest_telemetry_at, _latest_telemetry_fleet
    async with _telemetry_lock:
        if (_latest_telemetry_payload is not None
                and _latest_telemetry_fleet is fleet
                and perf_counter() - _latest_telemetry_at < TICK_INTERVAL):
            return _latest_telemetry_payload
        drones = {drone.id: drone for drone in fleet.drones}
        externally_controlled = _sync_px4_to_fleet()
        for drone in drones.values():
            if drone.id in externally_controlled:
                continue
            if drone.flight_mode in {"RTH_LANDED", "RTH_HOLD"}:
                continue
            if drone.speed <= 0:
                ai_engine.record_log(
                    "WARNING",
                    f"{drone.id} 已暂停风场动力学评估",
                    "当前运动学速度为零，系统保留机体状态并跳过仅适用于飞行中的风场计算。",
                    dedupe_key=f"wind-evaluation-paused:{drone.id}",
                )
                continue
            home_distance_m = math.hypot(
                (drone.home_waypoint.lon - drone.lon) * METERS_PER_DEGREE_LON,
                (drone.home_waypoint.lat - drone.lat) * METERS_PER_DEGREE_LAT,
            )
            impact = ai_engine.evaluate_wind_impact(
                {
                    "id": drone.id,
                    "lon": drone.lon,
                    "lat": drone.lat,
                    "heading": drone.heading,
                    "battery": drone.battery,
                    "speed": drone.speed,
                    "drain_multiplier": drone.current_drain_multiplier,
                    "remaining_route_distance_m": _remaining_route_distance_m(drone),
                    "rth_distance_m": home_distance_m,
                },
                wind_hazards,
            )
            drone.current_drain_multiplier = float(impact["drain_multiplier"])
            drone.current_headwind = float(impact["headwind"])
            if (
                impact["decision"] == "FORCE_RTH"
                and not drone.flight_mode.startswith("RTH_")
            ):
                await _trigger_emergency_rth(drone, impact)

        frame = fleet.get_telemetry_frame(
            TICK_INTERVAL,
            externally_controlled_uav_ids=externally_controlled,
        )
        air_ground_coord.update_handshake(drones, TICK_INTERVAL)
        for item in frame:
            drone = drones[item["id"]]
            item.update(
                {
                    "lon": round(drone.lon, 6),
                    "lat": round(drone.lat, 6),
                    "alt": round(drone.alt, 1),
                    "heading": round(drone.heading, 1),
                    "speed": round(
                        12.0
                        if drone.flight_mode == "DESCENT_TO_VERTIPORT"
                        else 0.0
                        if drone.flight_mode == "HOVER_TRANSFER"
                        else drone.ground_speed,
                        1,
                    ),
                    "flight_mode": drone.flight_mode,
                    "telemetry_source": drone.telemetry_source,
                    "attitude": drone.attitude,
                    "px4_armed": drone.px4_armed,
                    "px4_satellites": drone.px4_satellites,
                    "px4_battery_valid": drone.px4_battery_valid,
                }
            )
            certificate = FLEET_CERTIFICATES.get(item["id"], {})
            item["uom_id"] = str(
                certificate.get("uom_registration_id", "UNREGISTERED")
            )
        conflicts = conflict_resolver.detect_all(frame)
        air_ground_state = air_ground_coord.get_state()
        payload = (
            {
                "fleet": frame,
                "conflicts": conflicts,
                "wind_hazards": [asdict(hazard) for hazard in wind_hazards],
                "ai_latest_log": ai_engine.logs[0] if ai_engine.logs else None,
                "ugvs": air_ground_state["ugvs"],
                "air_ground_handshake": {
                    "mission_state": air_ground_state["mission_state"],
                    "transfer_progress": air_ground_state["transfer_progress"],
                    "vertiport": air_ground_state["vertiport"],
                    "active_uav": air_ground_state["active_uav"],
                    "active_ugv": air_ground_state["active_ugv"],
                },
                "px4_status": px4_bridge.status(),
            }
        )
        _latest_telemetry_payload = payload
        _latest_telemetry_at = perf_counter()
        _latest_telemetry_fleet = fleet
        return payload


@app.websocket("/ws/telemetry")
async def websocket_telemetry(websocket: WebSocket) -> None:
    await websocket.accept()
    next_tick = perf_counter()

    try:
        while True:
            await websocket.send_json(await _telemetry_payload())
            next_tick += TICK_INTERVAL
            await asyncio.sleep(max(0.0, next_tick - perf_counter()))
    except WebSocketDisconnect:
        return
