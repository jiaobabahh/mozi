"""Exercise the compiled customer page and all partner roles against a fresh loopback API."""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.fulfillment.app import app
from backend.fulfillment.local import app as local_app
from backend.fulfillment.store import seed
from backend.fulfillment.secure import tls_options


def test_tls(tmp, executable):
    cert,key=Path(tmp)/'loopback.pem',Path(tmp)/'loopback.key'
    subprocess.run([executable,'req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                    '-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1,DNS:localhost',
                    '-keyout',str(key),'-out',str(cert)],check=True,timeout=30,stderr=subprocess.DEVNULL)
    os.environ.update(MOZI_HTTPS_CERT=str(cert),MOZI_HTTPS_KEY=str(key),NODE_EXTRA_CA_CERTS=str(cert))
    return tls_options()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--https',action='store_true',help='Use an ephemeral test certificate on loopback')
    parser.add_argument('--openssl',default='openssl')
    args=parser.parse_args()
    client = ROOT / 'wechat-client'
    # The transport adapter always redirects requests to the isolated listener.
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock, patch.dict(
            os.environ, MOZI_FULFILLMENT_DB=str(Path(tmp)/'orders.sqlite3'), MOZI_DISPATCH_MAP=''), patch(
            'backend.fulfillment.app.exchange_code',return_value='isolated-trial-customer'):
        keys = seed(extra_customers=('顾客甲','顾客乙'))
        sock.bind(('127.0.0.1', 0))
        options=test_tls(tmp,args.openssl) if args.https else {}
        server = uvicorn.Server(uvicorn.Config(app if args.https else local_app,
                                              log_level='error',proxy_headers=False,**options))
        thread = threading.Thread(target=server.run, kwargs={'sockets':[sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            if not server.started:
                raise RuntimeError('临时联调服务启动失败')
            scheme='https' if options else 'http'
            endpoint = f'{scheme}://127.0.0.1:{sock.getsockname()[1]}'
            print('使用临时服务',scheme.upper(),flush=True)
            subprocess.run(['node', 'scripts/check-live.cjs', endpoint], cwd=client,
                           input=json.dumps(keys).encode(), timeout=30, check=True)
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == '__main__':
    main()
