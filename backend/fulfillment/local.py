"""Start the loopback-only acceptance environment with reusable local access codes."""
import json
import os
import subprocess
from pathlib import Path

import uvicorn
from fastapi import Header

from .app import app, identify
from .store import db_path, seed, transaction
from .workflow import require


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
    with transaction(write=False) as db:
        identify(db,authorization,('customer',))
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


def main():
    path = db_path().with_suffix('.accounts.local')
    previous = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    keys = seed()
    if keys:
        previous.update(keys)
        temporary = path.with_suffix('.tmp.local')
        temporary.write_text(json.dumps(previous,ensure_ascii=False,indent=2),encoding='utf-8')
        temporary.replace(path)
    print(f'本机验收账号文件 {path}',flush=True)
    uvicorn.run(app,host='127.0.0.1',port=int(os.environ.get('MOZI_FULFILLMENT_PORT','18081')))


if __name__ == '__main__':
    main()
