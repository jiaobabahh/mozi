"""Verify isolated capacity API and archived exports without a browser claim."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import time
import urllib.error
import urllib.request
import zipfile

from backend.build_info import capture_build_info
from backend.delivery_runtime import DeliveryRun
from experiments.multi_uav_baseline import make_document
from experiments.performance_benchmark import freeze
from experiments.verify_algorithm_research import database_snapshot, connect_readonly

ROOT = Path(__file__).resolve().parents[1]


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf8')


def verify_files(folder, fleet):
    """All files are authentic stored exports, compared without recomputation."""
    doc = json.loads((folder/'export.json').read_bytes())
    ids = {d['id'] for d in doc['drones']}
    assert len(ids) == fleet
    assert all({d['id'] for d in frame['drones']} == ids for frame in doc['checkpoints'])
    with zipfile.ZipFile(folder/'export.zip') as archive:
        assert archive.testzip() is None
        assert json.loads(archive.read('experiment.json')) == doc
        manifest = json.loads(archive.read('manifest.json'))
        for name, meta in manifest['files'].items():
            raw = archive.read(name)
            assert len(raw) == meta['bytes'] and hashlib.sha256(raw).hexdigest() == meta['sha256']
        counts = {}
        for name in archive.namelist():
            if not name.endswith('.csv'):
                continue
            rows = list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
            counts[name] = len(rows)
            if name == 'drone_trajectory.csv':
                assert {row['drone_id'] for row in rows} == ids
                lookup = {(str(f['seq']), d['id']): (f, d) for f in doc['checkpoints'] for d in f['drones']}
                assert len(rows) == len(lookup)
                for row in rows:
                    frame, drone = lookup[(row['frame_seq'], row['drone_id'])]
                    assert float(row['sim_time_seconds']) == frame['time']
                    for column, key in [('lon_deg', 'lon'), ('lat_deg', 'lat'), ('altitude_m', 'alt')]:
                        assert float(row[column]) == drone['position'][key]
                    assert row['phase'] == drone['phase']
    return {'fleet': fleet, 'frames': len(doc['checkpoints']), 'trajectory_points': doc['trajectory']['point_count'],
            'csv_rows': counts, 'json_zip_semantics_equal': True, 'manifest_valid': True}


def api_verify(out, base):
    db = out/'acceptance.sqlite3'
    # This harness is restricted to the newly created stage database/backend.
    assert db.is_file() and base == 'http://127.0.0.1:8005'

    def request(path, body=None):
        req = urllib.request.Request(base+path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    builds = {'local': capture_build_info()}
    for label, port in [('new', 8005), ('old', 8004), ('old_proxy', 5177)]:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/build') as r:
            builds[label] = json.load(r)
    assert builds['new']['runtime_source_sha256'] == builds['local']['runtime_source_sha256']
    assert builds['old']['runtime_source_sha256'] == builds['old_proxy']['runtime_source_sha256']
    save(out/'verified-builds.json', builds)

    boundaries = []
    for size in (16, 17, 20, 21):
        doc = make_document(min(size, 20), 0)
        if size == 21:
            doc['drones'].append({**doc['drones'][0], 'id': 'D21'})
        before = database_snapshot(db)
        code, data = request('/api/delivery/scenarios', {'scenario': doc, 'request_id': f'capacity3046-boundary-{size}'})
        assert code == (422 if size == 21 else 200)
        if size == 21:
            assert database_snapshot(db) == before
        boundaries.append({'fleet': size, 'http_status': code, 'no_write_on_rejection': size == 21})
    record = DeliveryRun(114, 22, scenario=make_document(20, 0), recovery_enabled=True, dispatch_mode='rolling').export()
    record['checkpoint']['scene']['drones'].append({**record['checkpoint']['scene']['drones'][0], 'id': 'D21'})
    before = database_snapshot(db)
    code, data = request('/api/delivery/scenes/import', {'scene': record, 'request_id': 'capacity3046-import-21'})
    assert code == 422 and database_snapshot(db) == before
    save(out/'http-boundaries.json', {'scenario': boundaries, 'checkpoint_21': {'http_status': code, 'error': data, 'db_unchanged': True}})

    results = []
    for fleet in (16, 17, 20):
        count = 1 if fleet == 17 else 40
        spec = freeze(fleet, count, 42, 'normal')
        status, scene = request('/api/delivery/scenarios', {'scenario': spec['document'], 'request_id': f'capacity3046-api-scene-{fleet}'})
        assert status == 200
        status, run = request('/api/delivery/runs', {'scenario_id': scene['id'], 'order_count': 0,
            'request_id': f'capacity3046-api-run-{fleet}', 'dispatch_mode': 'rolling', 'recovery_enabled': True,
            'strategy': 'shortest', 'release_schedule': spec['release_schedule']})
        assert status == 200 and run['state'] == 'READY'
        run_id = run['id']; path = '/api/delivery/runs/'+run_id
        if fleet != 17:
            for fault in [{'id': 'F-pre', 'kind': 'DRONE_FAILURE', 'at': 20, 'drone_id': 'D01'},
                          {'id': 'F-onboard', 'kind': 'DRONE_FAILURE', 'at': 100, 'drone_id': 'D02'}]:
                assert request(path+'/faults', fault)[0] == 200
        started = time.perf_counter()
        status, initial = request(path+'/control', {'action': 'start', 'speed': 1})
        assert status == 200 and len(initial['drones']) == fleet
        assert len({d['id'] for d in initial['drones']}) == fleet
        active = [d for d in initial['drones'] if d.get('order_id')]
        assert len({d['order_id'] for d in active}) == len(active) == min(count, fleet)
        time.sleep(.15)
        _, moving = request(path)
        assert any(a['position'] != b['position'] for a, b in zip(initial['drones'], moving['drones']))
        _, paused = request(path+'/control', {'action': 'pause'})
        time.sleep(.2)
        _, still = request(path)
        for key in ('state', 'time', 'orders', 'drones', 'metrics'):
            assert paused[key] == still[key], key
        assert request(path+'/control', {'action': 'resume', 'speed': 120})[0] == 200
        for _ in range(240):
            _, final = request(path)
            if final['state'] == 'STOPPED':
                break
            time.sleep(.15)
        assert final['state'] == 'STOPPED' and final['end_reason'] == 'COMPLETED'
        expected = (1, 0, 0) if fleet == 17 else (39, 1, 1)
        assert tuple(final['metrics'][key] for key in ('delivered', 'failed', 'recovered_delivered_count')) == expected
        before = database_snapshot(db)
        for _ in range(2):
            _, same = request(path)
            assert same['time'] == final['time'] and same['drones'] == final['drones'] and same['metrics'] == final['metrics']
            assert request('/api/delivery/history/'+run_id)[0] == 200
            assert request('/api/delivery/history/'+run_id+'/frames?limit=1000')[0] == 200
            assert request('/api/delivery/history/'+run_id+'/events?limit=1000')[0] == 200
        folder = out/f'http-{fleet}'; folder.mkdir()
        for format in ('json', 'zip'):
            with urllib.request.urlopen(base+'/api/delivery/history/'+run_id+'/export?format='+format, timeout=60) as response:
                assert response.status == 200 and 'attachment' in response.headers['Content-Disposition']
                with (folder/('export.'+format)).open('wb') as file:
                    while chunk := response.read(65536): file.write(chunk)
        assert database_snapshot(db) == before
        doc = json.loads((folder/'export.json').read_bytes())
        assert len(doc['recovery']['decisions']) == (0 if fleet == 17 else 2)
        if fleet != 17:
            carried = [d for d in doc['recovery']['decisions'] if d['cargo']['state'] == 'ON_DRONE']
            assert len(carried) == 1 and not carried[0]['eligible']
        proof = verify_files(folder, fleet)
        proof.update({'run_id': run_id, 'metrics': final['metrics'], 'api_loop_wall_seconds': time.perf_counter()-started,
            'sim_seconds': final['time'], 'simultaneously_active': len(active), 'pause_frozen': True,
            'terminal_frozen': True, 'history_and_export_readonly': True, 'browser_download': 'NOT_VERIFIED'})
        save(folder/'terminal.json', final)
        results.append(proof); save(out/'http-results.json', results)
        print('API', fleet, run_id, final['time'], expected, flush=True)
    return results


def files_verify(out):
    results=[]
    for fleet, orders in ((16, 120), (17, 40), (20, 120)):
        for repeat in (0, 1):
            folder=out/f'u{fleet}-o{orders}-r{repeat}'
            before=database_snapshot(folder/'run.sqlite3')
            proof=verify_files(folder, fleet)
            doc=json.loads((folder/'export.json').read_bytes())
            with connect_readonly(folder/'run.sqlite3') as db:
                frames=[json.loads(row[0]) for row in db.execute('SELECT frame FROM delivery_run_frames ORDER BY seq')]
                assert len(frames)==len(doc['checkpoints'])
                for raw, exported in zip(frames, doc['checkpoints']):
                    assert raw['time']==exported['time'] and raw['seq']==exported['seq']
                    for source, target in zip(raw['drones'], exported['drones']):
                        for key,value in target.items():assert value==source[key],key
            assert before==database_snapshot(folder/'run.sqlite3')
            proof.update({'name':folder.name,'database_unchanged':True,'raw_coordinates_states_match':True})
            results.append(proof)
    save(out/'export-file-verification.json', results)
    previous=ROOT/'logs/stage3-0-4-3-20261026-01/after-u16-o120-r0/result.json'
    if previous.exists():
        a=json.loads(previous.read_text(encoding='utf8'))
        b=json.loads((out/'u16-o120-r0/result.json').read_text(encoding='utf8'))
        keys=('frame_count','frame_sha256','business_sha256','checkpoint_sha256','archive_logical_bytes')
        comparison={key:{'old':a[key],'new':b[key],'equal':a[key]==b[key]} for key in keys}
        assert all(v['equal'] for v in comparison.values())
        save(out/'legacy16-consistency.json',comparison)
    print('FILE VERIFICATION',len(results),sum(r['frames'] for r in results),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True)
    parser.add_argument('--mode',choices=('api','files'),required=True);args=parser.parse_args()
    out=Path(args.output).resolve()
    api_verify(out,'http://127.0.0.1:8005') if args.mode=='api' else files_verify(out)
