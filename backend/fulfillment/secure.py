"""Run the ordinary fulfillment API with TLS and no local desktop features."""
import os
import ssl
from pathlib import Path

import uvicorn


def tls_options():
    paths=[Path(os.getenv(name,'')).expanduser() for name in ('MOZI_HTTPS_CERT','MOZI_HTTPS_KEY')]
    if not all(path.is_file() for path in paths):
        raise ValueError('请设置 MOZI_HTTPS_CERT 和 MOZI_HTTPS_KEY，分别指向证书链和配套私钥')
    cert,key=map(str,paths)
    try:
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert,key,password='')
    except (OSError,ValueError) as exc:
        raise ValueError('证书链或私钥未能通过载入检查') from exc
    return dict(ssl_certfile=cert,ssl_keyfile=key)


def main():
    try:
        options=tls_options()
        port=int(os.getenv('MOZI_FULFILLMENT_PORT','18443'))
        if not 1<=port<=65535:
            raise ValueError('服务端口不合法')
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    uvicorn.run('backend.fulfillment.app:app',host=os.getenv('MOZI_FULFILLMENT_BIND','127.0.0.1'),
                port=port,access_log=False,**options)


if __name__=='__main__':
    main()
