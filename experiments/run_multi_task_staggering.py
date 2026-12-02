"""Task40 isolated research runner; fresh directories, no DB/runtime access."""
import argparse
import collections
import copy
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
from backend import fixed_plan_replay as p0
from backend.multi_task_staggering import Context, SearchPolicy, search, fingerprint
from backend.unified_deconfliction import _controls
from backend.vertical_energy import canonical_original
from experiments.fixed_plan_pair_audit import audit_pairs
from experiments.multi_stagger_fixtures import fixture, declaration, TRUTHS

ROOT=Path('logs/stage3-1-4-6-multi-stagger-20261030-01')
OLD=Path('logs/stage3-1-4-4-robustness-20261029-01/encoding-corrected-inputs/dense_twenty.json')


def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf8') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False)


def read(path):return json.loads(Path(path).read_text(encoding='utf8'))


def freeze(root):
    design=declaration()
    assert hashlib.sha256(OLD.read_bytes()).hexdigest()==design['dense_source_sha256']
    save(root/'validation-design.json',design)
    rows=[]
    for name in TRUTHS:
        original,waits,truth=fixture(name)
        path=root/'frozen-inputs'/(name+'.json')
        save(path,{'original':original,'waits':waits,'manual_truth':truth})
        rows.append({'id':name,'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
    save(root/'frozen-manifest.json',{'cases':rows,'design_fingerprint':digest(design)})


def small(root):
    output=root/'small-study';output.mkdir(exist_ok=False);summary=[]
    manifest=read(root/'frozen-manifest.json')
    for spec in manifest['cases']:
        path=Path(spec['path']);assert hashlib.sha256(path.read_bytes()).hexdigest()==spec['sha256']
        inp=read(path);repeats=[]
        for repeat in range(3):
            before=digest(inp);began=time.perf_counter();times={}
            try:
                ctx=Context(inp['original']);b=ctx.evaluate(ctx.candidate({}),measurements=times.setdefault('baseline',{}))
                c=ctx.candidate(inp['waits']);v=ctx.evaluate(c,b,measurements=times.setdefault('candidate',{}))
                item={'baseline':b,'candidate':c,'result':v}
            except p0.Rejection as e:
                item={'classification':'UNVERIFIED','reasons':[{'code':e.code,'message':str(e)}]}
            assert digest(inp)==before
            repeats.append({'fingerprint':digest(item),'seconds':time.perf_counter()-began,'timing':times})
            if repeat==0:save(output/(spec['id']+'-result.json'),item)
            del item;gc.collect()
        assert len({r['fingerprint'] for r in repeats})==1,spec['id']
        view=read(output/(spec['id']+'-result.json'))
        summary.append({'case':spec['id'],'classification':view.get('result',view).get('classification'),
            'metrics':view.get('result',{}).get('metrics'),'repeats':repeats,'deterministic':True})
        print('small',spec['id'],summary[-1]['classification'],flush=True)
    save(output/'summary.json',summary)


def dense(root):
    design=read(root/'validation-design.json');assert hashlib.sha256(OLD.read_bytes()).hexdigest()==design['dense_source_sha256']
    data=read(OLD);before=digest(data);original=canonical_original(data['original'])
    began=time.perf_counter();ctx=Context(original,energy_parameters=data['request']['energy_model'])
    prep=time.perf_counter()-began
    # Read and validate the actual pinned old wait_first control; no fabricated
    # provenance or reuse of the old mixed speed/height ALL as a stagger control.
    waits,_,proof=_controls(data['request'],original,ctx.tasks,data['sources'])
    save(root/'dense-source.json',{'source':str(OLD),'source_sha256':design['dense_source_sha256'],
        'original_fingerprint':before,'canonical_original_fingerprint':digest(original),'context_fingerprint':ctx.context_hash,
        'plan_fingerprint':ctx.plan_hash,'resource_fingerprint':ctx.resources_hash,
        'a_only_waits':waits,'a_only_proof':proof,'preparation_seconds':prep,
        'model_scope':'Same bound baseline carrier; no speed or vertical controls; original explicit synthetic energy meter'})
    policy=SearchPolicy(**design['policy']);all_runs=[];all_timings=[];views=[]
    output=root/'dense-study';output.mkdir(exist_ok=False)
    for repeat in range(3):
        records=[]
        def record(label,c,value,timing):
            records.append({'candidate_id':label,'candidate_fingerprint':fingerprint(c),
                'result_fingerprint':value['result_fingerprint'],'classification':value['classification'],
                'metrics':value.get('metrics'),'timing':copy.deepcopy(timing),'reasons':value['reasons']})
            if repeat==0:save(output/(label+'-result.json'),{'candidate':c,'result':value})
            print('dense',repeat+1,label,value['classification'],value.get('metrics',{}).get('conflicts'),
                round(timing['total_seconds'],3),flush=True)
        began=time.perf_counter();result=search(ctx,policy,on_result=record);elapsed=time.perf_counter()-began
        baseline=result['baseline'];a_c=ctx.candidate(waits,candidate_id='A_ONLY_FROM_ARCHIVE');times={}
        a_only=ctx.evaluate(a_c,baseline,measurements=times);record('A_ONLY',a_c,a_only,times)
        selected=result['selected'];chosen=selected['result'] if selected else baseline
        comparison_a=None
        if chosen['execution'].get('conflict_analysis') and a_only['execution'].get('conflict_analysis'):
            from algorithms.predeparture_delay import _comparison
            comparison_a=_comparison(a_only['execution']['conflict_analysis'],chosen['execution']['conflict_analysis'])
        compact={k:v for k,v in result.items() if k not in ('baseline','selected')}
        compact.update(baseline_result_fingerprint=baseline['result_fingerprint'],
            selected_candidate=selected['candidate'] if selected else None,selected_result_fingerprint=chosen['result_fingerprint'],
            a_only_result_fingerprint=a_only['result_fingerprint'],comparison_to_a_only=comparison_a)
        save(output/('repeat-'+str(repeat+1)+'.json'),compact)
        all_runs.append({'result_fingerprint':result['result_fingerprint'],'seconds':elapsed,'stop_reason':result['stop_reason'],
            'selection_status':result.get('selection_status'),'candidate_count':result['search_evaluations'],
            'selected_id':selected['candidate']['candidate_id'] if selected else None})
        all_timings.append(records)
        views.append({k:v['metrics'] for k,v in [('BASELINE',baseline),('A_ONLY',a_only),('MULTI_STAGGER',chosen)]})
        if repeat==0:
            save(output/'selected-result.json',selected)
            audits={}
            for label,v in [('BASELINE',baseline),('A_ONLY',a_only),('MULTI_STAGGER',chosen)]:
                audits[label]=audit_pairs(v['execution'],ctx.plan['detector_config'],end=ctx.plan['window']['end'])
                assert audits[label]['status']=='PASS' and audits[label]['pair_count']==190
            save(output/'pair-audits.json',audits)
            save(output/'three-way-metrics.json',views[-1])
        del result,baseline,a_only,chosen,selected;gc.collect()
    assert len({r['result_fingerprint'] for r in all_runs})==1,all_runs
    assert digest(data)==before
    rows=[]
    for i,records in enumerate(all_timings,1):
        for rec in records:
            m=rec.get('metrics') or {};t=rec['timing']
            rows.append({'repeat':i,'candidate_id':rec['candidate_id'],'classification':rec['classification'],
                **{k:m.get(k) for k in ('conflicts','conflict_pair_seconds','conflict_pairs','unknown_pair_seconds','pairs',
                    'total_wait_seconds','total_delivery_delta_seconds','on_time_orders','completed_tasks','all_tasks','events','points','reservations','ledger_rows','ledger_complete')},
                **{k:t.get(k) for k in ('total_seconds','event_seconds','detector_seconds','intended_reference_seconds','executed_reference_seconds')},
                'result_fingerprint':rec['result_fingerprint']})
    with (output/'measurements.csv').open('x',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    save(output/'measurements.json',all_timings)
    save(output/'summary.json',{'runs':all_runs,'deterministic':True,'median_seconds':statistics.median(r['seconds'] for r in all_runs),
        'range_seconds':[min(r['seconds'] for r in all_runs),max(r['seconds'] for r in all_runs)],'three_way':views,
        'python':platform.python_version(),'platform':platform.platform(),'cpu':platform.processor(),
        'memory_probe':'NOT_RUN; previous tracemalloc30s limitation unchanged','ordinary_execution_budget':ctx.limits})


def protect(root):
    before=read(root/'protected-before.json')['sha256'];changes=[];after={}
    for name,want in before.items():
        path=Path(name);got=hashlib.file_digest(path.open('rb'),'sha256').hexdigest() if path.is_file() else None
        after[name]=got
        if got!=want:changes.append(name)
    db=[k for k in before if Path(k).suffix.lower() in ('.db','.sqlite','.sqlite3')]
    env=read(Path('logs/stage3-1-4-5-dense-attribution-20261029-01/protection-final.json'))['environment_proxy_files']
    save(root/'protection-final.json',{'status':'PASS' if not changes else 'FAIL','protected_count':len(before),
        'changes':changes,'database_count':len(db),'environment_proxy_files':env,'after_sha256':after})
    assert not changes,changes


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('command',choices=('freeze','small','dense','protect'));p.add_argument('--root',type=Path,default=ROOT)
    a=p.parse_args();globals()[a.command](a.root)
