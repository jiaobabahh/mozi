"""Paired frozen-source experiments; no scheduler or storage format changes here."""
import argparse
import contextlib
import cProfile
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import pstats
import shutil
import sqlite3
import statistics
import subprocess
import sys
import time
from unittest.mock import patch
import zipfile

from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore, HistoryExportLimit
from backend.experiment_export import build_export
from experiments.performance_benchmark import execute, freeze, write_json
from experiments.verify_algorithm_research import database_snapshot

ROOT=Path(__file__).resolve().parents[1]
CELLS=((5,20),(10,60),(16,120))
SEEDS=(42,137,2026)
ALLOWED_CHANGES={'backend/delivery_runtime.py','backend/delivery_recording.py','backend/delivery_store.py'}


def semantic(value, run_id):
    """Normalize identity and real UTC only; retain simulated created/ended times."""
    if isinstance(value,dict):
        return {k:('<wall-clock>' if (k in ('created_at','started_at','ended_at','saved_at','recovered_at') or k.endswith('_utc'))
                       and isinstance(v,str) and 'T' in v else semantic(v,run_id)) for k,v in value.items()}
    if isinstance(value,list):return [semantic(v,run_id) for v in value]
    return '<run-id>' if isinstance(value,str) and value==run_id else value


def checksum(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()


class Measurements:
    def __init__(self):self.active=False;self.values={}
    def timed(self,name,callback,*args,**kwargs):
        if not self.active:return callback(*args,**kwargs)
        before=time.perf_counter()
        try:return callback(*args,**kwargs)
        finally:
            row=self.values.setdefault(name,{'calls':0,'wall_seconds':0.0})
            row['calls']+=1;row['wall_seconds']+=time.perf_counter()-before


class SQLProbe:
    """Time actual SQLite calls/commit, excluding Python JSON preparation."""
    def __init__(self,connection,measure):self.connection=connection;self.measure=measure
    def execute(self,*args,**kwargs):return self.measure.timed('sqlite_execute',self.connection.execute,*args,**kwargs)
    def executemany(self,*args,**kwargs):return self.measure.timed('sqlite_executemany',self.connection.executemany,*args,**kwargs)
    def __enter__(self):self.connection.__enter__();return self
    def __exit__(self,*args):return self.measure.timed('sqlite_transaction_exit',self.connection.__exit__,*args)
    def __getattr__(self,name):return getattr(self.connection,name)


def worker(input_path, output, profiled=False):
    output=Path(output);measure=Measurements();profile=cProfile.Profile() if profiled else None
    init_run,init_store,save,dumps=DeliveryRun.__init__,DeliveryStore.__init__,DeliveryStore.save,json.dumps
    def start(self,*args,**kwargs):
        measure.active=True
        if profile:profile.enable()
        return init_run(self,*args,**kwargs)
    def store_init(self,*args,**kwargs):
        init_store(self,*args,**kwargs);self.db=SQLProbe(self.db,measure)
    def save_run(self,run,*args,**kwargs):
        result=save(self,run,*args,**kwargs)
        if run.state=='STOPPED':
            if profile:profile.disable()
            measure.active=False
        return result
    def encode(*args,**kwargs):return measure.timed('json_dumps',dumps,*args,**kwargs)
    with patch.object(DeliveryRun,'__init__',start),patch.object(DeliveryStore,'__init__',store_init),\
            patch.object(DeliveryStore,'save',save_run),patch('json.dumps',encode):
        result=execute(json.loads(Path(input_path).read_text(encoding='utf8')),output,max_wall=180,max_memory_mb=768)
    assert result['completion_status']=='COMPLETED',result['completion_status']
    result.update(component_measurements=measure.values,cprofile_enabled=profiled,
                  source_root=str(ROOT),source_files={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ALLOWED_CHANGES})
    if profile:
        profile.dump_stats(output/'components.pstats')
        stats=pstats.Stats(profile)
        components={}
        for (filename,line,function),(primitive,calls,own,cumulative,callers) in stats.stats.items():
            if (filename.endswith('copy.py') and function=='deepcopy') or (function in ('_snapshot_current','to_record','_record_for_storage','_record_payload','capture','dumps')):
                components[f'{Path(filename).name}:{function}']={'primitive_calls':primitive,'calls':calls,
                    'own_seconds':own,'cumulative_seconds':cumulative}
        result['profile_components']=components
        with (output/'components.txt').open('w',encoding='utf8') as file:pstats.Stats(profile,stream=file).strip_dirs().sort_stats('cumulative').print_stats(40)
    archive=output/'run.sqlite3';before=database_snapshot(archive)
    db=sqlite3.connect(archive.resolve().as_uri()+'?mode=ro',uri=True)
    try:
        record=json.loads(db.execute('SELECT record FROM delivery_runs').fetchone()[0])
        frames=[json.loads(row[0]) for row in db.execute('SELECT frame FROM delivery_run_frames ORDER BY seq')]
    finally:db.close()
    result['checkpoint_semantic_sha256']=checksum(semantic(record,result['associated_run_id']))
    result['all_frames_semantic_sha256']=checksum(frames)
    with (output/'frames.jsonl').open('w',encoding='utf8') as file:
        for frame in frames:file.write(json.dumps(frame,ensure_ascii=False,sort_keys=True,separators=(',',':'))+'\n')
    store=DeliveryStore(archive)
    export_proof={}
    try:
        for format in ('json','zip'):
            artifact=None
            try:
                artifact=build_export(store,result['associated_run_id'],format)
                with (output/f'export.{format}').open('wb') as file:
                    for chunk in artifact.chunks():file.write(chunk)
                if format=='json':
                    exported=json.loads((output/'export.json').read_bytes())
                    export_proof[format]={'status':'PASS','semantic_sha256':checksum(semantic(exported,result['associated_run_id'])),
                                          'bytes':artifact.size}
                else:
                    with zipfile.ZipFile(output/'export.zip') as z:
                        assert z.testzip() is None
                        assert json.loads(z.read('experiment.json'))==exported
                        csv_hashes={}
                        for name in z.namelist():
                            if not name.endswith('.csv'):continue
                            rows=list(csv.DictReader(io.StringIO(z.read(name).decode('utf-8-sig'))))
                            for row in rows:
                                for k,v in row.items():
                                    if k.endswith('_utc') and v:row[k]='<wall-clock>'
                                    elif k.endswith('_json') and v:row[k]=semantic(json.loads(v),result['associated_run_id'])
                                    else:row[k]=semantic(v,result['associated_run_id'])
                            csv_hashes[name]=checksum(rows)
                        export_proof[format]={'status':'PASS','bytes':artifact.size,'csv_semantic_sha256':csv_hashes}
            except HistoryExportLimit as error:export_proof[format]={'status':'BOUNDED_LIMIT','reason':str(error)}
            finally:
                if artifact:artifact.close()
    finally:store.close()
    assert before==database_snapshot(archive)
    result['exports']=export_proof
    write_json(output/'result.json',result)


def freeze_sources(output):
    output=Path(output);old=json.loads((output/'baseline-source-manifest.json').read_text())
    for name in old:
        target=output/'source'/'optimized'/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/name,target)
    changed=[name for name,sha in old.items() if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=sha]
    assert set(changed)==ALLOWED_CHANGES,changed
    for variant in ('baseline','optimized'):
        shutil.copy2(Path(__file__),output/'source'/variant/'experiments/snapshot_optimization.py')
    write_json(output/'source-diff.json',{'changed_runtime_files':sorted(changed),
        'common_harness_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'optimized_manifest':{name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in old}})


def compare(output):
    output=Path(output);index=json.loads((output/'run-index.json').read_text(encoding='utf8'))
    pairs=[];rows=[];deterministic={}
    for item in index:
        result=json.loads((output/item['name']/'result.json').read_text(encoding='utf8'))
        item['result']=result
        key=item['fleet'],item['orders'],item['seed'],item['variant']
        observed=(result['business_fingerprint'],result['all_frames_semantic_sha256'])
        assert key not in deterministic or deterministic[key]==observed,('Repeat mismatch',item['name'])
        deterministic[key]=observed
        row={**{k:v for k,v in item.items() if k!='result'},
             **{k:result[k] for k in ('wall_seconds','cpu_seconds','os_peak_working_set_bytes','history_logical_bytes',
                'history_frame_count','steps_per_wall_second','sim_seconds_per_wall_second','business_fingerprint','all_frames_semantic_sha256')},
             **{f'{k}_{field}':v for k,r in result['component_measurements'].items() for field,v in r.items()}}
        rows.append(row)
    for item in index:
        if item['variant']!='baseline':continue
        other=next(i for i in index if i['variant']=='optimized' and all(i[k]==item[k] for k in ('fleet','orders','seed','repeat','profile')))
        a,b=item['result'],other['result']
        for key in ('input_fingerprint','business_fingerprint','checkpoint_semantic_sha256','all_frames_semantic_sha256'):
            assert a[key]==b[key],(item['name'],key)
        assert a['metrics']==b['metrics'] and a['history_frame_count']==b['history_frame_count']
        for format in ('json','zip'):
            ea,eb=a['exports'][format],b['exports'][format]
            assert ea['status']==eb['status']
            # Reparse original JSON with the analysis-time UTC whitelist. The
            # frozen measuring worker's earlier hash may include *_utc values;
            # never alter its raw result or confuse real dates with sim time.
            if format=='json' and ea['status']=='PASS':
                left=json.loads((output/item['name']/'export.json').read_bytes())
                right=json.loads((output/other['name']/'export.json').read_bytes())
                assert semantic(left,a['associated_run_id'])==semantic(right,b['associated_run_id'])
            for key in ('csv_semantic_sha256',):
                assert ea.get(key)==eb.get(key),(item['name'],format,key)
        pairs.append({'baseline':item['name'],'optimized':other['name'],'fleet':item['fleet'],'orders':item['orders'],
            'seed':item['seed'],'repeat':item['repeat'],'profile':item['profile'],
            'baseline_wall_seconds':a['wall_seconds'],'optimized_wall_seconds':b['wall_seconds'],
            'observed_speedup':a['wall_seconds']/b['wall_seconds'],
            'business_checkpoint_frames_exports_equal':True})
    write_json(output/'raw-results.json',{'entries':index})
    write_json(output/'paired-checks.json',pairs)
    write_json(output/'analysis-source.json',{'sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'export_comparison':'Reparse archived JSON; normalize exact run ID and real UTC strings only. Original measuring hashes and files retained.'})
    fields=list(dict.fromkeys(k for row in rows for k in row))
    with (output/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=fields);writer.writeheader();writer.writerows(rows)
    summary=[]
    for fleet,count in CELLS:
        group=[p for p in pairs if not p['profile'] and p['fleet']==fleet]
        a=[p['baseline_wall_seconds'] for p in group];b=[p['optimized_wall_seconds'] for p in group]
        summary.append({'fleet':fleet,'orders':count,'seeds':len({p['seed'] for p in group}),
            'technical_repetitions_per_seed':2,'pairs':len(group),'baseline_mean_seconds':statistics.mean(a),
            'baseline_min_seconds':min(a),'baseline_max_seconds':max(a),'baseline_sample_sd_seconds':statistics.stdev(a),
            'optimized_mean_seconds':statistics.mean(b),'optimized_min_seconds':min(b),'optimized_max_seconds':max(b),
            'optimized_sample_sd_seconds':statistics.stdev(b),'ratio_of_means':statistics.mean(a)/statistics.mean(b)})
    write_json(output/'summary.json',summary)
    print(json.dumps(summary),flush=True)


def batch(output):
    output=Path(output).resolve()
    if (output/'run-index.json').exists():raise FileExistsError('Measurements already exist; use --compare-only or a new prepared directory')
    freeze_sources(output)
    cases=[]
    for fleet,count in CELLS:
        for seed in SEEDS:
            for repeat in (0,1):
                for variant in (('baseline','optimized') if repeat==0 else ('optimized','baseline')):
                    cases.append((fleet,count,seed,repeat,variant,False))
    cases += [(10,60,42,2,v,True) for v in ('baseline','optimized')]
    start=time.perf_counter();index=[]
    for fleet,count,seed,repeat,variant,profile in cases:
        if time.perf_counter()-start>1800:raise RuntimeError('Total measurement budget exhausted; partial runs retained')
        name=f'u{fleet}-o{count}-s{seed}-r{repeat}-{variant}';source=output/'source'/variant
        spec=freeze(fleet,count,seed,'recovery');input_path=output/(f'{name}-input.json');write_json(input_path,spec)
        command=[sys.executable,'-m','experiments.snapshot_optimization','--worker',str(input_path),
                 '--output',str(output/name)]
        if profile:command.append('--profile')
        env=dict(os.environ,PYTHONPATH=str(source)+';'+str(source/'backend'))
        with (output/(name+'.log')).open('wb') as log:
            result=subprocess.run(command,cwd=source,env=env,stdout=log,stderr=subprocess.STDOUT,
                                  timeout=min(195,max(1,1800-(time.perf_counter()-start))))
        if result.returncode:raise RuntimeError(f'{name} failed; see retained log')
        index.append({'name':name,'fleet':fleet,'orders':count,'seed':seed,'repeat':repeat,'variant':variant,'profile':profile})
        write_json(output/'run-index.json',index)
        measured=json.loads((output/name/'result.json').read_text(encoding='utf8'))
        print(json.dumps({'case':name,'wall_seconds':measured['wall_seconds']}),flush=True)
    compare(output)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',required=True)
    parser.add_argument('--worker');parser.add_argument('--profile',action='store_true');parser.add_argument('--compare-only',action='store_true')
    args=parser.parse_args()
    if args.worker:worker(args.worker,args.output,args.profile)
    elif args.compare_only:compare(args.output)
    else:batch(args.output)
