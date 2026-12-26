"""Run the main repository's regression suites with isolated local databases."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def check(tmp: Path, https: bool, openssl: str, browser: bool):
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join((str(ROOT), str(ROOT / 'backend'))),
        PYTHONIOENCODING='utf-8',
        MOZI_DELIVERY_DB=str(tmp / 'delivery.sqlite3'),
        MOZI_FULFILLMENT_DB=str(tmp / 'fulfillment.sqlite3'),
        MOZI_PX4_ENABLED='0',
        MOZI_DISPATCH_MAP='',
    )

    def run(*args, folder='.'):
        print(f'[{folder}]', *args, flush=True)
        subprocess.run(args, cwd=ROOT / folder, env=env, check=True)

    # Isolate fleet caches, patched process environments and SQLite leases.
    # In particular, restoring os.environ on Windows can drop empty Git variables.
    suites = sorted((ROOT / 'backend/tests').glob('test_*.py'))
    if not suites:
        raise RuntimeError('No backend test modules found')
    for suite in suites:
        run(sys.executable, '-m', 'unittest', '-q', f'backend.tests.{suite.stem}')

    run('node', '--test', 'backend/tests/*.test.mjs')
    run('node', 'scripts/build.mjs', folder='wechat-client')
    run('node', '--test', 'tests/*.test.mjs', folder='wechat-client')
    run(sys.executable, 'scripts/check-fulfillment.py')
    if https:
        run(sys.executable, 'scripts/check-fulfillment.py', '--https', '--openssl', openssl)
    run('node', '--test', 'tests/*.test.mjs', folder='frontend')
    run('node', 'node_modules/oxlint/bin/oxlint', folder='frontend')
    run('node', 'node_modules/typescript/lib/tsc.js', '-b', folder='frontend')
    run('node', 'node_modules/vite/bin/vite.js', 'build', folder='frontend')
    if browser:
        run(sys.executable, 'scripts/check-browser.py')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--https', action='store_true', help='Test HTTPS with a temporary certificate too')
    parser.add_argument('--openssl', default='openssl', help='Path to OpenSSL for --https')
    parser.add_argument('--browser', action='store_true', help='Run the optional desktop browser journeys')
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix='mozi-check-') as temp:
            check(Path(temp), args.https, args.openssl, args.browser)
    except subprocess.CalledProcessError as error:
        print(error, file=sys.stderr)
        sys.exit(error.returncode)
    print('PASS: MOZI regression suites and builds')
