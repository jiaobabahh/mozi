"""Bounded P2 research matrix, separate timing probes and immutable evidence."""
import argparse
import copy
import csv
import json
from pathlib import Path
import statistics
import time
import tracemalloc

from algorithms.trajectory_conflicts import digest
from backend.fixed_plan_replay_p2 import evaluate_fixed_plan
from experiments.fixed_plan_p2_fixtures import fixture, NAMES


def run(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[];revisions={}
    for name in NAMES:
        p,c,r,truth=fixture(name);frozen=digest([p,c,r]);reference=None;wall=[];probes=[]
        for _ in range(3):
            metrics={};start=time.perf_counter();observed=evaluate_fixed_plan(p,c,r,measurements=metrics);wall.append(time.perf_counter()-start);probes.append(metrics)
            assert observed['status']==truth['status'],(name,observed['reasons'])
            if reference is not None:assert reference==observed,name
            reference=observed
        tracemalloc.start();assert evaluate_fixed_plan(p,c,r)==reference
        _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
        assert digest([p,c,r])==frozen
        if truth.get('reason'):assert truth['reason'] in [v['code'] for v in reference['reasons']]
        trial=reference['candidate'] or {};comp=reference['comparison']
        if truth.get('witness'):
            assert any(all(w.get(k)==v for k,v in truth['witness'].items()) for w in trial['resource_reference']['violations'])
        if comp:
            for actual,expected in [('baseline_event_count','baseline_conflicts'),('candidate_event_count','candidate_conflicts'),('new_event_count','new_conflicts')]:
                assert comp[actual]==truth[expected],(name,actual)
            if truth['unknown_pair_seconds'] is None:assert comp['candidate_unknown_pair_seconds']>0
            else:assert comp['candidate_unknown_pair_seconds']==comp['baseline_unknown_pair_seconds']==truth['unknown_pair_seconds']
            assert trial['conflict_analysis']['stats']['candidate_pairs']==truth['pair_count']
            assert comp['resource_comparable']
            for did,value in truth['final_battery_percent'].items():assert abs(trial['energy_balance'][did]['final_percent']-value)<1e-7
            for balance in trial['energy_balance'].values():assert abs(balance['conservation_error_percentage_points'])<1e-7
        if name in ('too_early','explicit_fix'):revisions[name]=reference
        value={'plan':p,'candidate':c,'resource_model':r,'independent_truth':truth,
            'truth_origin':'HAND_AUTHORED_GEOMETRY_TIME_ENERGY_CAPACITY_NOT_EXECUTOR_GENERATED'}
        (out/(name+'-input.json')).write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8')
        (out/(name+'-result.json')).write_text(json.dumps(reference,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8')
        ledger=trial.get('resource_ledger',[]);cf=trial.get('conflict_analysis');comparison=comp or {}
        def sample(side,key):return [m[side][key] for m in probes if side in m and m[side].get(key) is not None]
        candidate_wall=sample('candidate','execution_seconds');detector=sample('candidate','detector_seconds')
        rows.append({'case':name,'status':reference['status'],'execution_calls':4,'repeat_equal':True,'input_unchanged':True,
            'fleet_size':truth['fleet_size'],'declared_task_count':truth['task_count'],'pair_count':truth['pair_count'],
            'wall_median_seconds':statistics.median(wall),'wall_min_seconds':min(wall),'wall_max_seconds':max(wall),'wall_samples_seconds':wall,
            'candidate_execution_seconds':statistics.median(candidate_wall) if candidate_wall else None,'candidate_execution_samples_seconds':candidate_wall,
            'candidate_detector_seconds':statistics.median(detector) if detector else None,'candidate_detector_samples_seconds':detector,
            'python_allocation_peak_bytes':peak,'process_peak_rss_bytes':None,'candidate_event_count':trial.get('processed_events'),
            'trajectory_points':sum(len(v) for v in trial.get('trajectories',{}).values()) if trial.get('events') else None,
            'atomic_acquire_events':sum(e['kind']=='ACQUIRE' for e in trial.get('events',[])) if trial.get('events') else None,
            'pool_acquire_records':sum(v['operation']=='ACQUIRE' for v in ledger) if ledger else None,
            'pool_release_records':sum(v['operation']=='RELEASE' for v in ledger) if ledger else None,
            'coverage_status':trial.get('coverage_status'),'baseline_conflicts':comparison.get('baseline_event_count'),
            'candidate_conflicts':comparison.get('candidate_event_count'),'new_conflicts':comparison.get('new_event_count'),
            'unknown_pair_seconds':cf['stats']['unknown_pair_seconds'] if cf else None,
            'unknown_change_pair_seconds':comparison.get('unknown_pair_seconds_change'),
            'on_time_before':comparison.get('on_time_before'),'on_time_after':comparison.get('on_time_after'),
            'result_fingerprint':digest(reference),'performance_probes':copy.deepcopy(probes)})
    a,b=revisions['too_early'],revisions['explicit_fix']
    assert a['plan_fingerprint']==b['plan_fingerprint'] and a['baseline']==b['baseline']
    (out/'explicit-revision-evidence.json').write_text(json.dumps({'plan_fingerprint':a['plan_fingerprint'],
        'same_baseline':True,'old_candidate':a['candidate_fingerprint'],'revised_candidate':b['candidate_fingerprint'],
        'old_status':a['status'],'revised_status':b['status'],'automatic_propagation':False},indent=2),encoding='utf8')
    summary={'source':'SYNTHETIC_TEST_ONLY','case_count':len(rows),'execution_calls':sum(r['execution_calls'] for r in rows),
        'counts':{k:sum(r['status']==k for r in rows) for k in ('COMPLETE','FAILED','UNVERIFIED','ABORTED')},'measurements':rows,
        'warning':'No 20-UAV validation, real-history feasibility or real flight safety claim'}
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    with (out/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        fields=[k for k in rows[0] if not k.endswith('_samples_seconds') and k!='performance_probes']
        writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(rows)
    print(json.dumps({k:v for k,v in summary.items() if k!='measurements'},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);run(parser.parse_args().output)
