"""Capacity evidence checks; never generates an over-limit flight or mutates history."""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import platform
import statistics
import sys
import zipfile

from experiments.verify_algorithm_research import database_snapshot
from experiments.verify_memory_study import export_semantics

ROOT=Path(__file__).resolve().parents[1]


def read(p):return json.loads(p.read_text(encoding='utf8'))
def save(p,value):p.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


def verify(out):
    expected={f'D{i:02}' for i in range(1,17)};proof=[];baseline=None
    for repeat in range(3):
        folder=out/f'u16-o120-r{repeat}';r=read(folder/'result.json');total=0
        db=folder/'run.sqlite3';before=database_snapshot(db)
        for line in (folder/'frames.jsonl').open(encoding='utf8'):
            frame=json.loads(line);ids=[d['id'] for d in frame['drones']]
            assert len(ids)==len(set(ids))==16 and set(ids)==expected
            for drone in frame['drones']:
                assert all(math.isfinite(drone['position'][k]) for k in ('lon','lat','alt'))
            total+=1
        assert total==r['frame_count']==1404
        exports=export_semantics(folder,r['run_id'])
        data=read(folder/'export.json')
        assert len(data['checkpoints'])==1404
        points={}
        for frame in data['checkpoints']:
            assert {d['id'] for d in frame['drones']}==expected
            for drone in frame['drones']:points[frame['seq'],drone['id']]=drone['position']
        with zipfile.ZipFile(folder/'export.zip') as archive:
            counts={};row_count=0
            for row in csv.DictReader(io.StringIO(archive.read('drone_trajectory.csv').decode('utf-8-sig'))):
                seq=int(row['frame_seq']);identity=row['drone_id'];point=points[(seq,identity)]
                assert (seq,identity) not in counts;counts[seq,identity]=1
                for column,axis in (('lon_deg','lon'),('lat_deg','lat'),('altitude_m','alt')):
                    assert float(row[column])==point[axis]
                row_count+=1
            assert row_count==22464
        signatures={k:r[k] for k in ('business_sha256','checkpoint_sha256','frame_sha256','archive_logical_bytes')}
        signatures['exports']=exports
        if baseline is None:baseline=signatures
        assert signatures==baseline
        assert database_snapshot(db)==before
        proof.append({'repeat':repeat,'trace':r['trace'],'all_frames_have_16_unique_ids':True,'frame_count':total,
            'trajectory_csv_rows':row_count,'csv_positions_equal_json':True,'db_unchanged':True,'semantic_signatures':signatures})
        save(folder/'capacity-export-proof.json',exports)
    b=read(out/'boundary-results.json')
    previous=ROOT/'logs/stage3-0-4-3-20261026-01/after-u16-o120-r0/result.json'
    historical=read(previous)
    current=read(out/'u16-o120-r0/result.json')
    for field in ('business_sha256','checkpoint_sha256','frame_sha256','archive_logical_bytes'):
        assert current[field]==historical[field],field
    assert [r['fleet'] for r in b]==[16,17,20]
    assert [r['http_status'] for r in b]==[200,422,422]
    assert all(r['simulation_executed'] is False and r['rejected_request_db_unchanged'] for r in b[1:])
    correctness=read(out/'correctness-results.json')
    assert len(correctness)==2 and correctness[0]['business_fingerprint']==correctness[1]['business_fingerprint']
    assert all(r['same_time_fault_order']==['F-a','F-b'] for r in correctness)
    correctness_frames=0
    import sqlite3
    for repeat in (0,1):
        path=out/f'correctness-{repeat}.sqlite3';before=database_snapshot(path)
        with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as db:
            for (payload,) in db.execute('SELECT frame FROM delivery_run_frames ORDER BY seq'):
                frame=json.loads(payload)
                assert len(frame['drones'])==16 and {d['id'] for d in frame['drones']}==expected
                if frame['state']=='RUNNING':
                    assert sum(frame['dispatch'][key] for key in ('available_drone_count','busy_drone_count','unavailable_drone_count'))==16
                correctness_frames+=1
        assert database_snapshot(path)==before
    parallel=read(out/'parallel-results.json')
    assert all(r['simultaneously_flying']==16 and r['delivered']==16 for r in parallel)
    originals=read(out/'protected-before.json');after={name:database_snapshot(ROOT/name) for name in originals}
    save(out/'protected-after.json',after);assert originals==after
    source=read(out/'source-before.json');source_after={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in source}
    save(out/'source-after.json',source_after);assert source==source_after
    environment=read(out/'environment-before.json')
    env_after={name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in environment}
    save(out/'environment-after.json',env_after);assert environment==env_after
    save(out/'integrity-proof.json',{'main_executions':3,'main_frames_checked':sum(p['frame_count'] for p in proof),
        'main_trajectory_rows_checked':sum(p['trajectory_csv_rows'] for p in proof),'correctness_frames_checked':correctness_frames,'proof':proof,
        'protected_db_count':len(originals),'environment_proxy_count':len(environment),'production_files_changed':[],
        'backend_capacity_17_20':'REJECTED_NOT_SIMULATED','prior_stage_same_scene_business_and_frames':True,'platform':platform.platform(),'python':sys.version})
    results=read(out/'measurement-results.json');clean=[r for r in results if not r['trace']]
    rows=[]
    for r in results:
        t=r['runtime'];rows.append({'trace':r['trace'],'wall_seconds':t['wall_seconds'],'cpu_seconds':t['cpu_seconds'],
            'current_working_set_bytes':t['end_memory']['current_working_set_bytes'],'peak_working_set_bytes':t['end_memory']['lifetime_peak_working_set_bytes'],
            'private_commit_bytes':t['end_memory']['private_commit_bytes'],'python_current_bytes':t['python_current_bytes'],
            'python_peak_bytes':t['python_peak_bytes'],'archive_logical_bytes':r['archive_logical_bytes'],'frames':r['frame_count']})
    with (out/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    save(out/'measurement-summary.json',{key:{'mean':statistics.mean(row[key] for row in rows[:2]),'min':min(row[key] for row in rows[:2]),'max':max(row[key] for row in rows[:2])}
        for key in ('wall_seconds','cpu_seconds','current_working_set_bytes','peak_working_set_bytes','private_commit_bytes')})
    print('PASS: 4212 frames, 67392 trajectory rows; existing DB/source/environment unchanged',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True)
    verify(Path(parser.parse_args().output).resolve())
