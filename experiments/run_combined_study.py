"""Serial four-way experiments. All timings are side-channel, not business IDs."""
import argparse
import csv
import json
from pathlib import Path
import platform
import statistics
import sys

from algorithms.trajectory_conflicts import digest
from backend.combined_deconfliction import study,MODES,CATALOG
from experiments.combined_fixtures import fixture,NAMES,TRUTH
from experiments.fixed_plan_pair_audit import audit_pairs


def save(path,data):
    with path.open('x',encoding='utf8') as stream:json.dump(data,stream,ensure_ascii=False,allow_nan=False,indent=2)


def run(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[]
    save(out/'source-catalog.json',CATALOG);save(out/'independent-truth.json',TRUTH)
    for name in NAMES:
        p,r,q,s,l=fixture(name);frozen=digest([p,r,q,s,l]);metrics=[];reference=None
        save(out/(name+'-input.json'),{'plan':p,'resources':r,'request':q,'sources':s,'limits':l})
        for _ in range(3):
            m={};v=study(p,r,q,s,l,measurements=m);metrics.append(m)
            if reference is None:reference=v
            else:assert v==reference,name
            assert frozen==digest([p,r,q,s,l]),name
        save(out/(name+'-result.json'),reference)
        save(out/(name+'-timing.json'),metrics)
        if name=='twenty':
            audits={mode:audit_pairs(row['execution'],p['detector_config'],end=p['window']['end'])
                    for mode,row in reference['groups'].items() if row['execution'] is not None and row['execution']['coverage_status']=='FULL'}
            assert len(audits)==4 and all(a['status']=='PASS' and a['pair_count']==190 for a in audits.values())
            save(out/'twenty-pair-audit.json',audits)
        for mode in MODES:
            row=reference['groups'][mode];data=row['metrics'] or {};cmp=row['comparison'] or {}
            def median(path):
                values=[]
                for metric in metrics:
                    v=metric.get(mode,{})
                    for k in path:v=v.get(k) if isinstance(v,dict) else None
                    if v is not None:values.append(v)
                return statistics.median(values) if values else None
            group_wall=[m[mode]['group_total_seconds'] for m in metrics if mode in m]
            def sum_known(field):
                values=[v[field] for v in data.get('task_timing',[])]
                return sum(values) if values and all(v is not None for v in values) else None
            mins=data.get('known_minima') or {}
            for_record={'case':name,'mode':mode,'classification':row['classification'],'execution_status':row['execution_status'],
                'input_fingerprint':frozen,'output_fingerprint':digest(row),'study_fingerprint':reference.get('study_id'),
                'plan_fingerprint':reference.get('plan_fingerprint'),'resource_fingerprint':reference.get('resource_fingerprint'),
                'request_fingerprint':q['request_fingerprint'],'candidate_fingerprint':row.get('candidate',{}).get('payload_fingerprint'),
                'repeat_equal':True,'input_unchanged':True,'fleet':len(p['drones']),'tasks':len(p['tasks']),
                'group_wall_median_seconds':statistics.median(group_wall) if group_wall else None,
                'group_wall_min_seconds':min(group_wall) if group_wall else None,'group_wall_max_seconds':max(group_wall) if group_wall else None,
                'candidate_execution_seconds':median(('candidate','execution_seconds')),
                'baseline_execution_seconds':median(('baseline','execution_seconds')),
                'detector_seconds':median(('candidate','detector_seconds')),
                'intended_resource_reference_seconds':median(('candidate','intended_reference_seconds')),
                'executed_resource_reference_seconds':median(('candidate','executed_reference_seconds')),
                'supplementary_minima_seconds':median(('supplementary_minima_seconds',)),
                'baseline_events':cmp.get('baseline_event_count'),'remaining_events':data.get('remaining_events'),
                'new_events':cmp.get('new_event_count'),'conflict_pair_seconds':data.get('conflict_pair_seconds'),
                'unknown_pair_seconds':data.get('unknown_pair_seconds'),'pairs':data.get('pairs_detected'),
                'minimum_horizontal_m':(mins.get('horizontal_m') or {}).get('value'),
                'minimum_vertical_m':(mins.get('vertical_m') or {}).get('value'),
                'minimum_3d_m':(mins.get('distance_3d_m') or {}).get('value'),
                'declared_wait_seconds':data.get('declared_wait_seconds'),'actual_flight_seconds_to_stop':data.get('actual_flight_seconds_to_stop'),
                'total_delivery_delta_seconds':sum_known('delivery_delta_seconds'),'total_return_delta_seconds':sum_known('return_delta_seconds'),
                'on_time_orders':data.get('on_time_orders'),'order_denominator':data.get('orders_total'),
                'completed_tasks':data.get('completed_tasks'),'uncompleted_tasks':data.get('uncompleted_tasks'),
                'events':data.get('events'),'trajectory_points':data.get('trajectory_points'),'resource_ledger_rows':data.get('resource_ledger_rows'),
                'resource_ledger_complete':data.get('resource_ledger_complete'),'coverage':data.get('coverage_status'),
                'distance_m':data.get('flight_distance_m'),'distance_drain_sum_pp':data.get('distance_model_drain_percentage_points'),
                'budget_aborted':row['classification']=='ABORTED','reasons':row['reasons']}
            rows.append(for_record)
        print(name,[reference['groups'][k]['classification'] for k in MODES],flush=True)
    save(out/'measurements.json',rows)
    save(out/'environment.json',{'python':sys.version,'os':platform.platform(),'processor':platform.processor(),
        'method':'Three serial four-way studies; each group reuses unchanged speed fixed-plan API (baseline+candidate), supplemental known minima timed separately',
        'limits':'Each unchanged execution pair retains default30s; supplementary read-only minima cap<=30s; no wider budget, no tracemalloc',
        'timing_excludes':'Input file loading, output hashing/serialization and independent pair audit',
        'comparison':'No mixed-unit score; control parameters projected with explicit new synthetic bindings, no prior PASS transfer'})
    with (out/'measurements.csv').open('x',encoding='utf-8-sig',newline='') as stream:
        fields=[k for k in rows[0] if k!='reasons'];writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(rows)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args();run(args.output)
