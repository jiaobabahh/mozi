"""Read-only raw archive and protected-database verification for research batches."""
import argparse
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import urllib.request

from backend.build_info import capture_build_info
from experiments.algorithm_research import validate_comparison

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = {'workspace': ROOT / 'logs/stage2-2/verification.sqlite3',
             'archive': ROOT / 'logs/stage2-4-1/release-benchmark.sqlite3'}


def connect_readonly(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True))


def database_snapshot(path):
    result = {}
    with connect_readonly(path) as db:
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            checksum, count = hashlib.sha256(), 0
            identifier = '"' + table.replace('"', '""') + '"'
            for row in db.execute('SELECT * FROM ' + identifier + ' ORDER BY rowid'):
                checksum.update(json.dumps(row, ensure_ascii=False, sort_keys=True).encode())
                count += 1
            result[table] = {'count': count, 'sha256': checksum.hexdigest()}
    return result


def protected_snapshot():
    return {name: database_snapshot(path) for name, path in PROTECTED.items()}


def trusted_builds():
    builds = {'local': capture_build_info()['runtime_source_sha256']}
    for name, port in [('backend', 8002), ('frontend_proxy', 5175)]:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/build', timeout=10) as response:
            builds[name] = json.load(response)['runtime_source_sha256']
    if len(set(builds.values())) != 1:
        raise ValueError('Local, 8002 and 5175 proxy sources do not match')
    return builds


def verify_archive(output):
    output = Path(output)
    entries = json.loads((output / 'raw-results.json').read_text(encoding='utf8'))['entries']
    manifest = json.loads((output / 'manifest.json').read_text(encoding='utf8'))
    database = output / 'research.sqlite3'
    before = database_snapshot(database)
    run_ids, frame_count = set(), 0
    with connect_readonly(database) as db:
        for e in entries:
            c = e['report']
            if validate_comparison(c):
                raise ValueError(f"Invalid comparison {c['id']}")
            stored = db.execute('SELECT record FROM delivery_comparisons WHERE id=?', (c['id'],)).fetchone()
            assert stored and json.loads(stored[0]) == c
            for result in c['result']:
                run_id = result['associated_run_id']
                assert run_id not in run_ids
                run_ids.add(run_id)
                raw = db.execute('SELECT record FROM delivery_runs WHERE id=?', (run_id,)).fetchone()
                assert raw
                record = json.loads(raw[0])
                assert record['events'] == result['events']
                assert record['archive_snapshot']['orders'] == result['orders']
                assert record['elapsed'] == result['metrics']['observed_sim_seconds']
                assert record['state'] == 'STOPPED'
                m = record['archive_snapshot']['metrics']
                for key in ('delivered', 'failed', 'rejected', 'accepted', 'on_time'):
                    assert m[key] == result['metrics'][key + '_count']
                frames = db.execute('SELECT seq,time,frame FROM delivery_run_frames WHERE run_id=? ORDER BY seq', (run_id,)).fetchall()
                assert frames and frames[0][1] == 0 and frames[-1][1] == record['elapsed']
                assert all(a[0] < b[0] and a[1] <= b[1] for a, b in zip(frames, frames[1:]))
                for seq, at, payload in frames:
                    frame = json.loads(payload)
                    assert frame['seq'] == seq and frame['time'] == at
                    for drone in frame['drones']:
                        assert all(math.isfinite(drone['position'][key]) for key in ('lon', 'lat', 'alt'))
                frame_count += len(frames)
        assert db.execute('SELECT COUNT(*) FROM delivery_runs').fetchone()[0] == len(run_ids)
        assert db.execute('SELECT COUNT(*) FROM delivery_comparisons').fetchone()[0] == len(entries)
    assert database_snapshot(database) == before
    for relative, expected in manifest['source_files'].items():
        assert hashlib.sha256((output / 'source' / relative).read_bytes()).hexdigest() == expected
    return {'comparisons_equal_after_reopen': len(entries), 'independent_run_archives': len(run_ids),
            'verified_history_frames': frame_count, 'read_only_database_unchanged': True,
            'frozen_source_copies_verified': len(manifest['source_files'])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    parser.add_argument('--protected-baseline', required=True)
    parser.add_argument('--check-services', action='store_true')
    args = parser.parse_args()
    baseline = json.loads(Path(args.protected_baseline).read_text(encoding='utf8'))
    after = protected_snapshot()
    assert after == baseline, 'An existing protected database changed'
    result = {**verify_archive(args.output), 'protected_tables_unchanged': True, 'protected_tables': after}
    if args.check_services:
        result['trusted_builds'] = trusted_builds()
    path = Path(args.output) / 'archive-verification.json'
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps({k: v for k, v in result.items() if k != 'protected_tables'}))


if __name__ == '__main__':
    main()
