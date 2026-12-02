"""Audit frozen-source memory observations and full historical semantics."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
import urllib.request
import zipfile

from backend.delivery_store import DeliveryStore
from backend.build_info import capture_build_info
from experiments.snapshot_optimization import checksum,semantic,Measurements,SQLProbe
from experiments.verify_algorithm_research import database_snapshot

ROOT=Path(__file__).resolve().parents[1]


def read(path):return json.loads(path.read_text(encoding='utf8'))
def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


def export_semantics(folder,run_id):
    data=read(folder/'export.json')
    proof={'json':checksum(semantic(data,run_id)),'csv':{}}
    with zipfile.ZipFile(folder/'export.zip') as archive:
        assert archive.testzip() is None
        assert json.loads(archive.read('experiment.json'))==data
        proof['members']=archive.namelist()
        for name in archive.namelist():
            if not name.endswith('.csv'):continue
            # Preserve headers and row order. Only real UTC and per-run UUID
            # are normalized, never business timestamps or coordinate values.
            reader=csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig')))
            digest=hashlib.sha256();digest.update(json.dumps(reader.fieldnames).encode());count=0
            for row in reader:
                for key,value in row.items():
                    if key.endswith('_utc') and value:row[key]='<wall-clock>'
                    elif key.endswith('_json') and value:row[key]=semantic(json.loads(value),run_id)
                    else:row[key]=semantic(value,run_id)
                digest.update(json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode());count+=1
            proof['csv'][name]={'rows':count,'sha256':digest.hexdigest()}
    return proof


def verify(out):
    index=read(out/'before-index.json')+read(out/'after-index.json')+read(out/'controls-index.json')
    results=[];rows=[];reference={};pair=[];total_frames=0
    for entry in index:
        folder=out/entry['name'];r=read(folder/'result.json');results.append({**entry,**r})
        assert Path(r['source_file']).resolve()==(out/'source'/entry['variant']/'backend/delivery_runtime.py').resolve()
        runtime=r['runtime'];m=runtime['end_memory']
        row={**entry,'wall_seconds':runtime['wall_seconds'],'cpu_seconds':runtime['cpu_seconds'],
             'start_working_set_bytes':runtime['start_memory']['current_working_set_bytes'],
             'end_working_set_bytes':m['current_working_set_bytes'],'peak_working_set_bytes':m['lifetime_peak_working_set_bytes'],
             'private_commit_bytes':m['private_commit_bytes'],'python_peak_bytes':runtime['python_peak_bytes'],
             'python_main_peak_bytes':runtime['python_main_peak_bytes'],'python_current_bytes':runtime['python_current_bytes'],
             'frames':r['frame_count'],'archive_bytes':r['archive_logical_bytes'],'sim_seconds':runtime['sim_seconds'],
             'steps_per_wall_second':runtime['steps']/runtime['wall_seconds'],
             'json_seconds':runtime['json_dumps']['wall_seconds']}
        for label in ('sqlite_execute','sqlite_executemany','sqlite_transaction_exit'):
            row[label+'_seconds']=runtime['sql_native'][label]['wall_seconds']
        rows.append(row)
        assert r['natural_clock_frozen'] and r['restored_metrics_equal']
        # Re-read/export only after all memory measurements; validation objects
        # never contaminate runtime peaks. Constructor opens only this new DB.
        before=database_snapshot(folder/'run.sqlite3');store=DeliveryStore(folder/'run.sqlite3')
        reads=Measurements();reads.active=True;store.db=SQLProbe(store.db,reads)
        try:
            store.history_list();detail=store.history_detail(r['run_id'])
            store.history_list();assert store.history_detail(r['run_id'])==detail
            saved=store.get(r['run_id'])
            assert checksum(semantic(saved,r['run_id']))==r['checkpoint_sha256']
            count=0;last=-1
            for line in (folder/'frames.jsonl').open(encoding='utf8'):
                frame=json.loads(line);assert frame['time']>=last;last=frame['time'];count+=1
            assert count==r['frame_count'] and last==runtime['sim_seconds']
            proof=export_semantics(folder,r['run_id'])
        finally:store.close()
        assert database_snapshot(folder/'run.sqlite3')==before
        write(folder/'readonly-query-measurement.json',{'calls':reads.values,
            'note':'Post-run verification: two list/detail calls plus get on warm OS cache; native execute timing, not physical disk I/O. Excluded from runtime memory.'})
        write(folder/'export-proof.json',proof)
        cell=(entry['fleet'],entry['orders'])
        exact={k:r[k] for k in ('business_sha256','checkpoint_sha256','frame_sha256','frame_count','archive_logical_bytes')}
        exact['exports']=proof
        if cell not in reference:reference[cell]=(entry['name'],exact)
        name,expected=reference[cell]
        assert exact==expected,(entry['name'],'Business/history/export semantic mismatch')
        pair.append({'name':entry['name'],'reference':name,'exact_business_frames_checkpoint_export':True,'history_reads_db_unchanged':True})
        total_frames+=count
        print('VERIFIED',entry['name'],count,flush=True)
    with (out/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    summary=[]
    for f,n in ((5,20),(10,60),(16,120)):
        cell={'fleet':f,'orders':n,'seed':42,'technical_repeats':2}
        for variant in ('before','after'):
            primary_repeats=(0,1) if f==16 and variant=='after' else (3,4)
            selected=[r for r in rows if r['variant']==variant and r['fleet']==f and not r['trace'] and r['repeat'] in primary_repeats]
            assert len(selected)==2
            cell[variant]={k:{'mean':statistics.mean(r[k] for r in selected),'min':min(r[k] for r in selected),'max':max(r[k] for r in selected)}
                           for k in ('wall_seconds','cpu_seconds','start_working_set_bytes','end_working_set_bytes','peak_working_set_bytes','private_commit_bytes','archive_bytes','steps_per_wall_second','json_seconds','sqlite_execute_seconds','sqlite_executemany_seconds','sqlite_transaction_exit_seconds')}
        summary.append(cell)
    write(out/'raw-results.json',results);write(out/'summary.json',summary)
    phases=[]
    for r in results:
        for label in dict.fromkeys(p['phase'] for p in r['phases']):
            selected=[p for p in r['phases'] if p['phase']==label]
            phases.append({'name':r['name'],'variant':r['variant'],'trace':r['trace'],'phase':label,'calls':len(selected),
                'wall_seconds':sum(p['wall_seconds'] for p in selected),'cpu_seconds':sum(p['cpu_seconds'] for p in selected),
                'sampled_working_set_peak_bytes':max(p['sampled_working_set_peak_bytes'] for p in selected),
                'python_peak_bytes':max(p['python_peak_bytes'] for p in selected) if r['trace'] else None,
                'python_transient_above_entry_bytes':max(p['python_transient_above_entry_bytes'] for p in selected) if r['trace'] else None})
    with (out/'phase-measurements.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=list(phases[0]));writer.writeheader();writer.writerows(phases)
    write(out/'paired-proof.json',{'executions':len(results),'frames_checked':total_frames,'checks':pair})
    manifests={v:read(out/f'source-{v}-manifest.json') for v in ('before','after')}
    changed=[k for k in manifests['before'] if manifests['before'][k]!=manifests['after'][k]]
    assert changed==['backend/delivery_store.py'],changed
    for variant,manifest in manifests.items():
        for name,expected in manifest.items():assert hashlib.sha256((out/'source'/variant/name).read_bytes()).hexdigest()==expected
    write(out/'source-proof.json',{'changed_product_files':changed,'common_harness_sha256':hashlib.sha256((ROOT/'experiments/memory_benchmark.py').read_bytes()).hexdigest()})
    baseline=read(out/'protected-before.json');after={name:database_snapshot(ROOT/name) for name in baseline}
    write(out/'protected-after.json',after);assert after==baseline
    env=read(out/'environment-before.json')
    env_after={name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in env}
    assert env==env_after;write(out/'environment-after.json',env_after)
    builds={'local':capture_build_info()['runtime_source_sha256']}
    for name,port in (('latest_backend',8004),('latest_frontend',5177)):
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/build',timeout=10) as response:builds[name]=json.load(response)['runtime_source_sha256']
    write(out/'verification.json',{'original_databases':len(baseline),'original_environment_proxy_files':len(env),'frames_checked':total_frames,
        'builds':builds,'platform':platform.platform(),'python':sys.version,'sqlite':sqlite3.sqlite_version,
        'note':'Current services intentionally untouched; frozen after worker source proves this round. No browser-memory/FPS claim.'})


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True)
    verify(Path(parser.parse_args().output).resolve())
