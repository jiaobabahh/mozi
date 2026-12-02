"""Freeze first, then run the unchanged eight-method engine on new inputs."""
import argparse
import collections
import copy
import csv
import hashlib
import json
from pathlib import Path
import statistics

from algorithms.trajectory_conflicts import digest
from backend.unified_deconfliction import METHODS
from experiments.fixed_plan_pair_audit import audit_pairs
from experiments.robustness_fixtures import declaration, fixture, NAMES, SPECS
from experiments.run_unified_comparison import run, save

ROOT=Path('logs/stage3-1-4-4-robustness-20261029-01')
OLD=Path('logs/stage3-1-4-3-unified-comparison-20261029-01')
read=lambda p:json.loads(p.read_text(encoding='utf8'))
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()


def semantic_input(data):
    p=data['original']['plan']
    return digest({'drones':p['drones'],'orders':p['orders'],'tasks':p['tasks'],
                   'task_order':p['task_order'],'pools':data['original']['resources']['stations'],
                   'detector_config':p['detector_config'],'window':p['window']})


def freeze(root):
    # Manifest is persisted BEFORE source-analysis generation or eight-way runs.
    path=root/'validation-design.json'
    with path.open('x',encoding='utf8') as f:json.dump(declaration(),f,ensure_ascii=False,indent=2)
    inputs=root/'frozen-inputs';inputs.mkdir(exist_ok=False);rows=[]
    old_semantics={semantic_input(read(p)) for p in (OLD/'frozen-inputs').glob('*.json')}
    for name in NAMES:
        value=fixture(name);target=inputs/(name+'.json');save(target,value)
        semantic=semantic_input(value)
        assert semantic not in old_semantics,'Old semantic input repeated: '+name
        rows.append({'id':name,'path':str(target),'sha256':sha(target),
                     'input_fingerprint':digest(value['original']),'request_fingerprint':digest(value['request']),
                     'specification_fingerprint':value['specification_fingerprint'],
                     'semantic_input_fingerprint':semantic,'different_from_all24_prior_inputs':True,
                     'fleet':len(value['original']['plan']['drones']),'tasks':len(value['original']['plan']['tasks'])})
        print('FROZEN',name,rows[-1]['fleet'],rows[-1]['tasks'],flush=True)
    assert len({r['semantic_input_fingerprint'] for r in rows})==19
    save(root/'frozen-manifest.json',{'version':declaration()['version'],'design_sha256':sha(path),
         'input_count':len(rows),'input_fingerprints_distinct':True,'no_result_based_parameter_tuning':True,'files':rows})


def verify_frozen(root):
    manifest=read(root/'frozen-manifest.json')
    assert manifest['design_sha256']==sha(root/'validation-design.json')
    for row in manifest['files']:assert sha(Path(row['path']))==row['sha256'],row['id']
    amendment=root/'encoding-amendment-manifest.json'
    if amendment.exists():
        for row in read(amendment)['files']:assert sha(Path(row['path']))==row['sha256'],row['id']
    return manifest


def active_input(root,name):
    path=root/'encoding-corrected-inputs'/(name+'.json')
    return path if path.exists() else root/'frozen-inputs'/(name+'.json')


def active_result(root,name):
    path=root/'encoding-corrected-study'/(name+'-result.json')
    return path if path.exists() else root/'study'/(name+'-result.json')


