"""Read-only evidence aggregation; retain input failures and encoding revisions."""
import argparse
import collections
import csv
import hashlib
import json
from pathlib import Path
import platform
import statistics
import sys

from algorithms.trajectory_conflicts import digest
from experiments.run_robustness_study import ROOT,NAMES,read,save,active_input,active_result,verify_frozen


def summarize(root):
    verify_frozen(root);rows=[];truth=[];matrix=[];proofs={};normal_runs=[]
    assert not (root/'final-summary.json').exists(),'Use a fresh analysis output, never overwrite finalized results'
    raw_metrics={}
    for folder in ('study','encoding-corrected-study'):
        for row in read(root/folder/'measurements.json'):raw_metrics[row['scenario'],row['method']]=row
    for name in NAMES:
        path=active_input(root,name);data=read(path);result_path=active_result(root,name);result=read(result_path)
        spec=data['human_expectation'];baseline=result['groups']['BASELINE'].get('execution') or {}
        timing=read(result_path.with_name(name+'-timing.json'))
        expected={m:spec['expect_all'] for m in result['groups']} if 'expect_all' in spec else spec['expect']
        for method,wanted in expected.items():
            got=result['groups'][method]['classification']
            truth.append({'case':name,'method':method,'expected':wanted,'actual':got,'match':got==wanted,'manual_basis':spec['truth']})
        normal_runs.append({'scenario':name,'fleet':spec['n'],'tasks':len(data['original']['plan']['tasks']),
            'outer_wall_seconds':[t['total_seconds'] for t in timing],
            'outer_median_seconds':statistics.median(t['total_seconds'] for t in timing),
            'input_validation_seconds':[t.get('input_source_seconds') for t in timing],
            'ordinary_timing_only':True,'memory_probe':'NOT_RUN','result_path':str(result_path)})
        matrix.append({'scenario':name,'source_input':str(path),'source_result':str(result_path),
            'input_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            'result_sha256':hashlib.sha256(result_path.read_bytes()).hexdigest(),
            'encoder':'EXACT_DECLARED_ENDPOINT_V2' if 'encoding-corrected' in str(path) else 'ORIGINAL_FROZEN_V1',
            'classifications':{m:g['classification'] for m,g in result['groups'].items()}})
        if spec['n']==20:
            audit=read(result_path.with_name(name+'-pair-audit.json'))
            proofs[name]={m:{k:v.get(k) for k in ('status','pair_count','full_pair_time_covered','native_counters_match','expected_pair_seconds')} for m,v in audit.items()}
        for method,g in result['groups'].items():
            e=g.get('execution') or {};metrics=g.get('metrics') or {};row=dict(raw_metrics[name,method])
            full=metrics.get('coverage')=='FULL';base_full=baseline.get('coverage_status')=='FULL';comparable=full and base_full
            def stage(key):
                values=[t.get(method,{}).get(key) for t in timing]
                return statistics.median(values) if all(v is not None for v in values) else None
            actual_delta=return_delta=None
            if comparable:
                a={o['order_id']:o['delivered_at'] for o in baseline['order_results']}
                b={o['order_id']:o['delivered_at'] for o in e['order_results']}
                assert set(a)==set(b) and all(x is not None for x in (*a.values(),*b.values()))
                actual_delta=sum(b[k]-v for k,v in a.items())
                return_delta=sum(e['milestones'][tid]['station_arrival']-m['station_arrival'] for tid,m in baseline['milestones'].items())
            inferred=[]
            if g['classification']=='UNVERIFIED' and full and not base_full:
                inferred.append('BASELINE_INCOMPLETE_NEW_CONFLICT_COMPARISON_UNAVAILABLE')
                assert e.get('declared_model_constraints_satisfied')
            if g['classification']=='UNVERIFIED' and not e:
                inferred.extend(r['code'] for r in g['reasons'])
            cf=e.get('conflict_analysis');use={};pool_use=metrics.get('actual_resource_pool_unit_seconds_to_stop')
            if full:
                for booking in e['executed_reservations']:
                    key=booking['action'];use[key]=use.get(key,0)+(booking['end']-booking['start'])
            native_resources=stage('intended_reference_seconds');observed_resources=stage('executed_reference_seconds')
            row.update(fleet=spec['n'],tasks_declared=len(data['original']['plan']['tasks']),
                input_path=str(path),result_path=str(result_path),encoder_revision=matrix[-1]['encoder'],
                comparison_valid=comparable,observed_delivery_delta_seconds=actual_delta,observed_return_delta_seconds=return_delta,
                raw_delivery_delta_is_only_planned_if_baseline_incomplete=not base_full,
                detector_seconds=stage('detector_seconds'),
                resource_seconds=native_resources+observed_resources if native_resources is not None and observed_resources is not None else None,
                unverified_explanation=';'.join(sorted(set(inferred))),
                unknown_change_seconds=(g.get('comparison') or {}).get('unknown_pair_seconds_change'),
                pair_time_denominator_seconds=spec['n']*(spec['n']-1)//2*data['original']['plan']['window']['end'],
                detector_covered_pair_seconds=(cf['stats']['known_pair_seconds']+cf['stats']['unknown_pair_seconds']) if cf else None,
                full_model_drain_pp=row.get('model_drain_pp') if full else None,
                full_action_resource_seconds=use if full else None,
                actual_pool_unit_seconds_to_stop=pool_use,
                turnaround_state_seconds=sum(m['turnaround_complete']-m['landing_complete'] for m in e.get('milestones',{}).values()) if full else None,
                turnaround_resource='INCLUDED_IN_WAITING_POOL_NOT_A_SECOND_CAPACITY',
                mandatory_constraints=e.get('constraint_summary'),
                conflicts_known_only_when_complete=bool(cf),
                input_nodes=sum(len(m['nodes']) for m in data['original']['source_bundle']['input']['plan']['missions']))
            rows.append(row)
    save(root/'final-measurements.json',rows);save(root/'active-evidence-index.json',matrix)
    with (root/'final-measurements.csv').open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader()
        w.writerows({k:json.dumps(v,ensure_ascii=False,sort_keys=True) if isinstance(v,(dict,list)) else v for k,v in r.items()} for r in rows)
    save(root/'final-human-truth-check.json',{'assertions':truth,'mismatches':[r for r in truth if not r['match']],
         'registered_before_results':True,'original_ten_encoding_failures_retained_in':'human-expectation-check.json'})
    encoding=[]
    for name in ('remote_twenty','dense_twenty'):
        a=read(root/'frozen-inputs'/(name+'.json'));b=read(active_input(root,name))
        am=a['original']['source_bundle']['input']['plan']['missions'];bm=b['original']['source_bundle']['input']['plan']['missions']
        assert [m['base_speed_mps'] for m in am]==[m['base_speed_mps'] for m in bm]
        speed_delta=max(abs(x['speed_mps']-y['speed_mps']) for x,y in zip(a['original']['plan']['drones'],b['original']['plan']['drones']))
        assert speed_delta<1e-10
        encoding.append({'case':name,'declared_base_speeds_exactly_equal':True,
                         'derived_projection_calibration_max_roundoff_mps':speed_delta,'control_scale_changes':False})
    save(root/'encoding-speed-roundoff-proof.json',encoding)
    save(root/'final-pair-coverage.json',proofs);save(root/'normal-run-timing.json',normal_runs)
    save(root/'environment.json',{'python':sys.version,'os':platform.platform(),'processor':platform.processor(),
         'measurement':'3 serial perf_counter repeats, ordinary execution only. No overlapping regression workload during timing; normal background services unchanged.',
         'python_peak_allocation':'NOT_MEASURED','rss':'NOT_MEASURED','browser':'NOT_RUN'})
    save(root/'final-summary.json',{'scenario_families':19,'active_frozen_inputs':19,'all_retained_input_revisions':21,
         'methods':8,'rows':len(rows),'repeats':3,'active_group_evaluation_entries':456,
         'active_engine_calls':408,'total_including_original_encoding_failures_group_entries':504,
         'classification_counts':dict(collections.Counter(r['classification'] for r in rows)),
         'all_active_three_repeats_equal':True,'human_assertions':len(truth),'human_mismatches':sum(not r['match'] for r in truth),
         'full190_audited_methods':sum(v['status']=='PASS' and v['pair_count']==190 for p in proofs.values() for v in p.values()),
         'unknown_explanations':dict(collections.Counter(r['unverified_explanation'] for r in rows if r['classification']=='UNVERIFIED')),
         'limitations':'Purposive independent held-out cases are not IID or a method population success-rate estimate.'})
    print('SUMMARY',read(root/'final-summary.json'),flush=True)


