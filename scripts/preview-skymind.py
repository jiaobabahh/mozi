"""Serve a freshly built SkyMind UI and this checkout's API on one loopback port."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=5175)
    options = parser.parse_args()
    if not 1024 <= options.port <= 65535:
        parser.error('请选择 1024 至 65535 之间的本机端口')

    # The preview must never lease the regular experiment database or start a hardware bridge.
    os.environ.update(MOZI_PX4_ENABLED='0', MOZI_DELIVERY_DB=str(ROOT / 'data/skymind-preview.sqlite3'))
    sys.path.insert(0, str(ROOT))
    from backend.main import app

    with TemporaryDirectory(prefix='mozi-sky-') as directory:
        static = Path(directory) / 'site'
        subprocess.run(
            ['node', 'node_modules/vite/bin/vite.js', 'build', '--outDir', str(static)],
            cwd=ROOT / 'frontend',
            check=True,
        )
        if not (static / 'cesium/Cesium.js').is_file():
            raise SystemExit('缺少 Cesium 地图资源，请检查前端依赖及构建输出')
        # Specific HTTP and WebSocket routes have priority over the static fallback.
        app.mount('/', StaticFiles(directory=static, html=True))
        uvicorn.run(app, host='127.0.0.1', port=options.port, proxy_headers=False)


if __name__ == '__main__':
    main()