def amend_encoding(root):
    """Repair fixture endpoint serialization, never strategy or model tuning."""
    from algorithms.trajectory_conflicts import Config,to_enu
    import math
    names=('remote_twenty','dense_twenty');folder=root/'encoding-corrected-inputs';folder.mkdir(exist_ok=False)
    # Predeclare correction before generating or executing amended input bodies.
    save(root/'encoding-amendment-design.json',{'cases':names,'revision':'v2-exact-declared-endpoint',
        'cause':'Floating arithmetic endpoint differed from literal service position; old strict validator correctly refused it.',
        'correction':'Use declared b exactly at segment end, a exactly for stationary phase. No parameter tuning.',
        'all_original_19_inputs_and_results_preserved':True,'strategy_changes':False})
    rows=[];proofs=[]
    for name in names:
        old=read(root/'frozen-inputs'/(name+'.json'));new=fixture(name,encoder_revision='v2-exact-declared-endpoint')
        op,np=old['original']['plan'],new['original']['plan'];cfg=Config(**np['detector_config'])
        assert old['human_expectation']==new['human_expectation']
        assert old['request']['energy_model']==new['request']['energy_model']
        assert old['original']['resources']==new['original']['resources']
        for key in ('orders','task_order','seed','window','detector_config'):assert op[key]==np[key],key
        assert [(d['id'],d['battery_percent']) for d in op['drones']]==[(d['id'],d['battery_percent']) for d in np['drones']]
        for a,b in zip(op['tasks'],np['tasks']):
            for key in ('id','drone_id','order_id','attempt_id','task_start','predecessor_id','successors','charge','takeoff_seconds','landing_seconds','turnaround_seconds'):assert a[key]==b[key],key
            assert [n['offset_seconds'] for n in a['motion_knots']]==[n['offset_seconds'] for n in b['motion_knots']]
        changes=[]
        old_source=old['original']['source_bundle']['input']['plan'];new_source=new['original']['source_bundle']['input']['plan']
        for am,bm in zip(old_source['missions'],new_source['missions']):
            assert am['segments']==bm['segments'] and am['milestones']==bm['milestones']
            assert len(am['nodes'])==len(bm['nodes'])
            for a,b in zip(am['nodes'],bm['nodes']):
                assert a['id']==b['id'] and a['time']==b['time']
                if a['position']!=b['position']:
                    delta=math.dist(to_enu(a['position'],cfg),to_enu(b['position'],cfg));assert delta<1e-6
                    changes.append({'node':a['id'],'time':a['time'],'old':a['position'],'new':b['position'],'enu_delta_m':delta})
        assert changes
        path=folder/(name+'.json');save(path,new)
        rows.append({'id':name,'path':str(path),'sha256':sha(path),'original_input_fingerprint':digest(old['original']),
                     'corrected_input_fingerprint':digest(new['original']),'strategy_parameters_unchanged':True})
        proofs.append({'case':name,'all_physical_parameters_and_human_truth_unchanged':True,'node_changes':changes,
                       'max_node_roundoff_correction_m':max(c['enu_delta_m'] for c in changes)})
    save(root/'encoding-amendment-proof.json',proofs)
    save(root/'encoding-amendment-manifest.json',{'files':rows,'truth_and_parameters_not_retuned':True})
    verify_frozen(root)
    run(folder,root/'encoding-corrected-study',names,repeats=3)
    audits={};truth=[]
    for name in names:
        data=read(active_input(root,name));result=read(active_result(root,name));spec=data['human_expectation'];audits[name]={}
        for method,g in result['groups'].items():
            value=g.get('execution')
            audits[name][method]=audit_pairs(value,data['original']['plan']['detector_config'],end=data['original']['plan']['window']['end']) if value else {'status':'UNVERIFIED'}
        save(root/'encoding-corrected-study'/(name+'-pair-audit.json'),audits[name])
        wanted={m:spec['expect_all'] for m in METHODS} if 'expect_all' in spec else spec['expect']
        truth.extend({'case':name,'method':m,'expected':v,'actual':result['groups'][m]['classification'],
                      'match':v==result['groups'][m]['classification']} for m,v in wanted.items())
    save(root/'encoding-corrected-summary.json',{'human_assertions':truth,
        'pairs':{name:{m:{k:v.get(k) for k in ('status','pair_count','full_pair_time_covered')} for m,v in a.items()} for name,a in audits.items()}})
    verify_frozen(root)


