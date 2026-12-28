"""Validated run inputs. Building a run never opens storage or registers a clock."""

import json
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from algorithms.city_delivery import CITIES
from backend.delivery_recording import DeliveryRecording
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument


class DeliveryRequest(BaseModel):
    city_id: str = 'shenzhen'
    lon: float | None = Field(default=None, ge=73, le=135, allow_inf_nan=False)
    lat: float | None = Field(default=None, ge=18, le=54, allow_inf_nan=False)
    seed: int = Field(default=42, ge=0, le=2147483647)
    order_count: int = Field(default=12, ge=1, le=30)


class RunRequest(DeliveryRequest):
    order_count: int = Field(default=6, ge=0, le=30)
    deadline_minutes: float = Field(default=60, ge=1, le=1440, allow_inf_nan=False)
    strategy: Literal['shortest', 'nearest', 'distance_eta'] = 'shortest'
    distance_tolerance: float = Field(default=0.05, ge=0, le=1, allow_inf_nan=False)
    request_id: str = Field(min_length=1, max_length=100)
    scenario_id: str | None = None
    dispatch_mode: Literal['reserved', 'rolling'] = 'reserved'
    release_schedule: list[dict] | None = None
    recovery_enabled: bool = Field(default=False, strict=True)
    max_reassignments: int = Field(default=2, ge=1, le=3, strict=True)


class OrderRequest(BaseModel):
    priority: int = Field(default=0, ge=0, le=2, strict=True)
    template_id: str | None = Field(default=None, min_length=1, max_length=64)
    pickup: tuple[float, float]
    dropoff: tuple[float, float]
    payload_kg: float = Field(gt=0, le=100, allow_inf_nan=False)
    deadline_minutes: float = Field(default=60, ge=1, le=1440, allow_inf_nan=False)
    request_id: str = Field(min_length=1, max_length=100)
    order_id: str | None = Field(default=None, min_length=1, max_length=64)
    release_at: float | None = Field(default=None, ge=0, le=100000000, allow_inf_nan=False)
    deadline_at: float | None = Field(default=None, ge=0, le=100086400, allow_inf_nan=False)


class ControlRequest(BaseModel):
    action: Literal['start', 'pause', 'resume', 'stop', 'speed']
    speed: float | None = Field(default=None, ge=1, le=120, allow_inf_nan=False)


class AirwayRequest(BaseModel):
    edge_id: str = Field(pattern=r'^E[0-9]{3,6}$')
    closed: bool = Field(strict=True)
    revision: int = Field(ge=0,strict=True)
    request_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,100}$')


