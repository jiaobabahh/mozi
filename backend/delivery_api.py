"""Comparison plans and isolated server-owned delivery runs."""
import time
import asyncio
import os
import sqlite3
import logging
import json
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock, Event
from typing import Literal
from fastapi import APIRouter, HTTPException, Query, Request
from starlette.requests import ClientDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from algorithms.city_delivery import CITIES, simulate
from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
from backend.experiment_export import build_export, ExportBusy, ExportNotFound, HistoryExportLimit, ExportCancelled
from backend.delivery_scenarios import ScenarioDocument

router = APIRouter(prefix='/api/delivery', tags=['delivery-simulation'])


class DeliveryRequest(BaseModel):
    city_id: str = 'shenzhen'
    lon: float | None = Field(default=None, ge=73, le=135, allow_inf_nan=False)
    lat: float | None = Field(default=None, ge=18, le=54, allow_inf_nan=False)
    seed: int = Field(default=42, ge=0, le=2147483647)
    order_count: int = Field(default=12, ge=1, le=30)


@router.get('/cities')
def cities():
    return {'cities': CITIES, 'source': 'demo_city_centers'}


@router.post('/plan')
def plan(request: DeliveryRequest):
    if (request.lon is None) != (request.lat is None):
        raise HTTPException(status_code=422, detail='自定义城市必须同时提供经度和纬度')
    city = next((city for city in CITIES if city['id'] == request.city_id), None)
    if request.lon is None and city is None:
        raise HTTPException(status_code=422, detail='请选择示例城市，或提供自定义城市中心坐标')
    lon, lat = (request.lon, request.lat) if request.lon is not None else (city['lon'], city['lat'])
    result = simulate(lon, lat, request.seed, request.order_count)
    result['city_name'] = '自定义城市' if request.lon is not None else city['name']
    return result


class RunRequest(DeliveryRequest):
    order_count: int = Field(default=6, ge=0, le=30)
    deadline_minutes: float = Field(default=60, ge=1, le=1440, allow_inf_nan=False)
    strategy: Literal['shortest', 'nearest', 'distance_eta'] = 'shortest'
    distance_tolerance: float = Field(default=.05, ge=0, le=1, allow_inf_nan=False)
    request_id: str = Field(min_length=1, max_length=100)
    scenario_id: str | None = None
    dispatch_mode: Literal['reserved', 'rolling'] = 'reserved'
    release_schedule: list[dict] | None = None
    recovery_enabled: bool = Field(default=False, strict=True)
    max_reassignments: int = Field(default=2, ge=1, le=3, strict=True)


class OrderRequest(BaseModel):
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
    scene: SceneImport | ScenarioRunImport | PolicyRunImport | FaultRunImport | RollingRunImport | RecoveryRunImport


# A single worker owns active clocks; exact checkpoints and request keys live in SQLite.
runs: dict[str, DeliveryRun] = {}
creation_keys: dict[str, tuple[str, dict]] = {}
registry_lock = RLock()
store: DeliveryStore | None = None
logger = logging.getLogger(__name__)


def initialize_storage(path=None):
    global store
    with registry_lock:
        if store is not None:
            return store
        location = path or os.getenv('MOZI_DELIVERY_DB') or Path(__file__).resolve().parents[1] / 'data' / 'delivery.sqlite3'
        database = DeliveryStore(location)
        try:
            restored = []
            for record in database.unfinished():
                run = DeliveryRun.from_record(record, recover=True)
                # Recovery only changes RUNNING -> PAUSED. Preserve untouched
                # READY/PAUSED archive bytes and saved_at across a restart.
                if record['state'] == 'RUNNING':
                    database.save(run)
                restored.append(run)
        except Exception:
            database.close()
            raise
        runs.clear()
        creation_keys.clear()
        runs.update((run.id, run) for run in restored)
        store = database
        return database


def close_storage():
    global store
    with registry_lock:
        if store is not None:
            store.close()
            store = None
        runs.clear()
        creation_keys.clear()


