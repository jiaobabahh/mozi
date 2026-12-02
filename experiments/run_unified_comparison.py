"""Replay pre-frozen eight-way inputs; timing is never business-fingerprinted."""
import argparse
import csv
import json
from pathlib import Path
import platform
import statistics
import sys
import time

from algorithms.trajectory_conflicts import digest
from backend.unified_deconfliction import study
from experiments.fixed_plan_pair_audit import audit_pairs
from experiments.unified_fixtures import DEVELOPMENT, VALIDATION


def save(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')


def run(inputs,output,names,repeats=3):
    output.mkdir(exist_ok=False); rows=[]; fingerprints={}; audit={}; engine_calls=0
    for name in names:
        raw=(inputs/(name+'.json')).read_bytes(); data=json.loads(raw); results=[]; timings=[]
        for repeat in range(repeats):
            timing={}; result=study(data['original'],data['request'],data['sources'],measurements=timing)
            results.append(result);timings.append(timing)
        deterministic=len({digest(x) for x in results})==1
        engine_calls+=sum(g.get('execution') is not None for result in results for g in result['groups'].values())
        if not deterministic:raise AssertionError('Non-deterministic '+name)
        if raw!=(inputs/(name+'.json')).read_bytes():raise AssertionError('Input changed '+name)
        save(output/(name+'-result.json'),results[0]);save(output/(name+'-timing.json'),timings)
        fingerprints[name]=digest(results[0]);print(name,{k:g['classification'] for k,g in result['groups'].items()},flush=True)
        if name=='twenty_forty':
            audit[name]={}
            for method,group in results[0]['groups'].items():
                value=group['execution']
                audit[name][method]=audit_pairs(value,data['original']['plan']['detector_config'],
                    end=data['original']['plan']['window']['end']) if value else {'status':'UNVERIFIED','reason':'No complete execution'}
            save(output/'twenty_forty-pair-audit.json',audit[name])
        for method,group in results[0]['groups'].items():
            m=group.get('metrics') or {}; values=[t.get(method,{}).get('total_seconds') for t in timings]
            values=[v for v in values if v is not None]
            stage=lambda key:statistics.median([t.get(method,{}).get(key,0) for t in timings]) if values else None
            cf=m.get('known_minima') or {}; en=m.get('synthetic_energy_by_drone') or {}
            a=next((v for v in m.get('task_timing',[]) if v['task_id']=='T-A'),{})
            rows.append({'scenario':name,'split':data['split'],'method':method,'classification':group['classification'],
                'execution_status':group['execution_status'],'repeats':repeats,'deterministic':deterministic,
                'median_seconds':statistics.median(values) if values else None,'min_seconds':min(values) if values else None,
                'max_seconds':max(values) if values else None,'detector_seconds':stage('detector_seconds'),
                'resource_seconds':stage('intended_reference_seconds')+stage('executed_reference_seconds') if values else None,
                'conflicts':m.get('conflicts'),'new_conflicts':(group.get('comparison') or {}).get('new_event_count'),
                'eliminated_conflicts':(group.get('comparison') or {}).get('eliminated_event_count'),
                'conflict_pair_seconds':m.get('conflict_pair_seconds'),'unknown_pair_seconds':m.get('unknown_pair_seconds'),
                'pairs':m.get('pairs'),'horizontal_min_m':cf.get('horizontal_m',{}).get('value'),
                'vertical_min_m':cf.get('vertical_m',{}).get('value'),'3d_min_m':cf.get('distance_3d_m',{}).get('value'),
                'completed_tasks':m.get('completed_tasks'),'tasks':m.get('task_denominator'),
                'on_time_orders':m.get('on_time_orders'),'orders':m.get('order_denominator'),
                'extra_wait_seconds':m.get('declared_extra_wait_seconds'),'planned_flight_seconds':m.get('planned_flight_seconds'),
                'delivery_delta_seconds':m.get('total_delivery_delta_seconds'),
                'A_delivery':(a.get('milestones') or {}).get('delivered_at'),'A_return':(a.get('milestones') or {}).get('station_arrival'),
                'height_conversions':m.get('height_conversions'),'vertical_m':m.get('planned_vertical_distance_m'),
                'model_drain_pp':sum(v['total_pp'] for v in en.values()) if en else None,
                'A_final_percent':en.get('A',{}).get('final_percent'),'wh':None,
                'events':m.get('events'),'points':m.get('points'),'ledger_rows':m.get('ledger_rows'),
                'ledger_complete':m.get('resource_ledger_complete'),'coverage':m.get('coverage'),
                'reasons':';'.join(sorted({x['code'] for x in group['reasons']})),
                'input_fingerprint':digest(data['original']),'energy_model_fingerprint':digest(data['request']['energy_model']),
                'result_fingerprint':group.get('result_fingerprint')})
    save(output/'measurements.json',rows)
    with (output/'measurements.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    save(output/'summary.json',{'python':sys.version,'platform':platform.platform(),'repeats':repeats,
        'scenarios':len(names),'groups':len(rows),'group_evaluation_entries':len(rows)*repeats,'actual_engine_calls':engine_calls,
        'deterministic':True,'fingerprints':fingerprints,'budgets':'Unchanged30s per group; input validation30s separately; 8 groups serial, not one legacy30s comparison',
        'memory_probe':'NOT_RUN; normal timing only','heldout_policy':'Inputs and model frozen before first new study; no result-based parameter tuning'})
    return rows


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--inputs',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--development-only',action='store_true')
    parser.add_argument('--names',nargs='+',help='Explicit additional development cases, no parameter search')
    args=parser.parse_args();run(args.inputs,args.output,args.names or (DEVELOPMENT if args.development_only else (*DEVELOPMENT,*VALIDATION)))