class ZoneRequest(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    x: float = Field(default=0, ge=-10000, le=10000, allow_inf_nan=False)
    y: float = Field(default=0, ge=-10000, le=10000, allow_inf_nan=False)
    half: float = Field(default=100, ge=10, le=2000, allow_inf_nan=False)
    remove: bool = False


class FaultRequest(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    kind: Literal['DRONE_FAILURE', 'ROUTE_UNREACHABLE']
    at: float = Field(ge=0, le=100000000, allow_inf_nan=False)
    order_id: str | None = Field(default=None, min_length=1, max_length=100)
    drone_id: str | None = Field(default=None, min_length=1, max_length=100)


class SceneConfig(BaseModel):
    lon: float = Field(ge=73, le=135, allow_inf_nan=False)
    lat: float = Field(ge=18, le=54, allow_inf_nan=False)
    seed: int = Field(ge=0, le=2147483647)
    city_name: str = Field(max_length=100)
    method: Literal['shortest', 'nearest']


class OrderAction(BaseModel):
    kind: Literal['order']
    time: float = Field(ge=0, le=100000000, allow_inf_nan=False)
    pickup: tuple[float, float]
    dropoff: tuple[float, float]
    payload_kg: float = Field(gt=0, le=100, allow_inf_nan=False)
    deadline_seconds: float = Field(ge=60, le=86400, allow_inf_nan=False)
    order_id: str | None = None


class ZoneAction(ZoneRequest):
    kind: Literal['zone', 'remove_zone']
    time: float = Field(ge=0, le=100000000, allow_inf_nan=False)


class SceneImport(BaseModel):
    schema_version: Literal[1]
    algorithm_version: Literal['delivery-runtime-v1']
    config: SceneConfig
    time: float = Field(ge=0, le=100000000, allow_inf_nan=False)
    actions: list[OrderAction | ZoneAction] = Field(max_length=400)


class ScenarioRunImport(SceneImport):
    schema_version: Literal[2]
    algorithm_version: Literal['delivery-runtime-scenario-v1']
    scenario: ScenarioDocument


class PolicySceneConfig(SceneConfig):
    method: Literal['distance_eta']
    distance_tolerance: float = Field(ge=0, le=1, allow_inf_nan=False)


class PolicyRunImport(SceneImport):
    schema_version: Literal[3]
    algorithm_version: Literal['delivery-runtime-policy-v2']
    config: PolicySceneConfig
    scenario: ScenarioDocument | None = None


class FaultRunImport(BaseModel):
    schema_version: Literal[4]
    algorithm_version: Literal['delivery-runtime-faults-v1']
    checkpoint: dict


class RollingRunImport(BaseModel):
    schema_version: Literal[5]
    algorithm_version: Literal['delivery-runtime-rolling-v1']
    checkpoint: dict


class RecoveryRunImport(BaseModel):
    schema_version: Literal[6]
    algorithm_version: Literal['delivery-runtime-recovery-v1']
    checkpoint: dict


class ImportRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=100)
    scene: (
        SceneImport
        | ScenarioRunImport
        | PolicyRunImport
        | FaultRunImport
        | RollingRunImport
        | RecoveryRunImport
    )


def creation_content(content: dict) -> dict:
    """Canonicalize both newly submitted and previously persisted request keys.

    Disabled policies didn't have settings in old archives. Ignore their defaults
    on both sides of the comparison, without changing the stored JSON.
    """
    item = content.copy()
    if not item.get('recovery_enabled'):
        item.pop('recovery_enabled', None)
        item.pop('max_reassignments', None)
    if item.get('strategy') != 'distance_eta':
        item.pop('distance_tolerance', None)
    if item.get('scenario_id') is None:
        item.pop('scenario_id', None)
    if item.get('dispatch_mode') == 'reserved':
        item.pop('dispatch_mode')
    if item.get('release_schedule') is None:
        item.pop('release_schedule', None)
    return item


def scene_content(content: dict) -> dict:
    """The earliest order events omitted the optional order identifier."""
    if 'actions' not in content:
        return content
    actions = []
    for item in content['actions']:
        action = item.copy()
        if action.get('order_id') is None:
            action.pop('order_id', None)
        actions.append(action)
    return {**content, 'actions': actions}


def build_run(request: RunRequest, document: dict | None = None) -> DeliveryRun:
    settings = dict(
        method=request.strategy,
        distance_tolerance=request.distance_tolerance,
        dispatch_mode=request.dispatch_mode,
        recovery_enabled=request.recovery_enabled,
        max_reassignments=request.max_reassignments,
    )
    if document is not None:
        doc = ScenarioDocument.model_validate(document)
        return DeliveryRun(
            doc.center.lon,
            doc.center.lat,
            doc.seed,
            0,
            doc.city_name,
            scenario=doc.model_dump(mode='json'),
            release_schedule=request.release_schedule,
            **settings,
        )
    city = next((c for c in CITIES if c['id'] == request.city_id), None)
    if (request.lon is None) != (request.lat is None) or (request.lon is None and city is None):
        raise ValueError('请选择城市，或同时提供有效经纬度')
    if request.release_schedule is not None:
        raise ValueError('自定义释放计划须指定已保存场景和滚动模式')
    if request.lon is None:
        lon, lat, name = city['lon'], city['lat'], city['name']
    else:
        lon, lat, name = request.lon, request.lat, '自定义城市'
    return DeliveryRun(
        lon, lat, request.seed, request.order_count, name, request.deadline_minutes * 60, **settings
    )


def import_run(request: ImportRequest) -> DeliveryRun:
    if isinstance(request.scene, (FaultRunImport, RollingRunImport, RecoveryRunImport)):
        return _import_checkpoint(request.scene.checkpoint)
    return _replay_actions(request.scene)


def _import_checkpoint(record: dict) -> DeliveryRun:
    try:
        if len(json.dumps(record, allow_nan=False).encode()) > 2_000_000:
            raise ValueError('故障场景文件过大')
        run = DeliveryRun.from_record(record, recover=True)
        if run.rolling and 'sync' in run.rolling:
            raise ValueError('外部检查点不能附带本机业务同步记录')
        if run.dispatch_snapshot:
            raise ValueError('调度快照只支持按原始航线导入，不能使用故障检查点')
        if run.state not in ('READY', 'RUNNING', 'PAUSED', 'STOPPED') or not 0 <= run.elapsed <= 100000000:
            raise ValueError('运行状态或时间无效')
        if run.end_reason not in (None, 'COMPLETED', 'MANUAL') or (
            run.state != 'STOPPED' and run.end_reason is not None
        ):
            raise ValueError('结束原因与状态不一致')
        if not 1 <= run.speed <= 120 or len(run.orders) > 200 or len(run.faults) > 100:
            raise ValueError('运行参数超出限制')
        if len({f['id'] for f in run.faults}) != len(run.faults):
            raise ValueError('故障编号重复')
        for fault in run.faults:
            FaultRequest.model_validate(fault)
            if fault['status'] not in ('PENDING', 'TRIGGERED', 'SKIPPED'):
                raise ValueError('故障状态无效')
        run.snapshot()  # Validate required checkpoint fields before registration.

    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as error:
        raise ValueError(f'故障场景检查失败：{error}') from error
    run.id = uuid4().hex
    run.created_at = datetime.now(timezone.utc).isoformat()
    run.saved_at = None
    run.recording = DeliveryRecording(run.elapsed, origin='imported_checkpoint')
    run._event('IMPORTED', '故障场景已按精确检查点导入；保留故障标识、任务结果与仿真时间')
    run.recording.capture(run)

    return run


def _replay_actions(scene: SceneImport) -> DeliveryRun:
    config = scene.config
    document = getattr(scene, 'scenario', None)
    scenario = document.model_dump(mode='json') if document is not None else None
    frozen = document is not None and document.dispatch_snapshot
    if frozen and scene.actions:
        raise ValueError('调度快照不能附加场景操作')
    run = DeliveryRun(
        config.lon,
        config.lat,
        config.seed,
        0,
        config.city_name,
        method=config.method,
        scenario=scenario,
        include_scenario_orders=frozen,
        distance_tolerance=getattr(config, 'distance_tolerance', 0.05),
    )
    previous = 0
    for action in scene.actions:
        if action.time < previous or action.time > scene.time:
            raise ValueError('场景事件必须按时间排列，且不超过保存时刻')
        run.elapsed = action.time
        previous = action.time
        if isinstance(action, OrderAction):
            run.add_order(
                action.pickup,
                action.dropoff,
                action.payload_kg,
                action.deadline_seconds,
                order_id=action.order_id,
            )
        else:
            run.change_zone(action.id, action.x, action.y, action.half, action.kind == 'remove_zone')
    run.elapsed = scene.time
    run.state = 'PAUSED'
    run.anchor = run.clock()
    run.sync()
    run._event('IMPORTED', '调度快照已恢复到保存时刻，当前暂停' if frozen else
               '场景已重新计算并恢复到保存时刻；当前暂停，需手动继续')
    run.recording = DeliveryRecording(run.elapsed, origin='imported_scene')
    run.recording.capture(run)

    return run
