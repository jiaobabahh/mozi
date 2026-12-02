"""Task41 fresh-directory studies, with bounded-memory compressed evidence."""
import argparse
import collections
import copy
import csv
from dataclasses import asdict
import gc
import gzip
import hashlib
import json
from pathlib import Path
import platform
import statistics
import time

from algorithms.trajectory_conflicts import digest
from backend.multi_task_staggering import Context
from backend.residual_stagger_refinement import RefinePolicy,make_request,refine
from experiments.residual_refinement_fixtures import declaration,fixture,TRUTHS
from experiments.run_multi_task_staggering import save,read
from experiments.fixed_plan_pair_audit import audit_pairs

ROOT=Path('logs/stage3-1-4-7-residual-refinement-20261030-01')
PREVIOUS=Path('logs/stage3-1-4-6-multi-stagger-20261030-01')
SOURCE=Path('logs/stage3-1-4-4-robustness-20261029-01/encoding-corrected-inputs/dense_twenty.json')


def gzsave(path,value):
    # Incremental JSON encoding into gzip; never create a second full string.
    with gzip.open(path,'xt',encoding='utf8',compresslevel=1) as f:
        json.dump(value,f,ensure_ascii=False,allow_nan=False,separators=(',',':'))


def gzread(path):
    with gzip.open(path,'rt',encoding='utf8') as f:return json.load(f)


def freeze(root):
    d=declaration();d['policy']=asdict(RefinePolicy())
    manifest=read(PREVIOUS/'artifact-manifest.json');by_path={v['path']:v['sha256'] for v in manifest['files']}
    sources=[SOURCE,PREVIOUS/'validated/dense-study/BASELINE-result.json',
        PREVIOUS/'validated/dense-study/A_ONLY-result.json',PREVIOUS/'validated/dense-study/selected-result.json',
        PREVIOUS/'validated/dense-source.json']
    files=[]
    for path in sources:
        with path.open('rb') as f:sha=hashlib.file_digest(f,'sha256').hexdigest()
        expected=by_path.get(str(path.resolve()))
        if path==SOURCE:expected=read(PREVIOUS/'validated/dense-source.json')['source_sha256']
        assert sha==expected,str(path)
        files.append({'path':str(path),'sha256':sha})
    d['source_files']=files
    save(root/'validation-design.json',d)
    entries=[]
    for name in TRUTHS:
        original=fixture(name);path=root/'frozen-inputs'/(name+'.json');save(path,original)
        entries.append({'case':name,'path':str(path),'input_fingerprint':digest(original)})
    save(root/'frozen-manifest.json',{'design_fingerprint':digest(d),'files':entries})


def small(root):
    output=root/'small-study';output.mkdir(exist_ok=False);summary=[]
    for entry in read(root/'frozen-manifest.json')['files']:
        original=read(entry['path']);assert digest(original)==entry['input_fingerprint'];runs=[]
        for repeat in range(3):
            ctx=Context(original);c=ctx.candidate({},candidate_id='FROZEN_SEED')
            baseline={'candidate':c,'result':ctx.evaluate(c)};seed=copy.deepcopy(baseline)
            q=make_request(ctx,seed,baseline,RefinePolicy());timing={}
            def record(candidate,row,view,times):
                if repeat==0:gzsave(output/(entry['case']+'-'+candidate['candidate_id']+'.json.gz'),
                    {'candidate':candidate,'result':row,'search_entry':view})
            value=refine(ctx,seed,baseline,q,measurements=timing,on_result=record)
            if repeat==0:
                save(output/(entry['case']+'-request.json'),q)
                gzsave(output/(entry['case']+'-result.json.gz'),value)
            runs.append({'result_fingerprint':value['result_fingerprint'],'seconds':timing['total_seconds'],
                'status':value['status'],'stop_reason':value['stop_reason'],'evaluated':value['unique_evaluations'],
                'selected_conflicts':value['selected']['result']['metrics']['conflicts'],
                'selected_wait_seconds':value['selected']['result']['metrics']['total_wait_seconds']})
            assert digest(original)==entry['input_fingerprint'];del value;gc.collect()
        assert len({v['result_fingerprint'] for v in runs})==1,entry['case']
        summary.append({'case':entry['case'],'runs':runs,'deterministic':True})
        print('small',entry['case'],runs[0]['stop_reason'],runs[0]['selected_conflicts'],flush=True)
    save(output/'summary.json',summary)


