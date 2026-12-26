"""Build and run the integrated MOZI platform on 127.0.0.1."""

import argparse
import asyncio
import http.client
import json
import os
import socket
import sys
import webbrowser
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

ROOT = Path(__file__).resolve().parents[1]


def running_platform(port):
    """Only reuse a listener that explicitly identifies itself as the unified app."""
    with socket.socket() as probe:
        try:
            probe.bind(('127.0.0.1', port))
        except OSError:
            pass
        else:
            return False
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        connection.request('GET', '/api/health')
        response = connection.getresponse()
        if response.status == 200 and json.loads(response.read(4096)).get('platform') == 'mozi':
            return True
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        pass
    finally:
        connection.close()
    raise SystemExit(f'端口 {port} 已被其他服务占用。请先关闭该服务，或使用 --port 18082。')


class PlatformServer(uvicorn.Server):
    def __init__(self, config, open_url):
        super().__init__(config)
        self.open_url = open_url

    async def startup(self, sockets=None):
        await super().startup(sockets)
        if self.started and self.open_url:
            await asyncio.to_thread(webbrowser.open, self.open_url)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=os.getenv('MOZI_FULFILLMENT_PORT', '18081'))
    parser.add_argument('--dist', type=Path, help='Use a previously built site with --assetsDir sky-assets')
    parser.add_argument(
        '--open', action='store_true', help='Open the unified platform in the default browser'
    )
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('请选择 1024 至 65535 之间的本机端口')
    url = f'http://127.0.0.1:{args.port}/'
    if args.open and running_platform(args.port):
        print(f'MOZI 平台已启动 {url}', flush=True)
        webbrowser.open(url)
        return
    os.environ.update(
        MOZI_PX4_ENABLED='0',
        MOZI_DELIVERY_DB=os.environ.get('MOZI_PLATFORM_SIMULATION_DB')
        or str(ROOT / 'data/platform-simulation.sqlite3'),
    )
    sys.path.insert(0, str(ROOT))
    from backend.fulfillment import local
    from backend.platform_app import build_site, create_app

    if local.db_path().resolve() == Path(os.environ['MOZI_DELIVERY_DB']).resolve():
        parser.error('履约数据库和仿真数据库必须分开存放')
    with TemporaryDirectory(prefix='mozi-platform-') as tmp:
        site = args.dist or Path(tmp) / 'site'
        if not args.dist:
            build_site(site)
        app = create_app(site)
        local.provision()
        print(f'MOZI 低空配送与三维仿真平台 {url}', flush=True)
        config = uvicorn.Config(
            app, host='127.0.0.1', port=args.port, proxy_headers=False, access_log=False
        )
        PlatformServer(config, url if args.open else None).run()


if __name__ == '__main__':
    main()
