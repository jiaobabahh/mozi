"""Audit-driven energy-only closure; retained failures/unknowns are not replayed."""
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
from backend.vertical_energy import evaluate_energy_plan
from experiments.vertical_energy_fixtures import fixture,ELIGIBLE,parameters,load,PREVIOUS
from experiments.fixed_plan_pair_audit import audit_pairs


def save(path,value):
    with path.open('x',encoding='utf8') as stream:json.dump(value,stream,ensure_ascii=False,allow_nan=False,indent=2)


def run(output,audit_path):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);audit=load(audit_path);ledger=[];measurements=[]
    assert len(audit['cases'])==32 and {x['case'] for x in audit['cases'] if x['eligible_for_synthetic_energy_trial']}==set(ELIGIBLE)
    save(out/'declared-model-input.json',parameters())
    save(out/'independent-truth.json',{'origin':'Human arithmetic, no tested energy implementation used for expected values',
        'toy':{'horizontal_m':1000,'horizontal_pp':1.5,'climb_m':10,'climb_pp':.2,'descent_m':10,'descent_pp':.1,'combined_pp':1.8},
        'clear_A':{'horizontal_pp':.5999905929626694,'climb_pp':.3999686433747411,'descent_pp':.19998432168737054,
            'total_pp':1.199943558024781,'initial_percent':50,'final_percent':48.80005644197522},
        'chain_A_final_percent':48.20006584901255,
        'charge_execute':'Initial26.1 minus1.199943558 < reserve25; candidate stops at takeoff40, not a completed flight.',
        'unchanged_budgets':'Legacy event_budget processed5 events at time0; point_budget rejected before event loop for requested50 points.'})
    for item in audit['cases']:
        name=item['case'];old=load(item['result_path'])
        assert hashlib.sha256(Path(item['result_path']).read_bytes()).hexdigest()==item['previous_result_sha256']
        assert hashlib.sha256(Path(item['input_path']).read_bytes()).hexdigest()==item['previous_input_fingerprint']
        row={'case':name,'previous_feasibility':old['feasibility'],'action':'RETAINED_PRIOR_NOT_REPLAYED',
            'new_model_feasibility':None,'current_view':old['feasibility'],'audit_group':item['audit_group'],
            'original_input_path':item['input_path'],'previous_result_path':item['result_path'],
            'previous_result_sha256':item['previous_result_sha256'],'classification_scope':'UNCHANGED_PRIOR_MODEL_EVIDENCE',
            'new_trial_id':None,'remaining_blockers':item['missing_evidence']}
        if name in ELIGIBLE:
            original,request,previous=fixture(name);fp=digest([original,request,previous]);timings=[];reference=None
            save(out/(name+'-request.json'),{'original_input_path':item['input_path'],'original_input_sha256':item['previous_input_fingerprint'],
                'previous_result_path':item['result_path'],'previous_result_sha256':item['previous_result_sha256'],'request':request})
            for _ in range(3):
                timing={};value=evaluate_energy_plan(original,request,previous,measurements=timing);timings.append(timing)
                assert digest([original,request,previous])==fp,name
                expected='INFEASIBLE' if name=='charge_execute' else 'FEASIBLE'
                assert value['feasibility']==expected,(name,value['reasons'])
                if reference is None:reference=value
                else:assert reference==value,name
            save(out/(name+'-result.json'),reference);save(out/(name+'-timing.json'),timings)
            if name=='twenty':
                audits={side:audit_pairs(reference[side],original['plan']['detector_config'],end=original['plan']['window']['end']) for side in ('baseline','candidate')}
                assert all(v['status']=='PASS' and v['pair_count']==190 for v in audits.values())
                save(out/'twenty-pair-audit.json',audits)
            a=reference['candidate'];comp=reference['comparison'] or {};A=a.get('synthetic_energy_accounting',{}).get('A',{})
            # Geometry/timeline are immutable when the new energy model permits
            # the full execution. Reserve failure is not a trajectory deletion.
            if a['coverage_status']=='FULL':
                for side in ('baseline','candidate'):
                    def geometry(x):return {did:[{k:v[k] for k in ('time','position','phase','task_id','order_id','attempt_id','order_state')} for v in rows] for did,rows in x['trajectories'].items()}
                    assert geometry(reference[side])==geometry(previous[side]),name
                    assert reference[side]['events']==previous[side]['events'],name
            def median(side,key):
                x=[t[side][key] for t in timings if side in t and key in t[side]]
                return statistics.median(x) if x else None
            walls=[t['total_seconds'] for t in timings]
            metric={'case':name,'status':reference['execution_status'],'feasibility':reference['feasibility'],
                'trial_id':reference['trial_id'],'result_fingerprint':digest(reference),'repeated_equal':True,'input_unchanged':True,
                'fleet':len(original['plan']['drones']),'tasks':len(original['plan']['tasks']),
                'wall_median_seconds':statistics.median(walls),'wall_min_seconds':min(walls),'wall_max_seconds':max(walls),
                'candidate_event_seconds':median('candidate','event_seconds'),'candidate_detection_seconds':median('candidate','detector_seconds'),
                'intended_reference_seconds':median('candidate','intended_reference_seconds'),'executed_reference_seconds':median('candidate','executed_reference_seconds'),
                'events':len(a['events']),'points':sum(map(len,a['trajectories'].values())),'resource_ledger_rows':len(a.get('resource_ledger',[])),
                'baseline_conflicts':comp.get('baseline_event_count'),'candidate_conflicts':comp.get('candidate_event_count'),
                'pairs':a['conflict_analysis']['stats']['candidate_pairs'] if a['conflict_analysis'] else None,
                'unknown_pair_seconds':a['conflict_analysis']['stats']['unknown_pair_seconds'] if a['conflict_analysis'] else None,
                'A_horizontal_pp':A.get('horizontal_pp'),'A_climb_pp':A.get('climb_pp'),'A_descent_pp':A.get('descent_pp'),
                'A_total_pp':A.get('total_pp'),'A_final_percent':A.get('final_percent'),'wh':None,
                'complete_energy_status':a['complete_energy_status'],'coverage':a['coverage_status']}
            measurements.append(metric)
            row.update(action='REEVALUATED_OPT_IN_SYNTHETIC_MODEL',new_model_feasibility=reference['feasibility'],current_view=reference['feasibility'],
                classification_scope='DECLARED_SYNTHETIC_VERTICAL_ENERGY_V1_ONLY',new_trial_id=reference['trial_id'],
                remaining_blockers=[] if reference['feasibility']=='FEASIBLE' else ['energy_reserve_failure'],result_fingerprint=digest(reference))
            print(name,reference['execution_status'],reference['feasibility'],round(metric['wall_median_seconds'],4),flush=True)
        ledger.append(row)
    save(out/'measurements.json',measurements);save(out/'closure-ledger.json',ledger)
    save(out/'summary.json',{'reevaluated_count':7,'normal_calls':21,'retained_count':25,
        'new_model_counts':dict(collections.Counter(r['feasibility'] for r in measurements)),
        'mixed_scope_closure_view':dict(collections.Counter(r['current_view'] for r in ledger)),
        'warning':'The closure view combines model-tagged new trials and retained prior evidence. It is not a uniform-policy efficacy statistic or real-UAV calibration.'})
    for file,rows in (('measurements.csv',measurements),('closure-ledger.csv',ledger)):
        keys=sorted(set().union(*(r.keys() for r in rows)))
        with (out/file).open('x',encoding='utf-8-sig',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=keys);w.writeheader();w.writerows(rows)
    save(out/'environment.json',{'python':sys.version,'os':platform.platform(),'processor':platform.processor(),
        'method':'Three serial normal repeats, total perf_counter includes outer fingerprint validation and unchanged30s replay budget. No tracemalloc/RSS/browser measurement.',
        'limits':'Original10000events/points,3600simulationseconds,30wallseconds; no wider budget, sampling or threshold changes',
        'scope':'Explicit synthetic parameter input. All previous records are read-only. No Wh, hardware data, parameter fitting or real flight safety claim.'})


def verify(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    from experiments.run_vertical_fixed_plan import verify as previous
    previous(out/'previous158')
    from backend.vertical_fixed_plan import evaluate_vertical_plan
    rows=[]
    for path in sorted(PREVIOUS.glob('*-input.json')):
        v=load(path);expected=load(path.with_name(path.name.replace('-input.json','-result.json')))
        actual=evaluate_vertical_plan(v['plan'],v['candidate'],v['resources'],v['source_bundle'],v['limits'])
        assert digest(actual)==digest(expected),str(path)
        rows.append({'source':str(path),'fingerprint':digest(actual),'equal':True})
    assert len(rows)==32;save(out/'previous32-consistency.json',{'all_equal':True,'count':32,'cases':rows})
    save(out/'summary.json',{'all_equal':True,'count':190,'older_outputs':158,'vertical_fixed_outputs':32})
    print('PASS190 previous research outputs unchanged with model off',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);p.add_argument('--audit');p.add_argument('--verify',action='store_true');args=p.parse_args()
    if args.verify:verify(args.output)
    else:
        if not args.audit:p.error('--audit required before reevaluation')
        run(args.output,args.audit)
