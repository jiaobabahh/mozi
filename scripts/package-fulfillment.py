"""Build a source-only three-role trial archive without databases or local credentials."""
import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    'backend/fulfillment/app.py', 'backend/fulfillment/local.py', 'backend/fulfillment/store.py',
    'backend/fulfillment/access.py', 'backend/fulfillment/contracts.py', 'backend/fulfillment/lifecycle.py',
    'backend/fulfillment/orders.py', 'backend/fulfillment/incidents.py', 'backend/fulfillment/telemetry.py',
    'backend/fulfillment/workspaces.py', 'backend/fulfillment/dispatch_ops.py',
    'backend/fulfillment/wechat.py','backend/fulfillment/secure.py','backend/fulfillment/accounts.py',
    'backend/fulfillment/geography.py', 'backend/fulfillment/dispatching.py','backend/fulfillment/routing.py',
    'backend/fulfillment/charging.py','backend/charging_queue.py',
    'backend/fulfillment/batch.py','backend/fulfillment/coordination.py',
    'backend/fulfillment/operations.py','backend/fulfillment/trial.py','backend/fulfillment/simulation.py',
    'backend/fulfillment/advisor.py','backend/fulfillment/fleet.py',
    'backend/fulfillment/web/vendor/leaflet/LICENSE',
    'backend/fulfillment/web/vendor/three/LICENSE',
    'assets/3d/mozi-haitang/MOZI-Haitang.glb',
    'backend/fulfillment/web/vendor/leaflet/images/layers.png',
    'backend/fulfillment/web/vendor/leaflet/images/layers-2x.png',
    'backend/fulfillment/web/vendor/leaflet/images/marker-icon.png',
    'backend/fulfillment/views.py', 'backend/fulfillment/workflow.py', 'backend/fulfillment/requirements.txt',
    'backend/tests/test_fulfillment.py', 'backend/tests/fulfillment-web.test.mjs',
    'backend/tests/test_fulfillment_architecture.py', 'backend/tests/workspace-state.test.mjs',
    'backend/tests/partner-desk.test.mjs', 'docs/fulfillment-phase1.md',
    'scripts/check-fulfillment.py', 'scripts/package-fulfillment.py',
    'wechat-client/package.json', 'wechat-client/package-lock.json', 'wechat-client/tsconfig.json',
    'wechat-client/scripts/build.mjs', 'wechat-client/scripts/icons.mjs', 'wechat-client/scripts/check-live.cjs',
    'wechat-client/scripts/client-config.mjs', 'wechat-client/miniprogram/pages/fulfillment/menu.png',
)
SOURCES = {
    'backend/fulfillment/web': {'.html', '.css', '.js'},
    'wechat-client/miniprogram': {'.ts', '.json', '.wxml', '.wxss', '.svg'},
    'wechat-client/tests': {'.mjs'},
}


def package(target):
    source = [ROOT / name for name in FILES]
    for directory, extensions in SOURCES.items():
        source.extend(p for p in (ROOT / directory).rglob('*') if p.is_file() and p.suffix in extensions
                      and not p.name.startswith('.') and '.local.' not in p.name and '.private.' not in p.name)
    config = {'projectname':'mozi-wechat-client','appid':'touristappid','compileType':'miniprogram',
              'miniprogramRoot':'build/miniprogram/', 'setting':{'es6':True,'postcss':False}}
    target.parent.mkdir(parents=True,exist_ok=True)
    with ZipFile(target,'x',compression=ZIP_DEFLATED) as archive:
        for path in sorted(source):
            if not path.resolve().is_relative_to(ROOT) or path.is_symlink():
                raise ValueError(f'Unexpected path: {path}')
            archive.write(path,path.relative_to(ROOT).as_posix())
        archive.writestr('wechat-client/project.config.json',json.dumps(config,indent=2))
        archive.write(ROOT/'docs/fulfillment-phase1.md','README.md')
    print(target)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target',nargs='?',type=Path,default=ROOT/'outputs/mozi-fulfillment.zip')
    package(parser.parse_args().target)
