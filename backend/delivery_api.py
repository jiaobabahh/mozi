"""HTTP entry points for simulation plans, active runs and archived experiments."""

import asyncio
import logging
import sqlite3
from contextlib import contextmanager
from threading import Event
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect

from algorithms.city_delivery import CITIES, simulate
from backend.delivery_inputs import (
    AirwayRequest,
    ControlRequest,
    DeliveryRequest,
    FaultRequest,
    ImportRequest,
    OrderRequest,
    RunRequest,
    ZoneRequest,
)
from backend.delivery_inputs import FaultRunImport as FaultRunImport
from backend.delivery_inputs import OrderAction as OrderAction
from backend.delivery_inputs import PolicyRunImport as PolicyRunImport
from backend.delivery_inputs import PolicySceneConfig as PolicySceneConfig
from backend.delivery_inputs import RecoveryRunImport as RecoveryRunImport
from backend.delivery_inputs import RollingRunImport as RollingRunImport
from backend.delivery_inputs import ScenarioRunImport as ScenarioRunImport
from backend.delivery_inputs import SceneConfig as SceneConfig
from backend.delivery_inputs import SceneImport as SceneImport
from backend.delivery_inputs import ZoneAction as ZoneAction
from backend.delivery_registry import RunConflict, RunMissing, RunRegistry, SaveFailed
from backend.experiment_export import (
    ExportBusy,
    ExportCancelled,
    ExportNotFound,
    HistoryExportLimit,
    build_export,
)

router = APIRouter(prefix='/api/delivery', tags=['delivery-simulation'])
logger = logging.getLogger(__name__)

# The ASGI lifespan and the workbench share the same registry. Keep the
# established Python entry points for scripts that embed the router.
registry = RunRegistry()
initialize_storage = registry.open
close_storage = registry.close
checkpoint_runs = registry.checkpoint
registry_lock = registry.lock
runs = registry.runs
creation_keys = registry.creation_keys


def __getattr__(name):
    # Expose the live store to existing callers without a second, stale binding.
    if name == 'store':
        return registry.store
    raise AttributeError(name)


@contextmanager
def _run_errors(invalid_status=422):
    try:
        yield
    except RunMissing as error:
        raise HTTPException(404, str(error)) from error
    except RunConflict as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(invalid_status, str(error)) from error
    except SaveFailed as error:
        logger.exception('Delivery checkpoint could not be committed')
        raise HTTPException(503, str(error)) from error


def check_capacity():
    with _run_errors():
        registry.check_capacity()


def register_run(run, key, content):
    with _run_errors():
        return registry.register(run, key, content)


def get_run(run_id):
    with _run_errors():
        return registry.get(run_id)


def persisted_response(run, action=None, include_plan=True, error_status=422, revision=None):
    with _run_errors(error_status):
        return registry.apply(run, action, include_plan, revision)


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
def history_frames(
    run_id: str, after_seq: int = Query(default=0, ge=0), limit: int = Query(default=200, ge=1, le=1000)
):
    return require_history(initialize_storage().history_frames(run_id, after_seq, limit))


@router.get('/history/{run_id}/events')
def history_events(
    run_id: str, after_id: int = Query(default=0, ge=0), limit: int = Query(default=200, ge=1, le=1000)
):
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
async def export_history(
    run_id: str, request: Request, format: Literal['json', 'zip'] = Query(default='zip')
):
    cancelled = Event()
    work = asyncio.create_task(
        asyncio.to_thread(build_export, initialize_storage(), run_id, format, cancelled=cancelled)
    )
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
            await asyncio.wait({work}, timeout=0.05)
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
    return HistoryExportResponse(
        artifact,
        media_type=artifact.media_type,
        headers={
            'Content-Disposition': f'attachment; filename="{artifact.filename}"',
            'Content-Length': str(artifact.size),
            'X-Experiment-ID': run_id,
            'ETag': f'"{artifact.sha256}"',
            'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff',
        },
    )


@router.post('/runs')
def create_run(request: RunRequest):
    with _run_errors():
        return registry.create(request)


@router.get('/runs/{run_id}')
def run_snapshot(run_id: str, revision: int = -1):
    with _run_errors():
        return registry.read(registry.get(run_id), revision)


@router.post('/runs/{run_id}/save')
def save_run(run_id: str):
    return persisted_response(get_run(run_id))


@router.post('/runs/{run_id}/control')
def control_run(run_id: str, request: ControlRequest):
    with _run_errors(invalid_status=409):
        return registry.control(registry.get(run_id), request.action, request.speed)


@router.post('/runs/{run_id}/orders')
def add_run_order(run_id: str, request: OrderRequest):
    run = get_run(run_id)
    return persisted_response(
        run,
        lambda: run.add_order(
            request.pickup,
            request.dropoff,
            request.payload_kg,
            request.deadline_minutes * 60,
            request.request_id,
            request.order_id,
            request.release_at,
            request.deadline_at,
            request.priority,
            request.template_id,
        ),
    )


@router.post('/runs/{run_id}/airways')
def change_airway(run_id: str, request: AirwayRequest):
    from backend.city_replan import change
    run = get_run(run_id)
    return persisted_response(run,lambda:change(run,**request.model_dump()),error_status=409)


@router.post('/runs/{run_id}/zones')
def change_run_zone(run_id: str, request: ZoneRequest):
    run = get_run(run_id)
    return persisted_response(
        run, lambda: run.change_zone(request.id, request.x, request.y, request.half, request.remove)
    )


@router.post('/runs/{run_id}/faults')
def schedule_run_fault(run_id: str, request: FaultRequest):
    run = get_run(run_id)
    return persisted_response(
        run,
        lambda: run.schedule_fault(
            request.id, request.kind, request.at, request.order_id, request.drone_id
        ),
        error_status=409,
    )


@router.get('/runs/{run_id}/export')
def export_run(run_id: str):
    with _run_errors():
        return registry.export(registry.get(run_id))


@router.post('/scenes/import')
def import_scene(request: ImportRequest):
    with _run_errors():
        return registry.create(request)