def persisted_response(run, action=None, include_plan=True, error_status=422, revision=None):
    """Confirm only committed changes; roll back in-memory mutations on storage failure."""
    database = initialize_storage()
    with run.lock:
        before, anchor = run.to_record(), run.anchor
        try:
            if action:
                action()
            result = run.snapshot(include_plan=include_plan if revision is None else revision != run.revision)
            database.save(run)
        except (ValueError, sqlite3.Error, OSError) as error:
            restored = DeliveryRun.from_record(before, clock=run.clock)
            restored.anchor = anchor
            run.__dict__.update({key: value for key, value in restored.__dict__.items() if key != 'lock'})
            if isinstance(error, ValueError):
                raise HTTPException(status_code=error_status, detail=str(error)) from error
            logger.exception('Delivery checkpoint could not be committed')
            raise HTTPException(status_code=503, detail='运行未能保存，本次操作未确认成功；请检查磁盘空间后刷新状态') from error
        result['persistence'] = {'saved_at': run.saved_at, 'recovered_at': run.recovered_at}
        return result


def checkpoint_runs():
    with registry_lock:
        active = [run for run in runs.values() if run.state == 'RUNNING']
    for run in active:
        try:
            persisted_response(run, include_plan=False)
        except HTTPException:
            logger.exception('Automatic delivery checkpoint failed for %s', run.id)


def check_capacity():
    # Completed runs remain available on disk and do not use the active-run quota.
    if sum(run.state != 'STOPPED' for run in runs.values()) >= 32:
        raise HTTPException(status_code=409, detail='已有 32 个未结束的运行，请在历史运行中结束不用的实例')


def register_run(run, key, content):
    database = initialize_storage()
    with run.lock:
        result = run.snapshot()
        try:
            database.save(run, key, content)
        except (sqlite3.Error, OSError) as error:
            logger.exception('Delivery run could not be created on disk')
            raise HTTPException(status_code=503, detail='创建失败：无法保存运行，请检查磁盘空间后重试') from error
        runs[run.id] = run
        creation_keys[key] = (run.id, content)
        result['persistence'] = {'saved_at': run.saved_at, 'recovered_at': run.recovered_at}
        return result


def get_run(run_id):
    with registry_lock:
        database = initialize_storage()
        run = runs.get(run_id)
        if run is None:
            record = database.get(run_id)
            if record is not None:
                run = DeliveryRun.from_record(record)
                runs[run_id] = run
    if run is None:
        raise HTTPException(status_code=404, detail='运行实例不存在，请从历史运行选择，或创建新实例')
    return run


@router.get('/runs')
def list_runs():
    return {'runs': initialize_storage().list_runs()}


def require_history(value):
    if value is None:
        raise HTTPException(status_code=404, detail='历史实验不存在')
    return value


@router.get('/history')
def history_list(limit: int = Query(default=20, ge=1, le=100), offset: int = Query(default=0, ge=0)):
    return initialize_storage().history_list(limit, offset)


@router.get('/history/{run_id}')
def history_detail(run_id: str):
    return require_history(initialize_storage().history_detail(run_id))


@router.get('/history/{run_id}/frames')
def history_frames(run_id: str, after_seq: int = Query(default=0, ge=0), limit: int = Query(default=200, ge=1, le=1000)):
    return require_history(initialize_storage().history_frames(run_id, after_seq, limit))


@router.get('/history/{run_id}/events')
def history_events(run_id: str, after_id: int = Query(default=0, ge=0), limit: int = Query(default=200, ge=1, le=1000)):
    return require_history(initialize_storage().history_events(run_id, after_id, limit))


class HistoryExportResponse(StreamingResponse):
    def __init__(self, artifact, **options):
        self.artifact = artifact
        super().__init__(artifact.chunks(), **options)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.artifact.close()