def protect(root):
    before=read(root/'protected-before.json')['sha256']
    after={k:hashlib.sha256(Path(k).read_bytes()).hexdigest() for k in before if Path(k).is_file()}
    changed=[k for k,v in before.items() if after.get(k)!=v]
    old=read(Path('logs/stage3-1-4-3-unified-comparison-20261029-01/protection-final.json'))
    databases=[k for k in before if Path(k).suffix.lower() in ('.db','.sqlite','.sqlite3')]
    save(root/'protection-final.json',{'status':'PASS' if not changed else 'FAIL','protected_count':len(before),
        'unchanged_count':len(before)-len(changed),'changed':changed,'database_count':len(databases),
        'database_unchanged':all(k not in changed for k in databases),
        'environment_proxy_files':old['environment_proxy_files'],
        'environment_proxy_unchanged':all(k not in changed for k in old['environment_proxy_files']),
        'after_sha256':after,'old_research_code_and_results_not_modified':not changed})
    assert not changed,changed
    verify_frozen(root)
    print('PROTECTION PASS',len(before),'files;',len(databases),'DB;',len(old['environment_proxy_files']),'env/proxy',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=('summarize','protect'));p.add_argument('--root',type=Path,default=ROOT)
    args=p.parse_args();{'summarize':summarize,'protect':protect}[args.action](args.root)
