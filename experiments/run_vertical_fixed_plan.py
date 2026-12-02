"""Task36 bounded serial experiments, old-output comparison and raw evidence."""
import argparse
import csv
from dataclasses import asdict
import json
from pathlib import Path
import platform
import statistics
import sys

from algorithms.trajectory_conflicts import Config,digest
from backend.vertical_fixed_plan import evaluate_vertical_plan,VERSION
from experiments.vertical_fixed_fixtures import fixture,NAMES,TRUTH,EXPECTED
from experiments.fixed_plan_pair_audit import audit_pairs


def save(path,value):
    with path.open('x',encoding='utf8') as stream:json.dump(value,stream,ensure_ascii=False,allow_nan=False,indent=2)


def load(path):return json.loads(Path(path).read_text(encoding='utf8'))


def run(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[]
    save(out/'independent-truth.json',{'arithmetic':TRUTH,'expected':EXPECTED})
    for name in NAMES:
        p,c,r,b,l=fixture(name);frozen=digest([p,c,r,b,l]);metrics=[];reference=None
        save(out/(name+'-input.json'),{'plan':p,'candidate':c,'resources':r,'source_bundle':b,'limits':l})
        for _ in range(3):
            m={};v=evaluate_vertical_plan(p,c,r,b,l,measurements=m);metrics.append(m)
            assert (v['execution_status'],v['feasibility'])==EXPECTED[name],name
            assert digest([p,c,r,b,l])==frozen,name
            if reference is None:reference=v
            else:assert reference==v,name
        save(out/(name+'-result.json'),reference);save(out/(name+'-timing.json'),metrics)
        if name in ('twenty','twenty_forty'):
            audits={side:audit_pairs(reference[side],p['detector_config'],end=p['window']['end']) for side in ('baseline','candidate')}
            assert all(a['status']=='PASS' and a['pair_count']==190 for a in audits.values()),name
            save(out/(name+'-pair-audit.json'),audits)
        a=reference['candidate'] or {};base=reference['baseline'] or {};analysis=a.get('conflict_analysis');cmp=reference['comparison'] or {}
        def median(side,key):
            values=[m[side][key] for m in metrics if side in m and key in m[side]]
            return statistics.median(values) if values else None
        def count(value,field):return len(value[field]) if field in value else None
        walls=[m['total_seconds'] for m in metrics];mins=a.get('known_minima') or {}
        row={'case':name,'fleet':len(p['drones']),'tasks':len(p['tasks']),
            'execution_status':reference['execution_status'],'candidate_feasibility':reference['feasibility'],
            'baseline_engine_status':base.get('engine_status'),'candidate_engine_status':a.get('engine_status'),
            'baseline_coverage':base.get('coverage_status'),'candidate_coverage':a.get('coverage_status'),
            'input_fingerprint':frozen,'result_fingerprint':digest(reference),'trial_id':reference.get('trial_id'),
            'candidate_fingerprint':c['payload_fingerprint'],'three_repeats_equal':True,'input_unchanged':True,
            'source_input_fingerprint':c['source_input_fingerprint'],'source_result_fingerprint':c['source_result_fingerprint'],
            'baseline_events':cmp.get('baseline_event_count'),'candidate_events':cmp.get('candidate_event_count'),
            'new_events':cmp.get('new_event_count'),'eliminated_events':cmp.get('eliminated_event_count'),
            'baseline_conflict_pair_seconds':cmp.get('baseline_conflict_pair_seconds'),'candidate_conflict_pair_seconds':cmp.get('candidate_conflict_pair_seconds'),
            'unknown_pair_seconds':analysis['stats']['unknown_pair_seconds'] if analysis else None,
            'unknown_delta_pair_seconds':cmp.get('unknown_pair_seconds_change'),
            'device_pairs':analysis['stats']['candidate_pairs'] if analysis else None,
            'transition_event_count':len(a['transition_events']) if analysis else None,
            'minimum_horizontal_m':(mins.get('horizontal_m') or {}).get('value'),
            'minimum_vertical_m':(mins.get('vertical_m') or {}).get('value'),
            'minimum_3d_m':(mins.get('distance_3d_m') or {}).get('value'),
            'on_time_before':cmp.get('on_time_before'),'on_time_after':cmp.get('on_time_after'),
            'delivered_orders':sum(o['state']=='DELIVERED' for o in a.get('order_results',[])) if a else None,
            'completed_tasks':len({e['task_id'] for e in a.get('events',[]) if e['kind']=='TURNAROUND_COMPLETE'}) if a else None,
            'events_processed':count(a,'events'),'trajectory_points':sum(map(len,a['trajectories'].values())) if 'trajectories' in a else None,
            'resource_ledger_rows':count(a,'resource_ledger'),'executed_reservations':count(a,'executed_reservations'),
            'resource_reference':a.get('executed_resource_reference',{}).get('status'),
            'height_constraints':a.get('height_constraints'),'complete_energy_status':a.get('complete_energy_status'),
            'vertical_additional_energy_percentage_points':None,'vertical_energy_wh':None,
            'wall_median_seconds':statistics.median(walls),'wall_min_seconds':min(walls),'wall_max_seconds':max(walls),
            'source_reproduction_median_seconds':statistics.median([m['source_seconds'] for m in metrics]) if all('source_seconds' in m for m in metrics) else None,
            'baseline_execution_median_seconds':median('baseline','execution_seconds'),
            'candidate_execution_median_seconds':median('candidate','execution_seconds'),
            'candidate_event_median_seconds':median('candidate','event_seconds'),
            'baseline_detection_median_seconds':median('baseline','detector_seconds'),
            'candidate_detection_median_seconds':median('candidate','detector_seconds'),
            'intended_reference_median_seconds':median('candidate','intended_reference_seconds'),
            'executed_reference_median_seconds':median('candidate','executed_reference_seconds'),
            'supplementary_minima_median_seconds':median('candidate','supplementary_minima_seconds'),
            'aborted':reference['execution_status']=='ABORTED','reasons':reference['reasons']}
        rows.append(row)
        print(name,row['execution_status'],row['candidate_feasibility'],round(row['wall_median_seconds'],4),flush=True)
    save(out/'measurements.json',rows)
    with (out/'measurements.csv').open('x',encoding='utf-8-sig',newline='') as stream:
        fields=[k for k in rows[0] if k!='reasons'];w=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
    save(out/'environment.json',{'python':sys.version,'os':platform.platform(),'processor':platform.processor(),'version':VERSION,
        'method':'Three serial normal repeats; stages via perf_counter side channel; hashes exclude timing. No tracemalloc/RSS/browser measurement.',
        'time_scope':'Overall includes bound source replay, validation, motion, engine, resource checks and supplementary minima. Fixture loading/generation and disk output/pair audits excluded.',
        'limits':'Original30s shared wall budget; max10000 events/points, max3600 simulated seconds; explicit lowered-budget negatives kept',
        'interpretation':'EXECUTION_COMPLETE is declared kinematic/resource and distance-component clock only. No vertical-energy certificate, no real flight safety.',
        'statistics':'Deterministic repeats are reproducibility checks, not independent random samples. CSV blank=JSON null/N/A.'})


def verify(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    from experiments.run_vertical_study import verify as previous
    previous(out/'previous135')
    from algorithms.vertical_separation import study
    rows=[];root=Path('logs/task35-vertical-study-20261029-01/study')
    for path in sorted(root.glob('*-input.json')):
        inp=load(path);expected=load(path.with_name(path.name.replace('-input.json','-result.json')))
        value=study(inp['plan'],Config(**inp['detector_config']),inp['candidate'],wall_seconds=inp['wall_seconds'])
        assert digest(value)==digest(expected),str(path)
        rows.append({'source':str(path),'fingerprint':digest(value),'equal':True})
    assert len(rows)==23;save(out/'task35-consistency.json',{'all_equal':True,'count':23,'cases':rows})
    save(out/'summary.json',{'all_equal':True,'count':158,'previous':135,'vertical_trajectory':23})
    print('PASS158 legacy/research outputs unchanged',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);p.add_argument('--verify',action='store_true');args=p.parse_args()
    (verify if args.verify else run)(args.output)