@router.get('/history/{run_id}/export')
async def export_history(run_id: str, request: Request, format: Literal['json', 'zip'] = Query(default='zip')):
    cancelled = Event()
    work = asyncio.create_task(asyncio.to_thread(build_export, initialize_storage(), run_id, format, cancelled=cancelled))
    try:
        while not work.done():
            if await request.is_disconnected():
                cancelled.set()
                try:
                    orphan = await asyncio.shield(work)
                    orphan.close()
                except Exception:
                    # build_export closes its own file on every build error.
                    pass
                raise ClientDisconnect()
            await asyncio.wait({work}, timeout=.05)
        artifact = work.result()
    except asyncio.CancelledError:
        cancelled.set()
        # to_thread cannot be killed safely. Always reap it and close any file
        # returned at the disconnect/completion race, before releasing scope.
        try:
            orphan = await asyncio.shield(work)
            orphan.close()
        except Exception:
            pass
        raise
    except ExportCancelled as error:
        raise ClientDisconnect() from error
    except ExportBusy as error:
        raise HTTPException(status_code=429, detail=str(error)) from error
    except HistoryExportLimit as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    except ExportNotFound as error:
        raise HTTPException(status_code=404, detail='历史实验不存在') from error
    except (ValueError, KeyError, TypeError) as error:
        raise HTTPException(status_code=422, detail='实验 ID 或存档数据格式无效') from error
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=503, detail='导出存储暂不可用，请检查临时磁盘空间后重试') from error
    return HistoryExportResponse(artifact, media_type=artifact.media_type,
        headers={'Content-Disposition': f'attachment; filename="{artifact.filename}"', 'Content-Length': str(artifact.size),
                 'X-Experiment-ID': run_id, 'ETag': f'"{artifact.sha256}"', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


@router.post('/runs')
def create_run(request: RunRequest):
    with registry_lock:
        database = initialize_storage()
        previous = database.creation('create:' + request.request_id)
        content = json.loads(request.model_dump_json())
        if not request.recovery_enabled:
            content.pop('recovery_enabled')
            content.pop('max_reassignments')
        elif request.dispatch_mode != 'rolling':
            raise HTTPException(status_code=422, detail='自动恢复需要滚动调度模式')
        if request.strategy != 'distance_eta':
            content.pop('distance_tolerance')
        if request.scenario_id is None:
            content.pop('scenario_id')
        if request.dispatch_mode == 'reserved':
            content.pop('dispatch_mode')
        if request.release_schedule is None:
            content.pop('release_schedule')
        if previous:
            previous_content = previous[1].copy()
            if not previous_content.get('recovery_enabled'):
                previous_content.pop('recovery_enabled', None)
                previous_content.pop('max_reassignments', None)
            if previous_content.get('dispatch_mode') == 'reserved':
                previous_content.pop('dispatch_mode')
            if previous_content.get('release_schedule') is None:
                previous_content.pop('release_schedule', None)
            if request.strategy != 'distance_eta':
                previous_content.pop('distance_tolerance', None)
            if previous_content != content:
                raise HTTPException(status_code=409, detail='同一请求编号不能用于不同参数')
            run = get_run(previous[0])
        else:
            check_capacity()
            if request.scenario_id:
                saved = database.workbench_get('scenario', request.scenario_id)
                if saved is None:
                    raise HTTPException(status_code=404, detail='场景版本不存在')
                doc = ScenarioDocument.model_validate(saved['document'])
                try:
                    run = DeliveryRun(doc.center.lon, doc.center.lat, doc.seed, 0, doc.city_name,
                                      method=request.strategy, scenario=doc.model_dump(mode='json'),
                                      distance_tolerance=request.distance_tolerance, dispatch_mode=request.dispatch_mode,
                                      release_schedule=request.release_schedule, recovery_enabled=request.recovery_enabled,
                                      max_reassignments=request.max_reassignments)
                except ValueError as error:
                    raise HTTPException(status_code=422, detail=str(error)) from error
                return register_run(run, 'create:' + request.request_id, content)
            city = next((c for c in CITIES if c['id'] == request.city_id), None)
            if (request.lon is None) != (request.lat is None) or (request.lon is None and city is None):
                raise HTTPException(status_code=422, detail='请选择城市，或同时提供有效经纬度')
            if request.release_schedule is not None:
                raise HTTPException(status_code=422, detail='自定义释放计划须指定已保存场景和滚动模式')
            run = DeliveryRun(request.lon if request.lon is not None else city['lon'],
                              request.lat if request.lat is not None else city['lat'], request.seed,
                              request.order_count, '自定义城市' if request.lon is not None else city['name'],
                              request.deadline_minutes * 60, request.strategy,
                              distance_tolerance=request.distance_tolerance, dispatch_mode=request.dispatch_mode,
                              recovery_enabled=request.recovery_enabled, max_reassignments=request.max_reassignments)
            return register_run(run, 'create:' + request.request_id, content)
        return persisted_response(run)


@router.get('/runs/{run_id}')
def run_snapshot(run_id: str, revision: int = -1):
    run = get_run(run_id)
    with run.lock:
        if run.state == 'STOPPED':
            # Terminal reads cannot advance the clock; keep the saved archive
            # and its provenance byte-for-byte intact instead of resaving it.
            result = run.snapshot(include_plan=revision != run.revision)
            result['persistence'] = {'saved_at': run.saved_at, 'recovered_at': run.recovered_at}
            return result
    return persisted_response(run, revision=revision)


@router.post('/runs/{run_id}/save')
def save_run(run_id: str):
    return persisted_response(get_run(run_id))


@router.post('/runs/{run_id}/control')
def control_run(run_id: str, request: ControlRequest):
    run = get_run(run_id)
    return persisted_response(run, lambda: run.control(request.action, request.speed), error_status=409)


@router.post('/runs/{run_id}/orders')
def add_run_order(run_id: str, request: OrderRequest):
    run = get_run(run_id)
    return persisted_response(run, lambda: run.add_order(request.pickup, request.dropoff, request.payload_kg,
                                                       request.deadline_minutes * 60, request.request_id,
                                                       request.order_id, request.release_at, request.deadline_at))


@router.post('/runs/{run_id}/zones')
def change_run_zone(run_id: str, request: ZoneRequest):
    run = get_run(run_id)
    return persisted_response(run, lambda: run.change_zone(request.id, request.x, request.y, request.half, request.remove))


@router.post('/runs/{run_id}/faults')
def schedule_run_fault(run_id: str, request: FaultRequest):
    run = get_run(run_id)
    return persisted_response(run, lambda: run.schedule_fault(request.id, request.kind, request.at,
                                                              request.order_id, request.drone_id), error_status=409)


@router.get('/runs/{run_id}/export')
def export_run(run_id: str):
    run = get_run(run_id)
    persisted_response(run, include_plan=False)
    with run.lock:
        return run.export()


@router.post('/scenes/import')
def import_scene(request: ImportRequest):
    with registry_lock:
        database = initialize_storage()
        key = 'scene:' + request.request_id
        content = json.loads(request.scene.model_dump_json())
        for action in content.get('actions', []):
            if action.get('order_id') is None:
                action.pop('order_id', None)
        prior = database.creation(key)
        if prior:
            if prior[1] != content:
                raise HTTPException(status_code=409, detail='同一请求编号不能用于不同场景')
            run = get_run(prior[0])
        else:
            check_capacity()
            if isinstance(request.scene, (FaultRunImport, RollingRunImport, RecoveryRunImport)):
                try:
                    record = request.scene.checkpoint
                    if len(json.dumps(record, allow_nan=False).encode()) > 2_000_000:
                        raise ValueError('故障场景文件过大')
                    run = DeliveryRun.from_record(record, recover=True)
                    if run.state not in ('READY', 'RUNNING', 'PAUSED', 'STOPPED') or not 0 <= run.elapsed <= 100000000:
                        raise ValueError('运行状态或时间无效')
                    if run.end_reason not in (None, 'COMPLETED', 'MANUAL') or (run.state != 'STOPPED' and run.end_reason is not None):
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
                    raise HTTPException(status_code=422, detail=f'故障场景检查失败：{error}') from error
                run.id = uuid4().hex
                run.created_at = datetime.now(timezone.utc).isoformat()
                run.saved_at = None
                from backend.delivery_recording import DeliveryRecording
                run.recording = DeliveryRecording(run.elapsed, origin='imported_checkpoint')
                run._event('IMPORTED', '故障场景已按精确检查点导入；保留故障标识、任务结果与仿真时间')
                run.recording.capture(run)
                return register_run(run, key, content)
            config = request.scene.config
            document = getattr(request.scene, 'scenario', None)
            scenario = document.model_dump(mode='json') if document is not None else None
            run = DeliveryRun(config.lon, config.lat, config.seed, 0, config.city_name, method=config.method,
                              scenario=scenario, include_scenario_orders=False,
                              distance_tolerance=getattr(config, 'distance_tolerance', .05))
            previous = 0
            try:
                for action in request.scene.actions:
                    if action.time < previous or action.time > request.scene.time:
                        raise ValueError('场景事件必须按时间排列，且不超过保存时刻')
                    run.elapsed = action.time
                    previous = action.time
                    if isinstance(action, OrderAction):
                        run.add_order(action.pickup, action.dropoff, action.payload_kg, action.deadline_seconds, order_id=action.order_id)
                    else:
                        run.change_zone(action.id, action.x, action.y, action.half, action.kind == 'remove_zone')
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            run.elapsed = request.scene.time
            run.state = 'PAUSED'
            run.anchor = time.monotonic()
            run.sync()
            run._event('IMPORTED', '场景已重新计算并恢复到保存时刻；当前暂停，需手动继续')
            from backend.delivery_recording import DeliveryRecording
            run.recording = DeliveryRecording(run.elapsed, origin='imported_scene')
            run.recording.capture(run)
            return register_run(run, key, content)
        return persisted_response(run)
