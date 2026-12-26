"""HTTP composition for MOZI fulfillment. Run uvicorn backend.fulfillment.app:app."""

import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import dispatch_ops, incidents, orders, telemetry
from .access import (
    PORTALS,
    destination,
    identify,
    issue_session,
    revoke_session,
    wechat_session,
)
from .advisor import review
from .contracts import (
    BatchCommit,
    Change,
    ChargeChange,
    DeviceReport,
    FleetCommit,
    IssueNote,
    PolicyChange,
    Purchase,
    Reply,
    Review,
    RouteChoice,
    Simulation,
    Support,
    WechatCode,
)
from .contracts import Body as Body
from .contracts import Companion as Companion
from .dispatching import assign, reconcile
from .fleet import apply_wave
from .simulation import compare_strategies
from .store import initialize, now, transaction
from .trial import route_exercise
from .wechat import credentials, exchange_code
from .workflow import Rejection
from .workspaces import WorkspaceQuery, read_workspace


@contextmanager
def http_errors():
    try:
        yield
    except Rejection as error:
        raise HTTPException(error.status, str(error)) from error


@contextmanager
def authorized(authorization, roles, *, write=False, access_code_only=False):
    """Never authorize on a separate connection from the protected operation."""
    with http_errors(), transaction(write=write) as db:
        actor = identify(db, authorization, roles, access_code_only=access_code_only)
        yield db, actor


def require_http(condition, message, status):
    if not condition:
        raise HTTPException(status, message)


def check_access(authorization, roles):
    """Release the business database before launching local tools or running a sandbox."""
    with authorized(authorization, roles) as (_, actor):
        return destination(actor)


WEB = Path(__file__).with_name('web')
SWEEP_SECONDS = 5
logger = logging.getLogger(__name__)


def sweep():
    with transaction() as db:
        reconcile(db)


@asynccontextmanager
async def lifespan(app):
    initialize()
    app.state.scanner = {'last_success': None, 'failures': 0}

    async def watch():
        failures = 0
        while True:
            try:
                await asyncio.to_thread(sweep)
                failures = 0
                app.state.scanner = {'last_success': now(), 'failures': 0}
            except sqlite3.Error:
                failures += 1
                app.state.scanner = {**app.state.scanner, 'failures': failures}
                logger.exception('订单定时检查失败，已连续失败 %s 次', failures)
            await asyncio.sleep(min(30, SWEEP_SECONDS * 2 ** min(max(failures - 1, 0), 3)))

    task = asyncio.create_task(watch())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title='MOZI 配送履约', lifespan=lifespan)
app.mount('/assets', StaticFiles(directory=WEB), name='assets')


@app.get('/models/mozi-haitang.glb', include_in_schema=False)
def dispatch_model():
    # Serve just the map asset, without exposing the repository or its source files.
    model = WEB.parents[2] / 'assets/3d/mozi-haitang/MOZI-Haitang.glb'
    return FileResponse(model, media_type='model/gltf-binary')


@app.get('/')
def login_page():
    return FileResponse(WEB / 'login.html')


@app.get('/partner')
def partner():
    return FileResponse(WEB / 'partner.html')


@app.get('/dispatch')
def dispatch():
    return FileResponse(WEB / 'dispatch.html')


@app.post('/api/session')
def login(authorization: str = Header(default='')):
    with authorized(authorization, None, write=True, access_code_only=True) as (db, actor):
        return issue_session(db, actor)


@app.get('/api/session')
def current_session(authorization: str = Header(default='')):
    return check_access(authorization, None)


@app.delete('/api/session', status_code=204)
def logout(authorization: str = Header(default='')):
    with transaction() as db:
        revoke_session(db, authorization)


@app.post('/api/session/wechat')
def wechat_login(body: WechatCode):
    subject = exchange_code(body.code)  # Never hold a SQLite write lock during the network call.

    with http_errors(), transaction() as db:
        return wechat_session(db, subject)


@app.get('/api/health')
def health():
    with transaction(write=False) as db:
        db.execute('SELECT 1 FROM actors LIMIT 1')
    return {'ok': True, 'wechat_configured': all(credentials())}


