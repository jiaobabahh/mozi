"""Task42 paired same-stream search timing, with all prior data read-only."""
import argparse
import collections
import csv
from dataclasses import asdict
import gc
import hashlib
import json
from pathlib import Path
import platform
import statistics
import time

from algorithms.trajectory_conflicts import digest
from backend.multi_task_staggering import Context
from backend.zero_conflict_wait_optimization import CostPolicy,make_request,optimize
from experiments.run_multi_task_staggering import save,read
from experiments.run_residual_refinement import gzread,gzsave,SOURCE
from experiments.fixed_plan_pair_audit import audit_pairs

ROOT=Path('logs/stage3-1-4-8-zero-wait-efficiency-20261030-01')
PREVIOUS=Path('logs/stage3-1-4-7-residual-refinement-20261030-01')
BASELINE=Path('logs/stage3-1-4-6-multi-stagger-20261030-01/validated/dense-study/BASELINE-result.json')


def freeze(root):
    sources=[SOURCE,BASELINE,PREVIOUS/'dense-study/selected-result.json.gz',
        PREVIOUS/'dense-study/LOCAL_R2_025.json.gz',PREVIOUS/'dense-study/LOCAL_R2_023.json.gz']
    hashes=read(root/'protected-before.json')['sha256'];files=[]
    for p in sources:
        with p.open('rb') as f:h=hashlib.file_digest(f,'sha256').hexdigest()
        assert h==hashes[str(p.resolve())]
        files.append({'path':str(p),'sha256':h})
    declaration={'version':'task42-frozen-cost-study-v1','policy':asdict(CostPolicy()),'source_files':files,
        'paired_modes':['PLAIN','ACCELERATED'],'repeats':3,'execution_order':[['PLAIN','ACCELERATED'],['ACCELERATED','PLAIN'],['PLAIN','ACCELERATED']],
        'same_stream_rule':'Same raw72-proposal cap/3rounds, same operators, same candidateIDs; cache/prescreen must not change accepted decisions',
        'output_io':'No artifact I/O during timed optimize call; save compact trace and selected complete result afterwards',
        'hand_model_prediction':{'seed_waits_per_drone':[12,14,10,6,18,22,26,30,34,38,36,32,28,24,20,16,2,8,4,0],
            'explicit_grid_seconds':1,'grid2_lower_bound_seconds':760,
            'possible_three_suffix_reductions':[722,686,658],
            'example_final_waits_per_drone':[9,11,8,4,15,19,23,27,31,35,33,29,25,21,17,13,1,6,2,0],
            'assumptions':'Two equal20-task crossing waves, independent line minima and original fixed service/charge/resources. Predictions require complete replay; no forced acceptance or parameter tuning.'},
        'model_boundaries':'Same original route, 30s services, distance-only synthetic energy. No reduced samples or thresholds.'}
    save(root/'validation-design.json',declaration)


def run(root):
    design=read(root/'validation-design.json')
    for p in design['source_files']:
        with Path(p['path']).open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==p['sha256']
    data=read(SOURCE);before=digest(data);began=time.perf_counter()
    ctx=Context(data['original'],energy_parameters=data['request']['energy_model'])
    prep=time.perf_counter()-began
    baseline=read(BASELINE);seed=gzread(PREVIOUS/'dense-study/selected-result.json.gz')
    policy=CostPolicy(**design['policy']);q=make_request(ctx,seed,baseline,policy);save(root/'request.json',q)
    outdir=root/'paired-study';outdir.mkdir(exist_ok=False);records=[];decisions=[]
    for repeat,order in enumerate(design['execution_order'],1):
        for mode in order:
            timing={};gc.collect();value=optimize(ctx,seed,baseline,q,optimized=mode=='ACCELERATED',measurements=timing)
            assert value['status'] in ('IMPROVED','NO_IMPROVEMENT'),value['reasons']
            compact_value={k:v for k,v in value.items() if k!='selected'}
            compact_value['selected_candidate']=value['selected']['candidate']
            compact_value['selected_result_fingerprint']=value['selected']['result']['result_fingerprint']
            save(outdir/(mode+'-'+str(repeat)+'-trace.json'),compact_value)
            if repeat==1:gzsave(outdir/(mode+'-selected.json.gz'),value['selected'])
            records.append({'repeat':repeat,'mode':mode,'seconds':timing['total_seconds'],
                'decision_fingerprint':value['decision_fingerprint'],'counts':value['counts'],
                'best_found_position':value.get('best_found_position'),'stop_reason':value['stop_reason'],
                'wait_seconds':value['selected']['result']['metrics']['total_wait_seconds'],
                'delivery_delta_seconds':value['selected']['result']['metrics']['total_delivery_delta_seconds'],
                'result_fingerprint':value['result_fingerprint'],'selected_result_fingerprint':value['selected']['result']['result_fingerprint']})
            save(outdir/(mode+'-'+str(repeat)+'-measurements.json'),timing)
            print('paired',repeat,mode,round(timing['total_seconds'],3),'wait',records[-1]['wait_seconds'],value['counts'],flush=True)
            decisions.append(value['decision_fingerprint']);del value;gc.collect()
        assert records[-1]['decision_fingerprint']==records[-2]['decision_fingerprint']
    assert len(set(decisions))==1 and digest(data)==before
    for mode in ('PLAIN','ACCELERATED'):
        assert len({v['result_fingerprint'] for v in records if v['mode']==mode})==1,mode
    selected=gzread(outdir/'ACCELERATED-selected.json.gz')
    proof=audit_pairs(selected['result']['execution'],ctx.plan['detector_config'],end=ctx.plan['window']['end'])
    assert proof['status']=='PASS' and proof['pair_count']==190
    save(root/'selected-pair-audit.json',proof)
    save(root/'paired-summary.json',{'status':'PASS','same_stream_and_decisions':True,'records':records,
        'preparation_seconds':prep,'ordinary_execution_limits':ctx.limits,'python':platform.python_version(),
        'platform':platform.platform(),'processor':platform.processor(),'memory_probe':'NOT_RUN'})
    with (root/'paired-measurements.csv').open('x',encoding='utf8',newline='') as f:
        rows=[{**{k:v for k,v in r.items() if k!='counts'},**r['counts']} for r in records]
        fields=list(dict.fromkeys(k for r in rows for k in r));w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)


def protect(root):
    before=read(root/'protected-before.json')['sha256'];changed=[];after={}
    for name,want in before.items():
        with Path(name).open('rb') as f:got=hashlib.file_digest(f,'sha256').hexdigest()
        after[name]=got
        if got!=want:changed.append(name)
    old=read(PREVIOUS/'protection-final.json')
    save(root/'protection-final.json',{'status':'PASS' if not changed else 'FAIL','protected_count':len(before),
        'changed':changed,'database_count':sum(Path(p).suffix.lower() in ('.db','.sqlite','.sqlite3') for p in before),
        'environment_proxy_files':old['environment_proxy_files'],'after_sha256':after})
    assert not changed,changed
    print('PASS protected',len(before),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('command',choices=('freeze','run','protect'));p.add_argument('--root',type=Path,default=ROOT)
    a=p.parse_args();globals()[a.command](a.root)
