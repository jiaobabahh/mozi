"""Exercise the integrated platform and standalone applications on isolated loopback services."""

import argparse
import asyncio
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / 'frontend/dist'


@contextmanager
def serve(app):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level='error', proxy_headers=False))
        failures = []

        def record_failure(loop, context):
            loop.default_exception_handler(context)
            failures.append(context.get('exception') or RuntimeError(context.get('message')))

        def run():
            # The test intentionally cancels browser reads and drops a POST reply.
            # Windows Proactor can reset an already closed socket during shutdown.
            # Selectors handle these loopback sockets without a process-wide policy change.
            factory = asyncio.SelectorEventLoop if sys.platform == 'win32' else None
            try:
                with asyncio.Runner(loop_factory=factory) as runner:
                    runner.get_loop().set_exception_handler(record_failure)
                    runner.run(server.serve(sockets=[listener]))
            except BaseException as error:  # noqa: BLE001 - propagate thread failures to the test driver
                failures.append(error)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError('启动临时验收服务失败')
                time.sleep(0.05)
            yield f'http://127.0.0.1:{listener.getsockname()[1]}'
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                raise RuntimeError('临时验收服务未能正常退出')
            if failures:
                raise RuntimeError('临时验收服务出现异常') from failures[0]


def exercise(tmp: Path, screenshots: Path | None, platform_only: bool = False):
    os.environ.update(
        MOZI_DELIVERY_DB=str(tmp / 'platform-simulation.sqlite3'),
        MOZI_FULFILLMENT_DB=str(tmp / 'platform-orders.sqlite3'),
        MOZI_PX4_ENABLED='0',
        MOZI_DISPATCH_MAP='',
    )
    sys.path.insert(0, str(ROOT))
    from backend import delivery_benchmark_api, main
    from backend.delivery_benchmark import BenchmarkScenario, create_comparison
    from backend.delivery_scenarios import example_document
    from backend.delivery_store import DeliveryStore
    from backend.fulfillment import local, store
    from backend.platform_app import build_site, create_app

    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=False)
    output = [str(screenshots.resolve())] if screenshots else []
    site = tmp / 'platform-site'
    build_site(site)
    # A fresh clone has no optional release archive under logs/. Exercise the
    # dashboard with a real comparison in the isolated test workspace instead.
    delivery_benchmark_api.ARCHIVE_PATH = tmp / 'no-release-archive.sqlite3'
    with closing(DeliveryStore(tmp / 'platform-simulation.sqlite3')) as simulation:
        scene = BenchmarkScenario(scenario_id='browser-demo', document=example_document(seed=42, count=3))
        create_comparison(simulation, 'browser-comparison', scene)
    store.seed()
    with serve(create_app(site)) as platform:
        command = ['node', 'scripts/browser/check.mjs', '--platform', platform, *output]
        subprocess.run(command, cwd=ROOT, check=True, timeout=180)
    if platform_only:
        return
    os.environ.update(
        MOZI_DELIVERY_DB=str(tmp / 'simulation.sqlite3'),
        MOZI_FULFILLMENT_DB=str(tmp / 'orders.sqlite3'),
    )
    store.seed()
    main.app.mount('/', StaticFiles(directory=DIST, html=True))
    with serve(local.app) as desk, serve(main.app) as sky:
        command = ['node', 'scripts/browser/check.mjs', desk, sky, *output]
        subprocess.run(command, cwd=ROOT, check=True, timeout=180)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--screenshots', type=Path, help='Write screenshots to a new directory')
    parser.add_argument(
        '--platform-only', action='store_true', help='Build and check just the unified platform'
    )
    options = parser.parse_args()
    if not (ROOT / 'scripts/browser/node_modules/playwright-core').is_dir():
        parser.error('请先执行 npm ci --prefix scripts/browser 安装独立的浏览器验收依赖')
    if not options.platform_only and (
        not (DIST / 'index.html').is_file() or not (DIST / 'cesium/Cesium.js').is_file()
    ):
        parser.error('请先构建 frontend，或运行 scripts/check-mozi.py --browser')
    with TemporaryDirectory(prefix='mozi-browser-') as folder:
        exercise(Path(folder), options.screenshots, options.platform_only)
