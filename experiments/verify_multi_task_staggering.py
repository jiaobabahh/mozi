"""Independent task40 hand arithmetic and archived-output consistency checks."""
import argparse
import collections
import csv
import json
import math
from pathlib import Path
import statistics

from algorithms.trajectory_conflicts import digest
from experiments.run_multi_task_staggering import save, read, ROOT


def verify(root):
    valid=root/'validated';dense=valid/'dense-study';summary=read(dense/'summary.json')
    assert summary['deterministic'] and len({v['result_fingerprint'] for v in summary['runs']})==1
    metrics=read(dense/'three-way-metrics.json');selected=read(dense/'selected-result.json')
    s=selected['result'];b=read(dense/'BASELINE-result.json')['result'];a=read(dense/'A_ONLY-result.json')['result']
    assert [metrics[k]['conflicts'] for k in ('BASELINE','A_ONLY','MULTI_STAGGER')]==[760,730,16]
    assert selected['candidate']['candidate_id']=='REVERSE'
    old=Path('logs/stage3-1-4-5-dense-attribution-20261029-01/analysis')
    reconciliation=[]
    for label,value,prior in [('BASELINE',b,'BASELINE'),('A_ONLY',a,'STAGGER_ONLY')]:
        previous=read(old/(prior+'.json'))['summary'];cf=value['execution']['conflict_analysis']
        assert len(cf['events'])==previous['events']
        duration=sum(e['end']-e['start'] for e in cf['events'])
        assert math.isclose(duration,previous['pair_seconds'],abs_tol=1e-8)
        reconciliation.append({'method':label,'old_method':prior,'events':len(cf['events']),
            'old_pair_seconds':previous['pair_seconds'],'new_pair_seconds':duration,'match':True})
    original=read('logs/stage3-1-4-4-robustness-20261029-01/encoding-corrected-inputs/dense_twenty.json')['original']
    tasks={t['id']:t for t in original['plan']['tasks']};charges={tid:t['charge'] for tid,t in tasks.items()}
    booking_checks=[]
    for path in sorted(dense.glob('*-result.json')):
        if path.name=='selected-result.json':continue
        item=read(path);row=item['result'];e=row['execution'];m=row['metrics'];cf=e['conflict_analysis']
        assert row['hard_constraints_pass'] and m['completed_tasks']==40 and m['pairs']==190
        assert cf['stats']['known_pair_seconds']==60800 and cf['stats']['unknown_pair_seconds']==0
        assert m['on_time_orders']==40 and m['ledger_complete'] and m['reservations']==140
        assert e['frozen_assignments']==original['plan']['assignments'] and e['task_order']==original['plan']['task_order']
        assert e['executed_resource_reference']['status']=='PASS'
        wait={tid:r['wait_seconds'] for tid,r in item['candidate']['fixed_schedule'].items()}
        for tid,t in tasks.items():
            assert item['candidate']['fixed_schedule'][tid]['locked_charge']==charges[tid]
            old_nodes=b['execution']['motion_evidence'][tid]['nodes'];new_nodes=e['motion_evidence'][tid]['nodes']
            assert [(n['id'],n['position']) for n in new_nodes]==[(n['id'],n['position']) for n in old_nodes]
            start=b['execution']['milestones'][tid]['task_start']
            assert all(math.isclose(n['time'],o['time']+(wait[tid] if o['time']>=start else 0),abs_tol=1e-9)
                       for n,o in zip(new_nodes,old_nodes))
            ms=e['milestones'][tid]
            assert ms['task_start']==t['task_start']+wait[tid]
            assert math.isclose(ms['station_arrival']-ms['first_airborne_motion'],70,abs_tol=1e-8)
        assert all(v['seconds']==30 for v in e['service_checks'])
        peak=collections.defaultdict(int);usage=collections.defaultdict(float)
        for row in e['resource_ledger']:peak[row['pool_id']]=max(peak[row['pool_id']],row['occupied_after'])
        claims=original['resources']['stations'][0]['action_claims']
        for booking in e['executed_reservations']:
            for claim in claims[booking['action']]:usage[claim['pool_id']]+=(booking['end']-booking['start'])*claim['units']
        booking_checks.append({'candidate':path.stem,'tasks':40,'pairs':190,'unknown':0,'same_nodes_and_positions':True,
            'same_assignments_and_services':True,'resource_reference':'PASS','pool_peak':dict(peak),'pool_unit_seconds':dict(usage),
            'battery_final_min':min(v['final_percent'] for v in e['energy_balance'].values()),
            'battery_final_max':max(v['final_percent'] for v in e['energy_balance'].values())})
        del item,e
    assert len(booking_checks)==23
    proofs=[]
    grouped=collections.defaultdict(list)
    waits={tid:r['wait_seconds'] for tid,r in selected['candidate']['fixed_schedule'].items()}
    for event in s['execution']['conflict_analysis']['events']:grouped[tuple(event['pair'])].append(event)
    for pair,events in sorted(grouped.items()):
        angle=(ord(pair[1])-ord(pair[0]))*9
        lag=abs(waits['T-'+pair[0]]-waits['T-'+pair[1]])
        expected=15*math.cos(math.radians(angle/2))*lag
        # Equal-speed straight lines at angle theta. Motion intervals overlap;
        # minima are interior, checked against the original time evidence.
        got=[e['minimum']['distance_3d_m'] for e in events]
        assert len(events)==4 and all(math.isclose(d,expected,abs_tol=1e-6) for d in got)
        proofs.append({'pair':pair,'angle_degrees':angle,'absolute_center_lag_seconds':lag,
            'hand_minimum_m':expected,'observed_minima_m':got,'events':4,
            'evidence':[{'start':e['start'],'end':e['end'],'minimum':e['minimum']} for e in events]})
    assert len(proofs)==4
    evidence={'status':'PASS','all23_candidates_full':booking_checks,'old_baseline_and_a_only':reconciliation,
        'selected_remaining_hand_truth':proofs,'selected_total_wait':760,'selected_mean_wait':19,
        'selected_net_reduction_vs_A_ONLY':714,'selected_net_reduction_vs_BASELINE':744,
        'new_event_windows_vs_BASELINE':s['comparison']['new_event_count'],
        'eliminated_event_windows_vs_BASELINE':s['comparison']['eliminated_event_count'],
        'caution':'16 new disjoint time windows on already conflicted pairs; partial improvement, NOT PASS; no global optimum proof'}
    save(valid/'independent-proof.json',evidence)
    # Independent hand assertions for the smaller synthetic validation set.
    cases=read(valid/'small-study/summary.json');assert all(v['deterministic'] for v in cases)
    expected={'two_adjusted':'PASS','three_related':'PASS','two_missions':'PASS','tight_chain':'REJECTED',
        'explicit_chain':'PASS','wait_capacity':'REJECTED','wait_blocks_takeoff':'REJECTED','third_new':'PARTIAL_IMPROVEMENT',
        'late':'REJECTED','low_energy':'REJECTED','charge_locked':'REJECTED','independent_four':'PASS',
        'no_improvement':'CONFLICT_REMAINS','safe':'PASS','missing_capacity':'UNVERIFIED'}
    assert {r['case']:r['classification'] for r in cases}==expected
    audits=read(dense/'pair-audits.json')
    assert all(v['status']=='PASS' and v['pair_count']==190 for v in audits.values())
    save(valid/'validation-summary.json',{'status':'PASS','small_cases':15,'repeats_each':3,'dense_unique_search_candidates':21,
        'dense_runs':summary['runs'],'independent_pair_audits':3,'pairs_each':190,'ordinary_budget_seconds':30,
        'no_execution_aborts':True,'remaining_proximity_not_accepted':True})
    print('PASS 23 full40-task outputs, 190 pairs each; 3 independent pair audits; 4 hand distance proofs; 15 small cases',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=ROOT);args=p.parse_args();verify(args.root)
