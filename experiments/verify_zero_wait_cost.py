"""Task42 paired rejection/decision audit and complete final-plan verification."""
import argparse
import collections
import csv
import math
from pathlib import Path
import statistics

from algorithms.trajectory_conflicts import Config,digest
from experiments.zero_wait_cost_study import ROOT,PREVIOUS,BASELINE,SOURCE
from experiments.run_multi_task_staggering import save,read
from experiments.run_residual_refinement import gzread
from experiments.verify_residual_refinement import expected_distance_proofs
from experiments.verify_dense_attribution import archived_position


def verify(root):
    valid=root/'validated';summary=read(valid/'paired-summary.json');assert summary['same_stream_and_decisions']
    pairchecks=[]
    for repeat in range(1,4):
        p=read(valid/'paired-study'/f'PLAIN-{repeat}-trace.json')
        a=read(valid/'paired-study'/f'ACCELERATED-{repeat}-trace.json')
        assert p['decision_fingerprint']==a['decision_fingerprint']
        assert len(p['proposals'])==len(a['proposals'])==63
        checked=[]
        for x,y in zip(p['proposals'],a['proposals']):
            assert (x['position'],x['move'],x['vector_fingerprint'],x['accepted'])==(
                y['position'],y['move'],y['vector_fingerprint'],y['accepted'])
            if y['path'] in ('FULL_EXECUTION','FULL_CACHE'):
                assert x['full_result']['result_fingerprint']==y['full_result']['result_fingerprint']
            if y['path'] in ('PRESCREEN_REJECT','REJECTION_CACHE'):
                assert not x['accepted'];reason=y['rejection_evidence']
                if reason['code']=='KNOWN_NODE_PROXIMITY':
                    assert any(e['pair']==reason['pair'] and e['start']<=reason['time']<=e['end']
                        for e in x['full_result']['known_intervals'])
                    assert reason['horizontal_m']<10-1e-4 and reason['vertical_m']<5-1e-4
                else:
                    assert x['full_result']['actual_execution_status']!='COMPLETE' or any(
                        v=='FAIL' for v in x['full_result']['constraints'].values())
                checked.append({'position':x['position'],'reason':reason,'full_control_rejected':True})
            if y['accepted']:
                m=y['full_result']['metrics'];assert m['conflicts']==0 and m['unknown_pair_seconds']==0 and m['pairs']==190
                assert m['completed_tasks']==40 and m['on_time_orders']==40 and m['ledger_complete']
        pairchecks.append({'repeat':repeat,'prescreen_proofs':checked,'all_63_decisions_match':True,
            'plain_executions':p['counts']['full_executions'],'accelerated_executions':a['counts']['full_executions']})
    selected=gzread(valid/'paired-study/ACCELERATED-selected.json.gz')
    baseline=read(BASELINE);seed=gzread(PREVIOUS/'dense-study/selected-result.json.gz');original=read(SOURCE)['original']
    plan=original['plan'];cfg=Config(**plan['detector_config']);e=selected['result']['execution'];m=selected['result']['metrics']
    assert selected['result']['classification']=='PASS' and m['conflicts']==0 and m['unknown_pair_seconds']==0
    assert m['completed_tasks']==m['on_time_orders']==40 and m['pairs']==190 and m['ledger_complete']
    assert e['frozen_assignments']==plan['assignments'] and e['task_order']==plan['task_order']
    assert e['conflict_analysis']['stats']['known_pair_seconds']==60800
    assert e['executed_resource_reference']['status']=='PASS' and len(e['executed_reservations'])==140
    assert not e['unreleased_resources'] and all(v['seconds']==30 for v in e['service_checks'])
    costs=[]
    for did,chain in sorted(plan['task_order'].items()):
        for i,tid in enumerate(chain):
            s=selected['candidate']['fixed_schedule'][tid];old=seed['candidate']['fixed_schedule'][tid]
            now=e['milestones'][tid];base=baseline['result']['execution']['milestones'][tid]
            for k in ('task_start','pickup_complete','first_airborne_motion','dropoff_arrival','delivered_at',
                      'station_arrival','landing_complete','turnaround_complete'):
                assert math.isclose(now[k],base[k]+s['wait_seconds'],abs_tol=1e-9)
            before=baseline['result']['execution']['motion_evidence'][tid]['nodes'];after=e['motion_evidence'][tid]['nodes']
            assert [(n['id'],n['position']) for n in before]==[(n['id'],n['position']) for n in after]
            assert all(math.isclose(a['time'],b['time']+(s['wait_seconds'] if b['time']>=base['task_start'] else 0),abs_tol=1e-9)
                       for b,a in zip(before,after))
            prior=e['milestones'][chain[i-1]] if i else None
            costs.append({'drone_id':did,'task_id':tid,'old_wait_seconds':old['wait_seconds'],
                'new_wait_seconds':s['wait_seconds'],'wait_reduction_seconds':old['wait_seconds']-s['wait_seconds'],
                'new_start':now['task_start'],'delivered_at':now['delivered_at'],'deadline_at':310,
                'ready_at':now['ready_at'],'idle_before_pickup_seconds':now['task_start']-(prior['ready_at'] if prior else 0)})
        times={r['time'] for r in e['trajectories'][did]}
        assert {float(i) for i in range(0,321,5)}<=times
    assert sum(v['new_wait_seconds'] for v in costs)==658
    assert all(abs(v['conservation_error_percentage_points'])<1e-7 for v in e['energy_balance'].values())
    assert all(math.isclose(v['final_percent'],seed['result']['execution']['energy_balance'][did]['final_percent'],abs_tol=1e-7)
               for did,v in e['energy_balance'].items())
    proof=expected_distance_proofs(plan,selected['candidate'])
    proof['cross_mission_time_evidence']='Latest first return146 < earliest second airborne181; endpoint occupations separately bounded'
    proof['scope']='Task42 frozen20-UAV radial synthetic plan, same original geometry and detector settings'
    save(valid/'independent-geometry-proof.json',proof)
    raw={did:archived_position(e['trajectories'][did],58.5,cfg) for did in ('A','R')}
    a,b=raw['A']['enu_m'],raw['R']['enu_m'];h=math.hypot(a[0]-b[0],a[1]-b[1])
    expected=45*math.cos(math.radians(76.5));assert math.isclose(h,expected,abs_tol=1e-6) and h>10
    save(valid/'minimum-position-witness.json',{'pair':['A','R'],'time':58.5,'raw_brackets':raw,
        'horizontal_m':h,'vertical_m':abs(a[2]-b[2]),'independent_expected_m':expected,'threshold_m':10})
    with (valid/'final-task-wait-cost.csv').open('x',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(costs[0]));w.writeheader();w.writerows(costs)
    records=[('TASK41_ZERO_CONFLICT',seed),('TASK41_LOW_COST_752',gzread(PREVIOUS/'dense-study/LOCAL_R2_025.json.gz')),
        ('TASK41_LOW_COST_756',gzread(PREVIOUS/'dense-study/LOCAL_R2_023.json.gz')),('TASK42_OPTIMIZED',selected)]
    comparison={}
    for name,item in records:
        v=item['result'];execution=v['execution'];peak=collections.defaultdict(int);usage=collections.defaultdict(float)
        for r in execution['resource_ledger']:peak[r['pool_id']]=max(peak[r['pool_id']],r['occupied_after'])
        for booking in execution['executed_reservations']:
            for claim in original['resources']['stations'][0]['action_claims'][booking['action']]:
                usage[claim['pool_id']]+=(booking['end']-booking['start'])*claim['units']
        comparison[name]={'classification':v['classification'],'metrics':v['metrics'],'pool_peak':dict(peak),
            'pool_unit_seconds':dict(usage),'candidate_fingerprint':item['candidate']['payload_fingerprint'],
            'result_fingerprint':v['result_fingerprint'],'waits':{t:r['wait_seconds'] for t,r in item['candidate']['fixed_schedule'].items()}}
    save(valid/'four-way-comparison.json',comparison)
    # The complete pilot remains immutable, including the actual regression.
    import hashlib
    for f in read(root/'pilot-manifest.json')['files']:
        with Path(f['path']).open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==f['sha256']
    save(valid/'verification.json',{'status':'PASS','all_paired_streams_match':True,'paired_checks':pairchecks,
        'tasks':40,'pairs':190,'known_pair_seconds':60800,'unknown':0,'conflicts':0,'on_time':40,
        'all_original_nodes_and_services_retained':True,'five_second_samples_preserved':True,'old_wait_seconds':760,
        'new_wait_seconds':658,'reduction_seconds':102,'pilot_regression_preserved':True,
        'scope':'No global optimality or real-world flight safety claim'})
    print('PASS all3 paired63-proposal streams; full result hashes equal on survivors; prescreen witnesses match controls;658s/0events/40tasks/190pairs',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=ROOT);a=p.parse_args();verify(a.root)
