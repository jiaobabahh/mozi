"""Loopback-only trial portal. Keep trial routes out of the shared HTTPS app."""
import json
import os
import subprocess
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Header, Request
from fastapi.responses import FileResponse

from .access import issue_session
from .app import WEB, app as core, check_access, lifespan, require_http as require
from .contracts import Body
from .store import LOCAL_CUSTOMER, TRIAL_ACTORS, db_path, seed, transaction


app = FastAPI(lifespan=lambda _: lifespan(core), docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware('http')
async def local_headers(request, call_next):
    response=await call_next(request)
    if request.url.path.startswith('/api/local/'):
        response.headers['Cache-Control']='no-store'
    response.headers['X-Frame-Options']='DENY'
    return response


class LocalRole(Body):
    name: str


def loopback_origin(request):
    server=request.scope.get('server')
    require(server and request.client and request.client.host=='127.0.0.1' and
            server[0]=='127.0.0.1' and request.scope['scheme']=='http','仅限本机试用',403)
    port='' if server[1]==80 else f':{server[1]}'
    host=request.headers.get('host','')
    require(host in ('127.0.0.1'+port,'localhost'+port),'请使用本机入口',403)
    return 'http://'+host


def check_local(request):
    origin=loopback_origin(request)
    if request.method=='POST':
        require(request.headers.get('origin')==origin,'请从本机页面进入',403)


def active_trials(db):
    names=[name for name,_,_ in TRIAL_ACTORS]
    marks=','.join('?' for _ in names)
    rows=db.execute(f"""SELECT name,role,scope,digest FROM actors WHERE name IN ({marks})
        AND NOT EXISTS (SELECT 1 FROM suspended_actors WHERE actor=actors.name)""",names)
    allowed=set(TRIAL_ACTORS)
    return {r['name']:r for r in rows if (r['name'],r['role'],r['scope']) in allowed}


@app.get('/')
def portal(request: Request):
    check_local(request)
    return FileResponse(WEB/'local.html',headers={'Cache-Control':'no-store'})


@app.get('/api/local/roles')
def local_roles(request: Request):
    check_local(request)
    with transaction(write=False) as db:
        enabled=active_trials(db)
        return [dict(name=name,role=role,scope=scope) for name,role,scope in TRIAL_ACTORS if name in enabled]


@app.post('/api/local/session')
def local_session(body: LocalRole, request: Request):
    check_local(request)
    with transaction() as db:
        actor=active_trials(db).get(body.name)
        require(actor,'此试用身份已停用或变更，请选择其他身份',403)
        return issue_session(db,actor)


@app.post('/api/local/customer-session')
def customer_session(body: Body, request: Request):
    # wx.request may omit Origin. Only this loopback-only customer route accepts that transport.
    origin=loopback_origin(request)
    require(request.headers.get('x-mozi-miniprogram')=='1' and
            request.headers.get('origin') in (None,origin),'请从本机小程序进入',403)
    with transaction() as db:
        actor=active_trials(db).get(LOCAL_CUSTOMER)
        require(actor and actor['role']=='customer','本机点餐暂不可用',403)
        return issue_session(db,actor)


def project_path():
    default = Path(__file__).resolve().parents[2] / 'wechat-client'
    return Path(os.environ.get('MOZI_WX_PROJECT') or default).expanduser().resolve()


def developer_cli():
    configured = os.environ.get('MOZI_WECHAT_CLI')
    if configured:
        return Path(configured).expanduser().resolve()
    if os.name != 'nt':
        return None
    # WeChat's Windows installer records custom installation paths in DisplayIcon.
    import winreg
    uninstall = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\微信开发者工具'
    for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,uninstall,0,winreg.KEY_READ|view) as key:
                icon = winreg.QueryValueEx(key,'DisplayIcon')[0]
            cli = Path(icon.split(',')[0].strip('"')).parent / 'cli.bat'
            if cli.is_absolute() and cli.is_file():
                return cli
        except OSError:
            pass
    for variable in ('ProgramFiles', 'ProgramFiles(x86)'):
        if os.environ.get(variable):
            cli = Path(os.environ[variable]) / 'Tencent' / '微信web开发者工具' / 'cli.bat'
            if cli.is_file():
                return cli
    return None


@app.post('/api/local/open-miniprogram')
def open_miniprogram(authorization: str=Header(default='')):
    check_access(authorization,('customer',))
    cli, project = developer_cli(), project_path()
    require((project/'project.config.json').is_file() and (project/'build/miniprogram/app.js').is_file(),
            '请先构建小程序项目，再导入微信开发者工具',503)
    require(os.name=='nt' and cli and cli.is_file(),
            '请手动导入小程序，或在启动服务前配置 MOZI_WECHAT_CLI',503)
    try:
        subprocess.run([str(cli),'open','--project',str(project)],timeout=30,check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (subprocess.SubprocessError,OSError):
        require(False,'开发者工具暂时无法打开，请手动导入下方项目目录',503)
    return {'opened':True}


app.mount('/',core)


def provision():
    """Preserve existing accounts and create credentials for any new trial roles."""
    path = db_path().with_suffix('.accounts.local')
    previous = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    keys = seed()
    if keys:
        previous.update(keys)
        temporary = path.with_suffix('.tmp.local')
        temporary.write_text(json.dumps(previous,ensure_ascii=False,indent=2),encoding='utf-8')
        temporary.replace(path)


def main():
    provision()
    port=int(os.environ.get('MOZI_FULFILLMENT_PORT','18081'))
    print(f'本机调度台 http://127.0.0.1:{port}/',flush=True)
    uvicorn.run(app,host='127.0.0.1',port=port,proxy_headers=False)


if __name__ == '__main__':
    main()