@app.middleware('http')
async def no_cache(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    else:
        response.headers['Cache-Control'] = 'no-cache'
    return response


@app.get('/api/workspace/{portal}')
def workspace(
    portal: Literal['customer', 'partner', 'dispatch'],
    authorization: str = Header(default=''),
    screen: Literal[
        'overview', 'tasks', 'resources', 'incidents', 'coordination', 'operations', 'advisor', 'fleet'
    ] = 'overview',
    phase: Literal[
        'all',
        'current',
        'finished',
        'active',
        'backlog',
        'queued',
        'ready',
        'pending',
        'preparing',
        'out',
        'reserved',
        'arrived',
        'incoming',
    ] = 'all',
    status: Literal['open', 'closed', 'all', 'support', '待处理', '处理中', '等待分配'] = 'open',
    page: int = 1,
    q: str = '',
    oid: str = '',
    store: str = '',
    station: str = '',
    pending_key: str = '',
    compact: bool = False,
    scenario: Literal['live', 'peak'] = 'live',
    level: Literal['', '紧急', '重要', '一般', '提示'] = '',
    days: int = 7,
    focus: int = 0,
    archive: bool = False,
    objective: Literal['economy', 'speed'] = 'economy',
):
    with http_errors():
        query = WorkspaceQuery(
            portal=portal,
            screen=screen,
            phase=phase,
            status=status,
            page=page,
            q=q.strip(),
            oid=oid,
            store=store,
            station=station,
            pending_key=pending_key,
            compact=compact,
            scenario=scenario,
            level=level,
            days=days,
            focus=focus,
            archive=archive,
            objective=objective,
        )
    with authorized(authorization, PORTALS[portal]) as (db, actor):
        return read_workspace(db, actor, query, stamp=now(), scanner=getattr(app.state, 'scanner', None))


@app.get('/api/incidents/{issue}/history')
def incident_history(issue: int, authorization: str = Header(default='')):
    with authorized(authorization, PORTALS['dispatch']) as (db, _):
        return incidents.history(db, issue)


@app.post('/api/orders')
def purchase(body: Purchase, authorization: str = Header(default='')):
    with authorized(authorization, ('customer',), write=True) as (db, actor):
        return orders.purchase(db, actor, body)


@app.post('/api/dispatch/policy')
def set_policy(body: PolicyChange, authorization: str = Header(default='')):
    with authorized(authorization, ('dispatch',), write=True) as (db, actor):
        return dispatch_ops.set_policy(db, actor, body)


@app.get('/api/dispatch/decisions')
def decisions(authorization: str = Header(default='')):
    with authorized(authorization, PORTALS['dispatch']) as (db, _):
        return dispatch_ops.decisions(db)


@app.post('/api/dispatch/review')
def review_advice(body: Review, authorization: str = Header(default='')):
    with authorized(authorization, ('dispatch',), write=True) as (db, actor):
        return review(db, actor, body, now())


@app.post('/api/dispatch/simulation')
def simulate(body: Simulation, authorization: str = Header(default='')):
    check_access(authorization, PORTALS['dispatch'])
    return compare_strategies(body.waves, body.devices, body.slots)


@app.post('/api/dispatch/fleet')
def commit_fleet(body: FleetCommit, authorization: str = Header(default='')):
    with authorized(authorization, ('dispatch',), write=True) as (db, actor):
        return apply_wave(db, actor, body, now())


@app.post('/api/dispatch/batch')
def commit_batch(body: BatchCommit, authorization: str = Header(default='')):
    with authorized(authorization, ('dispatch',), write=True) as (db, actor):
        return dispatch_ops.commit_batch(db, actor, body, assign=assign)


@app.post('/api/dispatch/charging')
def manage_charge(body: ChargeChange, authorization: str = Header(default='')):
    with authorized(authorization, ('dispatch',), write=True) as (db, actor):
        return dispatch_ops.manage_charge(db, actor, body)


@app.get('/api/dispatch/route-example')
def route_example(authorization: str = Header(default='')):
    check_access(authorization, PORTALS['dispatch'])
    return route_exercise()


@app.get('/api/dispatch/preview')
def preview_route(
    store: str = '',
    station: str = '',
    closed: Literal['', 'direct', 'express', 'eco'] = '',
    oid: str = '',
    authorization: str = Header(default=''),
):
    with authorized(authorization, PORTALS['dispatch']) as (db, actor):
        return dispatch_ops.preview_route(db, actor, store=store, station=station, closed=closed, oid=oid)


@app.post('/api/orders/{oid}/route')
def choose_route(oid: str, body: RouteChoice, authorization: str = Header(default='')):
    with authorized(authorization, ('dispatch',), write=True) as (db, actor):
        return dispatch_ops.choose_route(db, actor, oid, body)


@app.get('/api/orders/{oid}/candidates')
def candidates(oid: str, authorization: str = Header(default='')):
    with authorized(authorization, PORTALS['dispatch']) as (db, actor):
        return dispatch_ops.candidates(db, actor, oid)


@app.post('/api/orders/{oid}/actions')
def change(oid: str, body: Change, authorization: str = Header(default='')):
    with authorized(authorization, None, write=True) as (db, actor):
        return orders.change(db, actor, oid, body)


@app.post('/api/orders/{oid}/support')
def open_support(oid: str, body: Support, authorization: str = Header(default='')):
    message = body.message.strip()
    require_http(message, '请填写具体情况', 422)
    with authorized(authorization, ('customer',), write=True) as (db, actor):
        return incidents.open_support(db, actor, oid, body, message)


@app.post('/api/incidents/{issue}/reply')
def answer_support(issue: int, body: Reply, authorization: str = Header(default='')):
    with authorized(authorization, ('dispatch',), write=True) as (db, actor):
        return incidents.answer_support(db, actor, issue, body)


@app.get('/api/orders/{oid}/progress')
def progress(oid: str, authorization: str = Header(default='')):
    with authorized(authorization, ('customer',)) as (db, actor):
        return orders.progress(db, actor, oid)


@app.get('/api/orders/{oid}/history')
def history(oid: str, authorization: str = Header(default='')):
    with authorized(authorization, PORTALS['dispatch']) as (db, _):
        return orders.history(db, oid)


@app.get('/api/orders/{oid}/positions')
def positions(oid: str, authorization: str = Header(default='')):
    with authorized(authorization, PORTALS['dispatch']) as (db, actor):
        return telemetry.positions(db, actor, oid)


@app.post('/api/devices/{device}/report')
def report(device: str, body: DeviceReport, authorization: str = Header(default='')):
    with authorized(authorization, ('carrier',), write=True) as (db, actor):
        return telemetry.report(db, actor, device, body)


@app.post('/api/incidents/{issue}/notes')
def note(issue: int, body: IssueNote, authorization: str = Header(default='')):
    with authorized(authorization, ('dispatch',), write=True) as (db, actor):
        return incidents.note(db, actor, issue, body)
