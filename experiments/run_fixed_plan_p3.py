"""Task30 bounded matrix, separate probes, and independent pair enumeration."""
import argparse
import copy
import csv
import json
from pathlib import Path
import statistics
import time
import tracemalloc

from algorithms.trajectory_conflicts import digest
from backend.fixed_plan_replay_p3 import evaluate_fixed_plan
from experiments.fixed_plan_p3_fixtures import fixture, NAMES
from experiments.fixed_plan_pair_audit import audit_pairs


def dump(path,value):path.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8')


def run(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[];revisions={}
    for name in NAMES:
        p,c,r,limits,truth=fixture(name);frozen=digest([p,c,r,limits]);reference=None;times=[];probes=[]
        for _ in range(3):
            metrics={};start=time.perf_counter();result=evaluate_fixed_plan(p,c,r,limits,measurements=metrics)
            times.append(time.perf_counter()-start);probes.append(metrics)
            assert result['status']==truth['status'],(name,result['reasons'])
            if reference is not None:assert reference==result,name
            reference=result
        probe_started=time.perf_counter();tracemalloc.start();probe=evaluate_fixed_plan(p,c,r,limits)
        _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
        probe_wall=time.perf_counter()-probe_started
        probe_equal=probe==reference
        if not probe_equal:
            # Instrumentation does not authorize relaxing budgets or pretending
            # the lower observed allocation is a completed run's peak.
            assert probe['status']=='ABORTED',(name,probe['reasons'])
            dump(out/(name+'-memory-probe-aborted.json'),probe)
        assert digest([p,c,r,limits])==frozen
        if truth.get('reason'):assert truth['reason'] in [v['code'] for v in reference['reasons']]
        trial=reference['candidate'] or {};comp=reference['comparison']
        if truth.get('witness'):
            assert any(all(w.get(k)==v for k,v in truth['witness'].items()) for w in trial['resource_reference']['violations']),name
        if comp:
            for key,want in [('baseline_event_count','baseline_conflicts'),('candidate_event_count','candidate_conflicts'),('new_event_count','new_conflicts')]:
                assert comp[key]==truth[want],(name,key)
            if truth['unknown_pair_seconds'] is None:assert comp['candidate_unknown_pair_seconds']>0
            else:assert comp['candidate_unknown_pair_seconds']==comp['baseline_unknown_pair_seconds']==0
            assert comp['resource_comparable']
            assert len(trial['order_results'])==truth['task_count']
            assert len({v['attempt_id'] for v in trial['order_results']})==truth['task_count']
            assert trial['conflict_analysis']['stats']['candidate_pairs']==truth['pair_count']
            for did,want in truth['expected_final_percent'].items():assert abs(trial['energy_balance'][did]['final_percent']-want)<1e-7
            for balance in trial['energy_balance'].values():assert abs(balance['conservation_error_percentage_points'])<1e-7
        audits={}
        for label in ('baseline','candidate'):
            execution=reference[label]
            if execution is not None and execution['coverage_status']=='FULL':
                audit=audit_pairs(execution,p['detector_config'],end=p['window']['end'])
                assert audit['status']=='PASS',(name,label,audit.get('reason'))
                assert audit['pair_count']==truth['pair_count']
                audits[label]=audit
        if audits:dump(out/(name+'-pair-audit.json'),audits)
        dump(out/(name+'-input.json'),{'plan':p,'candidate':c,'resource_model':r,'limits':limits,'independent_truth':truth,
            'truth_origin':'HAND_AUTHORED_GEOMETRY_TIMES_CAPACITIES_NOT_EXECUTOR_GENERATED'})
        dump(out/(name+'-result.json'),reference)
        if name in ('too_early','explicit_fix'):revisions[name]=reference
        def median(path):
            vals=[]
            for metric in probes:
                value=metric
                for field in path:value=value.get(field,{}) if isinstance(value,dict) else None
                if isinstance(value,(float,int)):vals.append(value)
            return statistics.median(vals) if vals else None
        samples={label:{key:[q.get(label,{}).get(key) for q in probes] for key in ('execution_seconds','compile_seconds','event_seconds',
            'intended_reference_seconds','executed_reference_seconds','detector_seconds')} for label in ('baseline','candidate')}
        ledger=trial.get('resource_ledger',[]);cmp=comp or {};cf=trial.get('conflict_analysis')
        intended=median(('candidate','intended_reference_seconds'));executed=median(('candidate','executed_reference_seconds'))
        rows.append({'case':name,'status':reference['status'],'execution_calls':4,'normal_repeat_equal':True,'source_unchanged':True,
            'memory_probe_equal':probe_equal,'memory_probe_status':probe['status'],'memory_probe_reasons':probe['reasons'],
            'memory_probe_wall_seconds':probe_wall,
            'fleet_size':truth['fleet_size'],'tasks':truth['task_count'],'pairs':truth['pair_count'],
            'total_wall_median_seconds':statistics.median(times),'total_wall_min_seconds':min(times),'total_wall_max_seconds':max(times),
            'total_wall_samples_seconds':times,'validation_seconds':median(('validation_seconds',)),
            'candidate_execution_seconds':median(('candidate','execution_seconds')),'candidate_event_seconds':median(('candidate','event_seconds')),
            'candidate_compile_seconds':median(('candidate','compile_seconds')),
            'candidate_resource_reference_seconds':intended+executed if intended is not None and executed is not None else None,
            'candidate_detector_seconds':median(('candidate','detector_seconds')),'stage_samples':samples,
            'validation_samples_seconds':[q.get('validation_seconds') for q in probes],
            'python_allocation_peak_bytes':peak if probe_equal else None,'probe_observed_peak_bytes':peak,'process_peak_rss_bytes':None,
            'events':trial.get('processed_events'),'points':sum(len(v) for v in trial.get('trajectories',{}).values()) if trial.get('events') else None,
            'atomic_acquire_events':sum(e['kind']=='ACQUIRE' for e in trial.get('events',[])) if trial.get('events') else None,
            'pool_acquire_records':sum(v['operation']=='ACQUIRE' for v in ledger) if ledger else None,
            'pool_release_records':sum(v['operation']=='RELEASE' for v in ledger) if ledger else None,
            'coverage':trial.get('coverage_status'),'baseline_conflicts':cmp.get('baseline_event_count'),'candidate_conflicts':cmp.get('candidate_event_count'),
            'new_conflicts':cmp.get('new_event_count'),'unknown_pair_seconds':cf['stats']['unknown_pair_seconds'] if cf else None,
            'unknown_change_pair_seconds':cmp.get('unknown_pair_seconds_change'),'on_time_before':cmp.get('on_time_before'),
            'on_time_after':cmp.get('on_time_after'),'candidate_pair_audit_count':audits.get('candidate',{}).get('pair_count'),
            'result_fingerprint':digest(reference)})
        print(name,reference['status'],'memory_probe='+probe['status'],'audit='+str(audits.get('candidate',{}).get('pair_count')),flush=True)
    a,b=revisions['too_early'],revisions['explicit_fix']
    assert a['plan_fingerprint']==b['plan_fingerprint'] and a['baseline']==b['baseline']
    dump(out/'explicit-revision-evidence.json',{'same_plan':a['plan_fingerprint'],'same_baseline':True,
        'original_candidate':a['candidate_fingerprint'],'new_candidate':b['candidate_fingerprint'],'automatic_propagation':False})
    summary={'source':'SYNTHETIC_TEST_ONLY','case_count':len(rows),'execution_calls':sum(v['execution_calls'] for v in rows),
        'counts':{k:sum(v['status']==k for v in rows) for k in ('COMPLETE','FAILED','UNVERIFIED','ABORTED')},
        'actual_call_status_counts':{k:sum(3*int(v['status']==k)+int(v['memory_probe_status']==k) for v in rows)
            for k in ('COMPLETE','FAILED','UNVERIFIED','ABORTED')},
        'memory_probe_aborts':[v['case'] for v in rows if not v['memory_probe_equal']],'measurements':rows}
    dump(out/'summary.json',summary)
    with (out/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        fields=[k for k in rows[0] if not k.endswith('_samples_seconds') and k not in ('stage_samples','memory_probe_reasons')]
        writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(rows)
    print(json.dumps({k:v for k,v in summary.items() if k!='measurements'},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);run(parser.parse_args().output)
