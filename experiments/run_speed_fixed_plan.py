"""Serial synthetic executions, manual truth evidence and read-only compatibility."""
import argparse
import copy
import csv
import hashlib
import json
from pathlib import Path
import platform
import statistics
import sys
import time

from backend.speed_fixed_plan import evaluate_speed_plan
from backend.fixed_plan_replay_p3 import evaluate_fixed_plan
from algorithms.trajectory_conflicts import digest, to_enu, Config
from experiments.speed_fixed_plan_fixtures import fixture, NAMES, TRUTH
from experiments.fixed_plan_pair_audit import audit_pairs


def load(path):return json.loads(Path(path).read_text(encoding='utf8'))
def save(path,value):
    with path.open('x',encoding='utf8') as stream:json.dump(value,stream,ensure_ascii=False,allow_nan=False,indent=2)


def run(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[]
    for name in NAMES:
        p,c,r,l=fixture(name);before=digest([p,c,r,l]);walls=[];metrics=[];reference=None
        save(out/(name+'-input.json'),{'plan':p,'candidate':c,'resource_model':r,'limits':l})
        for _ in range(3):
            measure={};began=time.perf_counter();value=evaluate_speed_plan(p,c,r,l,measurements=measure)
            walls.append(time.perf_counter()-began);metrics.append(measure)
            if reference is None:reference=value
            else:assert value==reference,name
            assert before==digest([p,c,r,l]),name
        save(out/(name+'-result.json'),reference)
        if name=='twenty':
            audits={side:audit_pairs(reference[side],p['detector_config'],end=p['window']['end']) for side in ('baseline','candidate')}
            assert all(a['status']=='PASS' and a['pair_count']==190 for a in audits.values())
            save(out/'twenty-pair-audit.json',audits)
        a=reference['candidate'] or {};b=reference['baseline'] or {};analysis=a.get('conflict_analysis')
        def median_stage(side,key):
            values=[m.get(side,{}).get(key) for m in metrics]
            return statistics.median(values) if all(v is not None for v in values) else None
        row={'case':name,'status':reference['status'],'evaluation':reference['evaluation'],'repeated_equal':True,'input_unchanged':True,
             'result_fingerprint':digest(reference),'input_fingerprint':before,'fleet_size':len(p['drones']),'tasks':len(p['tasks']),
             'wall_median_seconds':statistics.median(walls),'wall_min_seconds':min(walls),'wall_max_seconds':max(walls),
             'wall_samples_seconds':walls,'stage_samples':metrics,'validation_seconds':statistics.median([m.get('validation_seconds',0) for m in metrics]),
             'baseline_execution_seconds':median_stage('baseline','execution_seconds'),
             'candidate_execution_seconds':median_stage('candidate','execution_seconds'),
             'candidate_compile_seconds':median_stage('candidate','compile_seconds'),
             'candidate_event_seconds':median_stage('candidate','event_seconds'),
             'candidate_intended_reference_seconds':median_stage('candidate','intended_reference_seconds'),
             'candidate_executed_reference_seconds':median_stage('candidate','executed_reference_seconds'),
             'candidate_detection_seconds':median_stage('candidate','detector_seconds'),
             'events':len(a.get('events',[])) if reference['candidate'] is not None else None,
             'trajectory_points':sum(map(len,a.get('trajectories',{}).values())) if reference['candidate'] is not None else None,
             'resource_ledger_rows':len(a.get('resource_ledger',[])) if reference['candidate'] is not None else None,
             'reservations':len(a.get('executed_reservations',[])) if reference['candidate'] is not None else None,
             'delivered_orders':sum(x['state']=='DELIVERED' for x in a.get('order_results',[])) if reference['candidate'] is not None else None,
             'candidate_coverage':a.get('coverage_status'),'baseline_status':b.get('execution_status'),
             'baseline_conflicts':len(b['conflict_analysis']['events']) if b.get('conflict_analysis') else None,
             'candidate_conflicts':len(analysis['events']) if analysis else None,
             'unknown_pair_seconds':analysis['stats']['unknown_pair_seconds'] if analysis else None,
             'candidate_reasons':reference['reasons'],'formal_budget_aborted':reference['status']=='ABORTED'}
        rows.append(row);print(name,row['status'],row['evaluation'],round(row['wall_median_seconds'],4),flush=True)
    save(out/'measurements.json',rows);save(out/'independent-truth.json',TRUTH)
    save(out/'environment.json',{'os':platform.platform(),'python':sys.version,'processor':platform.processor(),
         'method':'Three serial normal repeats, perf_counter wall; audits and hashing outside timing; no tracemalloc or RSS measurement',
         'limits':'Original P3 max10000 events/points,3600sim seconds,30wall seconds; no wider diagnostic budget',
         'scope':'Independent fixed-assignment synthetic replay, not DeliveryRun or real aircraft'})
    with (out/'measurements.csv').open('x',encoding='utf-8-sig',newline='') as stream:
        keys=[k for k in rows[0] if k not in ('wall_samples_seconds','stage_samples','candidate_reasons')]
        writer=csv.DictWriter(stream,fieldnames=keys,extrasaction='ignore');writer.writeheader();writer.writerows(rows)
    # Explicit cross-stage provenance: repeat the analytic case using P3's
    # LocalFrame realization. Never claim raw Task32 coordinates are byte-equal.
    old=load('logs/task32-speed-adjustment-20261029-01/final-study/crossing-result.json')
    current=load(out/'two_clear-result.json')
    old_c=next(v for v in old['candidates'] if v['id']==old['selected_candidate_id'])
    proof={'source_task32_study_id':old['study_id'],'source_task32_input_fingerprint':old['input_fingerprint'],
           'source_candidate_id':old_c['id'],'execution_trial_id':current['trial_id'],
           'mapping':{'A':'TA1','B':'TB1'},'speed_scale_preserved':old_c['scales_by_drone']['A']==.8,
           'coordinate_identity_claim':'Distinct declared ENU versus LocalFrame realizations; source P3 nodes exactly preserved within execution',
           'task32_primary_milestones':old_c['timelines']['A']['milestones'],
           'executed_primary_milestones':current['candidate']['milestones']['TA1']}
    assert proof['speed_scale_preserved']
    assert old_c['timelines']['A']['milestones']['delivered_at']['candidate_time']==current['candidate']['milestones']['TA1']['delivered_at']
    save(out/'cross-stage-provenance.json',proof)


def verify(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[]
    old=load('logs/task31-p3-memory-closeout-20261028-01/legacy-and-p3-compatibility.json')['cases']
    for item in old:
        p=load(item['source']);value=evaluate_fixed_plan(p['plan'],p['candidate'],p['resource_model'],p.get('limits'))
        fp=digest(value);assert fp==item['fingerprint'],item['source']
        rows.append({'source':item['source'],'fingerprint':fp,'equal':True})
    assert len(rows)==73
    save(out/'legacy-output-consistency.json',{'count':73,'all_equal':True,'cases':rows})
    from algorithms.preflight_speed import study
    from experiments.speed_adjustment_fixtures import NAMES as old_names
    speed_rows=[]
    for name in old_names:
        path=Path('logs/task32-speed-adjustment-20261029-01/final-study')
        src=load(path/(name+'-input.json'));previous=load(path/(name+'-result.json'))
        now=study(src['plan'],Config(**src['detector_config']),src['candidates'])
        assert digest(now)==digest(previous),name
        speed_rows.append({'case':name,'fingerprint':digest(now),'equal':True})
    save(out/'task32-output-consistency.json',{'count':len(speed_rows),'all_equal':True,'cases':speed_rows})
    print('PASS73 legacy outputs and14 speed-trajectory outputs unchanged')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--verify',action='store_true')
    args=parser.parse_args();(verify if args.verify else run)(args.output)
