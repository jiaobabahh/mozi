"""Bounded isolated P0 evidence writer. Existing output directories are refused."""
import argparse
import csv
import json
from pathlib import Path
import statistics
import time
import tracemalloc

from backend.fixed_plan_replay import evaluate_fixed_plan
from algorithms.trajectory_conflicts import digest
from experiments.fixed_plan_p0_fixtures import fixture, NAMES


def run(output):
    out=Path(output)
    out.mkdir(parents=True,exist_ok=False)
    rows=[]
    for name in NAMES:
        plan,candidate,resources,truth=fixture(name)
        original=digest([plan,candidate,resources])
        times=[];result=None
        for _ in range(3):
            before=time.perf_counter()
            observed=evaluate_fixed_plan(plan,candidate,resources)
            times.append(time.perf_counter()-before)
            assert observed['status']==truth['status'], (name,observed['reasons'])
            if truth.get('reason'):
                assert truth['reason'] in [r['code'] for r in observed['reasons']]
            if result is not None:
                assert result==observed,name
            result=observed
        tracemalloc.start()
        assert evaluate_fixed_plan(plan,candidate,resources)==result
        _,peak=tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert digest([plan,candidate,resources])==original
        if name in ('baseline','delay_two','charging'):
            comparison=result['comparison']
            assert comparison['baseline_event_count']==truth['baseline_events']
            assert comparison['candidate_event_count']==truth['candidate_events']
            assert comparison['baseline_unknown_pair_seconds']==comparison['candidate_unknown_pair_seconds']==0
            assert comparison['resource_comparable']
            for label in ('baseline','candidate'):
                assert result[label]['resource_reference']['status']=='PASS'
                assert result[label]['executed_resource_reference']['status']=='PASS'
            run=result['candidate']
            assert run['milestones']['TA']['delivered_at']==truth['A_delivery']
            assert run['milestones']['TB']['delivered_at']==truth['B_delivery']
            assert run['milestones']['TA']['ready_at']==truth['A_ready']
            for points in run['trajectories'].values():
                assert abs(points[-1]['distance_m']-truth['distance_m_each'])<1e-7
                assert abs(points[-1]['battery_percent']-truth['return_battery_percent'])<1e-7
        payload={'plan':plan,'candidate':candidate,'resource_model':resources,
                 'independent_handwritten_truth':truth,'truth_origin':'HAND_AUTHORED_ARITHMETIC_NOT_EXECUTOR_OUTPUT'}
        (out/(name+'-input.json')).write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf8')
        (out/(name+'-result.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        comp=result['comparison'] or {}
        rows.append({'case':name,'status':result['status'],'expected_status':truth['status'],
            'repeat_equal':True,'input_unchanged':True,'executions':4,
            'wall_median_seconds':statistics.median(times),'wall_min_seconds':min(times),'wall_max_seconds':max(times),
            'wall_samples_seconds':times,'python_tracemalloc_peak_bytes':peak,
            'process_rss':'NOT_MEASURED','baseline_events':comp.get('baseline_event_count'),
            'candidate_events':comp.get('candidate_event_count'),'unknown_change_pair_seconds':comp.get('unknown_pair_seconds_change'),
            'result_fingerprint':digest(result)})
    summary={'source':'SYNTHETIC_TEST_ONLY','case_count':len(rows),'execution_count':sum(r['executions'] for r in rows),
        'status_counts':{key:sum(r['status']==key for r in rows) for key in ('COMPLETE','FAILED','UNVERIFIED','ABORTED')},
        'measurements':rows,'warning':'COMPLETE is synthetic execution, not real flight safety or legacy FEASIBLE'}
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    columns=[k for k in rows[0] if k!='wall_samples_seconds']
    with (out/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=columns,extrasaction='ignore');writer.writeheader();writer.writerows(rows)
    print(json.dumps({k:v for k,v in summary.items() if k!='measurements'},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',required=True)
    run(parser.parse_args().output)
