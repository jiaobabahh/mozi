"""Task28 isolated evidence. Hand truth is independent of the executor output."""
import argparse
import csv
import json
from pathlib import Path
import statistics
import time
import tracemalloc

from algorithms.trajectory_conflicts import digest
from backend.fixed_plan_replay_p1 import evaluate_fixed_plan
from experiments.fixed_plan_p1_fixtures import fixture, NAMES


def run(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[];revision_pair={}
    for name in NAMES:
        p,c,r,truth=fixture(name);frozen=digest([p,c,r]);result=None;measurements=[]
        for _ in range(3):
            before=time.perf_counter();observed=evaluate_fixed_plan(p,c,r);measurements.append(time.perf_counter()-before)
            assert observed['status']==truth['status'],(name,observed['reasons'])
            if truth.get('reason'):assert truth['reason'] in [e['code'] for e in observed['reasons']]
            if result is not None:assert result==observed,name
            result=observed
        tracemalloc.start()
        assert evaluate_fixed_plan(p,c,r)==result
        _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
        assert digest([p,c,r])==frozen
        if name in ('fixed_too_early','explicit_successor'):revision_pair[name]=result
        comp=result['comparison']
        if comp:
            assert comp['baseline_event_count']==truth['baseline_events'],name
            assert comp['candidate_event_count']==truth['candidate_events'],name
            assert comp['candidate_unknown_pair_seconds']==comp['baseline_unknown_pair_seconds']==truth['unknown_pair_seconds']
            assert comp['resource_comparable']
            assert comp['on_time_before']==truth['on_time_before']
            assert comp['on_time_after']==truth['on_time_after']
            candidate=result['candidate'];m=candidate['milestones']['TA2']
            for field,key in [('task_start','A2_start'),('delivered_at','A2_delivery'),('station_arrival','A2_return'),
                ('landing_complete','A2_landed'),('ready_at','A2_ready')]:assert m[field]==truth[key],(name,field)
            takeoffs={row['task_id']:row for row in candidate['energy_checks'] if row['checkpoint']=='TAKEOFF'}
            returns={row['task_id']:row for row in candidate['energy_checks'] if row['checkpoint']=='RETURN'}
            for tid,key in [('TA','A1_departure_percent'),('TA2','A2_departure_percent')]:assert abs(takeoffs[tid]['battery_percent']-truth[key])<1e-7
            for tid,key in [('TA','A1_return_percent'),('TA2','A2_return_percent')]:assert abs(returns[tid]['battery_percent']-truth[key])<1e-7
            assert len(candidate['order_results'])==truth['order_count']
            assert candidate['executed_resource_reference']['status']=='PASS'
            for balance in candidate['energy_balance'].values():assert abs(balance['conservation_error_percentage_points'])<1e-7
        value={'plan':p,'candidate':c,'resource_model':r,'independent_truth':truth,
            'truth_origin':'HAND_AUTHORED_TIME_DISTANCE_ENERGY_NOT_EXECUTOR_GENERATED'}
        (out/(name+'-input.json')).write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8')
        (out/(name+'-result.json')).write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8')
        trial=result['candidate'] or {};base=result['baseline'] or {};cmp=comp or {}
        ledger=trial.get('resource_ledger',[])
        rows.append({'case':name,'status':result['status'],'expected_status':truth['status'],'execution_calls':4,
            'repeat_equal':True,'input_unchanged':True,'wall_median_seconds':statistics.median(measurements),
            'wall_min_seconds':min(measurements),'wall_max_seconds':max(measurements),'wall_samples_seconds':measurements,
            'python_allocation_peak_bytes':peak,'process_peak_rss_bytes':None,
            'baseline_events_processed':base.get('processed_events'),'candidate_events_processed':trial.get('processed_events'),
            'trajectory_points':sum(len(v) for v in trial.get('trajectories',{}).values()) if trial.get('events') else None,
            'acquire_pool_records':sum(r['operation']=='ACQUIRE' for r in ledger) if ledger else None,
            'release_pool_records':sum(r['operation']=='RELEASE' for r in ledger) if ledger else None,
            'baseline_conflicts':cmp.get('baseline_event_count'),'candidate_conflicts':cmp.get('candidate_event_count'),
            'new_conflicts':cmp.get('new_event_count'),'unknown_change_pair_seconds':cmp.get('unknown_pair_seconds_change'),
            'on_time_before':cmp.get('on_time_before'),'on_time_after':cmp.get('on_time_after'),
            'result_fingerprint':digest(result)})
    old,new=revision_pair['fixed_too_early'],revision_pair['explicit_successor']
    assert old['plan_fingerprint']==new['plan_fingerprint'] and old['baseline']==new['baseline']
    assert old['candidate_fingerprint']!=new['candidate_fingerprint']
    (out/'explicit-revision-evidence.json').write_text(json.dumps({'same_frozen_plan':old['plan_fingerprint'],
        'same_resources':old['resource_fingerprint'],'original_candidate_fingerprint':old['candidate_fingerprint'],
        'revised_candidate_fingerprint':new['candidate_fingerprint'],'original_status':old['status'],
        'revised_status':new['status'],'baseline_execution_equal':True,'executor_auto_propagation':False},indent=2),encoding='utf8')
    summary={'source':'SYNTHETIC_TEST_ONLY','case_count':len(rows),'execution_calls':sum(r['execution_calls'] for r in rows),
        'counts':{k:sum(r['status']==k for r in rows) for k in ('COMPLETE','FAILED','UNVERIFIED','ABORTED')},'measurements':rows,
        'warning':'Execution COMPLETE differs from deconfliction acceptance, real-history feasibility and real safety'}
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    with (out/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        fields=[k for k in rows[0] if k!='wall_samples_seconds'];writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore')
        writer.writeheader();writer.writerows(rows)
    print(json.dumps({k:v for k,v in summary.items() if k!='measurements'},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);run(parser.parse_args().output)