def dense(root):
    design=read(root/'validation-design.json')
    for item in design['source_files']:
        with Path(item['path']).open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==item['sha256']
    source=read(SOURCE);before=digest(source);began=time.perf_counter()
    ctx=Context(source['original'],energy_parameters=source['request']['energy_model'])
    preparation=time.perf_counter()-began
    old=PREVIOUS/'validated/dense-study';baseline=read(old/'BASELINE-result.json');seed=read(old/'selected-result.json')
    policy=RefinePolicy(**design['policy']);q=make_request(ctx,seed,baseline,policy)
    save(root/'dense-request.json',q)
    outdir=root/'dense-study';outdir.mkdir(exist_ok=False);runs=[];timings=[];views=[]
    for repeat in range(3):
        measurements={};records=[]
        def record(c,row,entry,timing):
            if repeat==0:gzsave(outdir/(c['candidate_id']+'.json.gz'),{'candidate':c,'result':row,'search_entry':entry})
            records.append({'candidate_id':c['candidate_id'],'timing':timing})
            m=row.get('metrics') or {}
            print('dense',repeat+1,c['candidate_id'],entry['move'],row['classification'],
                m.get('conflicts'),m.get('total_wait_seconds'),round(timing['total_seconds'],3),flush=True)
        value=refine(ctx,seed,baseline,q,measurements=measurements,on_result=record)
        assert value['status'] in ('IMPROVED','NO_IMPROVEMENT'),value['reasons']
        if repeat==0:
            gzsave(outdir/'full-search.json.gz',value)
            gzsave(outdir/'selected-result.json.gz',value['selected'])
            save(outdir/'selected-pair-audit.json',audit_pairs(value['selected']['result']['execution'],ctx.plan['detector_config'],end=ctx.plan['window']['end']))
        chosen=value['selected'];m=chosen['result']['metrics']
        runs.append({'result_fingerprint':value['result_fingerprint'],'status':value['status'],'stop_reason':value['stop_reason'],
            'candidate_count':value['unique_evaluations'],'selected_candidate_fingerprint':chosen['candidate']['payload_fingerprint'],
            'selected_result_fingerprint':chosen['result']['result_fingerprint'],
            'selected_conflicts':m['conflicts'],'selected_wait_seconds':m['total_wait_seconds'],
            'seconds':measurements['total_seconds'],'binding_seconds':measurements['binding_seconds']})
        if repeat==0:
            for entry in value['evaluated']:
                metric=entry.get('metrics') or {}
                views.append({'candidate_id':entry['candidate_id'],'classification':entry['classification'],
                    'hard_constraints_pass':entry['hard_constraints_pass'],'round':entry['round'],
                    'move':entry['move'],'candidate_fingerprint':entry['candidate_fingerprint'],
                    'result_fingerprint':entry['result_fingerprint'],'reasons':entry['reasons'],**metric,
                    'new_vs_seed':entry['comparison_to_seed']['new_event_count'] if entry['comparison_to_seed'] else None,
                    'removed_vs_seed':entry['comparison_to_seed']['eliminated_event_count'] if entry['comparison_to_seed'] else None,
                    'pareto':entry['candidate_fingerprint'] in value['pareto_candidate_fingerprints']})
            save(outdir/'candidate-summary.json',views)
        timings.append(measurements)
        del value,chosen;gc.collect()
    assert len({v['result_fingerprint'] for v in runs})==1,runs
    assert digest(source)==before
    save(outdir/'summary.json',{'runs':runs,'deterministic':True,'median_seconds':statistics.median(r['seconds'] for r in runs),
        'range_seconds':[min(r['seconds'] for r in runs),max(r['seconds'] for r in runs)],'preparation_seconds':preparation,
        'python':platform.python_version(),'platform':platform.platform(),'processor':platform.processor(),
        'ordinary_limits':ctx.limits,'memory_probe':'NOT_RUN'})
    save(outdir/'measurements.json',timings)
    measurement_rows=[]
    for index,t in enumerate(timings,1):
        for candidate,view in zip(t['candidates'],views):
            assert candidate['candidate_id']==view['candidate_id']
            measurement_rows.append({'repeat':index,**candidate,**{k:view.get(k) for k in ('classification','conflicts',
                'conflict_pair_seconds','conflict_pairs','unknown_pair_seconds','total_wait_seconds','total_delivery_delta_seconds',
                'completed_tasks','on_time_orders','pairs','points','events','ledger_rows','new_vs_seed','removed_vs_seed','pareto')}})
    with (outdir/'measurements.csv').open('x',encoding='utf8',newline='') as f:
        fields=list(dict.fromkeys(k for row in measurement_rows for k in row));w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(measurement_rows)


def protect(root):
    before=read(root/'protected-before.json')['sha256'];after={};changed=[]
    for name,want in before.items():
        path=Path(name)
        with path.open('rb') as f:after[name]=hashlib.file_digest(f,'sha256').hexdigest()
        if after[name]!=want:changed.append(name)
    old=read(PREVIOUS/'protection-final.json');db=[k for k in before if Path(k).suffix.lower() in ('.db','.sqlite','.sqlite3')]
    save(root/'protection-final.json',{'status':'PASS' if not changed else 'FAIL','protected_count':len(before),
        'changed':changed,'database_count':len(db),'environment_proxy_files':old['environment_proxy_files'],'after_sha256':after})
    assert not changed,changed
    print('PASS protected',len(before),'databases',len(db),'env/proxy',len(old['environment_proxy_files']),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('command',choices=('freeze','small','dense','protect'));p.add_argument('--root',type=Path,default=ROOT)
    a=p.parse_args();globals()[a.command](a.root)
