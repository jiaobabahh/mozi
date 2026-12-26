"""Single-origin local platform. Standalone servers keep their own entry points."""

import subprocess
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import HTTPConnection

from backend import main as sky
from backend import platform_bridge
from backend.fulfillment import app as core
from backend.fulfillment import local

ROOT = Path(__file__).resolve().parents[1]
WEB = Path(__file__).with_name('platform_web')


def build_site(target: Path):
    """Keep Cesium's absolute asset URLs and reserve /assets for the dispatch desk."""
    subprocess.run(
        [
            'node',
            'node_modules/vite/bin/vite.js',
            'build',
            '--assetsDir',
            'sky-assets',
            '--outDir',
            str(target.resolve()),
        ],
        cwd=ROOT / 'frontend',
        check=True,
    )
    check_site(target)


def check_site(site):
    if (
        not (site / 'cesium/Cesium.js').is_file()
        or not (site / 'sky-assets').is_dir()
        or not (site / 'index.html').is_file()
    ):
        raise RuntimeError('缺少 SkyMind 联合构建资源，请重新运行 scripts/start-mozi.py')


def page(path, name):
    html = path.read_text(encoding='utf-8-sig')
    styles = '<link rel="stylesheet" href="/platform-assets/shell.css">'
    if name == 'sky':
        styles += '<link rel="stylesheet" href="/assets/airspace.css?v=3">'
        styles += '<link rel="stylesheet" href="/platform-assets/live.css">'
    script = '<script type="module" src="/platform-assets/shell.js"></script>'
    return HTMLResponse(
        html.replace('<html ', f'<html data-platform="{name}" ', 1).replace(
            '</head>', styles + script + '</head>', 1
        )
    )


def allow_sky(connection: HTTPConnection):
    # The WebSocket endpoint below performs its own handshake before accepting.
    if connection.scope['type'] != 'http':
        return
    roles = platform_bridge.READERS if connection.scope['method'] == 'GET' else ('dispatch',)
    core.check_access(connection.headers.get('authorization', ''), roles)


def create_app(site: Path):
    check_site(site)
    if sky.px4_bridge.enabled:
        raise RuntimeError('联合平台仅允许虚拟机队，请关闭 PX4 后再启动')
    # FastAPI composes the simulation router lifespan with the fulfillment lifespan.
    app = FastAPI(
        lifespan=lambda _: core.lifespan(core.app), docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.middleware('http')
    async def local_only(request: Request, call_next):
        try:
            origin = local.loopback_origin(request)
        except HTTPException as error:
            return JSONResponse({'detail': error.detail}, status_code=error.status_code)
        if request.headers.get('origin') not in (None, origin):
            return JSONResponse({'detail': '请从本机平台进入'}, status_code=403)
        response = await call_next(request)
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        if request.url.path.startswith('/api/') or 'text/html' in response.headers.get('content-type', ''):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/')
    def portal(request: Request):
        if 'roles' in request.query_params:
            return local.portal(request)
        return page(WEB / 'index.html', 'hub')

    @app.get('/dispatch')
    def desk():
        return page(core.WEB / 'dispatch.html', 'dispatch')

    @app.get('/sky')
    def simulation():
        return page(site / 'index.html', 'sky')

    @app.get('/api/health')
    def health():
        return {**core.health(), 'status': 'online', 'platform': 'mozi', 'simulation': 'virtual'}

    @app.websocket('/ws/telemetry')
    async def telemetry(socket: WebSocket):
        # The browser sends a one-tab session in the handshake, never in a URL.
        protocols = socket.scope.get('subprotocols', [])
        host, port = socket.scope['server']
        domain = socket.headers.get('host', '')
        if (
            host != '127.0.0.1'
            or socket.client.host != host
            or domain not in (f'127.0.0.1:{port}', f'localhost:{port}')
            or socket.headers.get('origin') != 'http://' + domain
            or len(protocols) != 2
            or protocols[0] != 'mozi.local'
            or not protocols[1].startswith('ws.')
        ):
            await socket.close(code=1008)
            return
        try:
            await run_in_threadpool(core.check_access, 'Bearer ' + protocols[1], platform_bridge.READERS)
        except HTTPException:
            await socket.close(code=1008)
            return
        await socket.accept(subprotocol='mozi.local')
        await sky.stream_telemetry(socket)

    app.include_router(platform_bridge.router)
    app.include_router(sky.app.router, dependencies=[Depends(allow_sky)])
    for prefix, path in (
        ('platform-assets', WEB),
        ('sky-assets', site / 'sky-assets'),
        ('cesium', site / 'cesium'),
    ):
        app.mount('/' + prefix, StaticFiles(directory=path))
    app.mount('/', local.app)
    return app