def evaluate(root):
    verify_frozen(root)
    run(root/'frozen-inputs',root/'study',NAMES,repeats=3)
    verify_frozen(root)
    audits={};constraints=[];expanded=[];truth=[]
    for name in NAMES:
        data=read(root/'frozen-inputs'/(name+'.json'));result=read(root/'study'/(name+'-result.json'))
        spec=data['human_expectation'];n=spec['n'];expect={m:spec['expect_all'] for m in METHODS} if 'expect_all' in spec else spec['expect']
        for method,wanted in expect.items():
            got=result['groups'][method]['classification']
            truth.append({'scenario':name,'method':method,'independent_expected':wanted,'actual':got,
                          'match':got==wanted,'basis':spec['truth']})
        if n==20:
            audits[name]={}
            for method,g in result['groups'].items():
                value=g.get('execution')
                audits[name][method]=audit_pairs(value,data['original']['plan']['detector_config'],
                    end=data['original']['plan']['window']['end']) if value else {'status':'UNVERIFIED','reason':'No full execution'}
            save(root/'study'/(name+'-pair-audit.json'),audits[name])
        for method,g in result['groups'].items():
            e=g.get('execution') or {};m=g.get('metrics') or {};cf=e.get('conflict_analysis')
            constraints.append({'scenario':name,'method':method,'classification':g['classification'],
                'execution_status':g['execution_status'],'coverage':m.get('coverage'),
                'constraints':e.get('constraint_summary'),'reasons':g['reasons'],
                'denied_claims':[r for r in e.get('resource_ledger',[]) if r['status']!='SUCCESS'],
                'dependency_checks':e.get('dependency_checks'),'energy_checks':e.get('energy_checks'),
                'node_check':e.get('node_check'),'input_fingerprint':digest(data['original']),
                'unknown_pair_seconds':cf['stats']['unknown_pair_seconds'] if cf else None,
                'pair_time_denominator_seconds':n*(n-1)/2*data['original']['plan']['window']['end']})
    ordinary=read(root/'study/measurements.json');last_name=None
    for row in ordinary:
        if row['scenario']!=last_name:
            data=read(root/'frozen-inputs'/(row['scenario']+'.json'))
            current=read(root/'study'/(row['scenario']+'-result.json'));last_name=row['scenario']
        g=current['groups'][row['method']]
        m=g.get('metrics') or {};n=len(data['original']['plan']['drones']);comparison=g.get('comparison') or {}
        expanded.append({**row,'fleet':n,'expected_pairs':n*(n-1)//2,
            'input_source_nodes':sum(len(m['nodes']) for m in data['original']['source_bundle']['input']['plan']['missions']),
            'unknown_change_seconds':comparison.get('unknown_pair_seconds_change'),
            'resource_pool_unit_seconds':json.dumps(m.get('actual_resource_pool_unit_seconds_to_stop'),sort_keys=True),
            'full_task_timing':json.dumps(m.get('task_timing'),sort_keys=True),
            'total_return_delta_seconds':sum((t.get('delta_seconds') or {}).get('station_arrival',0) for t in m.get('task_timing',[])) if m.get('coverage')=='FULL' else None})
    save(root/'measurements.json',expanded);save(root/'constraint-evidence.json',constraints)
    with (root/'measurements.csv').open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(expanded[0]));w.writeheader();w.writerows(expanded)
    save(root/'human-expectation-check.json',{'scope':'Pre-registered assertions only; unspecified methods are measured, not invented truth',
         'assertions':truth,'matches':sum(x['match'] for x in truth),'mismatches':[x for x in truth if not x['match']],
         'no_tuning_after_results':True})
    save(root/'summary.json',{'scenarios':19,'methods':8,'rows':len(expanded),'repeats':3,
         'classification_counts':dict(collections.Counter(r['classification'] for r in expanded)),
         'engine_calls':read(root/'study/summary.json')['actual_engine_calls'],
         'group_evaluation_entries':19*8*3,'all_repeated_business_results_equal':True,
         'human_assertions':len(truth),'human_mismatches':sum(not x['match'] for x in truth),
         'native190_pair_audit':{name:{m:{k:v.get(k) for k in ('status','pair_count','full_pair_time_covered')} for m,v in result.items()} for name,result in audits.items()}})
    print('FINAL',read(root/'summary.json'),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=('freeze','run','amend-encoding'));p.add_argument('--root',type=Path,default=ROOT)
    args=p.parse_args();{'freeze':freeze,'run':evaluate,'amend-encoding':amend_encoding}[args.action](args.root)
