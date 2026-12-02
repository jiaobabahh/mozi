"""Read-only task41 execution, coordinate, timing and independent geometry proof."""
import argparse
import collections
import csv
import math
from pathlib import Path

from algorithms.trajectory_conflicts import digest
from algorithms.predeparture_delay import _comparison
from experiments.run_multi_task_staggering import save,read
from experiments.run_residual_refinement import ROOT,PREVIOUS,SOURCE,gzread
from experiments.fixed_plan_pair_audit import audit_pairs


def expected_distance_proofs(plan, candidate):
    """Independent straight-line radial truth, NOT the local search/detector.

    This function is explicitly limited to the frozen dense mathematical case.
    All endpoints must match the20 declared9-degree ENU diameters before use.
    """
    from algorithms.trajectory_conflicts import Config,to_enu
    cfg=Config(**plan['detector_config']);ids=sorted(plan['task_order']);rows=[]
    waits={did:[candidate['fixed_schedule'][tid]['wait_seconds'] for tid in plan['task_order'][did]] for did in ids}
    tasks={t['id']:t for t in plan['tasks']}
    for i,did in enumerate(ids):
        assert len(waits[did])==2 and waits[did][0]==waits[did][1]
        angle=math.radians(i*9);home=(-150*math.cos(angle),-150*math.sin(angle),100)
        for tid in plan['task_order'][did]:
            t=tasks[tid];drop=(-home[0],-home[1],100)
            assert math.dist(to_enu(t['home_position'],cfg),home)<1e-6
            assert math.dist(to_enu(t['dropoff_position'],cfg),drop)<1e-6
        for j,other in enumerate(ids[:i]):
            theta=(i-j)*9;lag=abs(waits[did][0]-waits[other][0])
            rows.append({'pair':[other,did],'angle_degrees':theta,'lag_seconds':lag,
                'same_leg_infinite_line_min_horizontal_m':15*abs(math.cos(math.radians(theta/2)))*lag})
    assert len(rows)==190
    span=max(w[0] for w in waits.values())-min(w[0] for w in waits.values())
    cross=15*math.sin(math.radians(4.5))*(50-span)
    stationary=150*math.sin(math.radians(9))
    # Outbound/return center gaps are >=50-span. Original first/second flights
    # don't overlap even at maximum wait. All ground locations are endpoints.
    assert span<=38 and cross>10 and stationary>10
    assert all(r['same_leg_infinite_line_min_horizontal_m']>10 for r in rows)
    return {'scope':'Frozen synthetic radial20 case only','pairs':rows,'pair_count':190,
        'minimum_same_leg_horizontal_m':min(r['same_leg_infinite_line_min_horizontal_m'] for r in rows),
        'cross_leg_lower_bound_m':cross,'endpoint_to_other_line_lower_bound_m':stationary,
        'same_leg_rule':'15*abs(cos(theta/2))*abs(wait_i-wait_j)',
        'cross_leg_rule':'15*sin(4.5deg)*(50-wait_span)',
        'cross_mission_time_evidence':'Latest first return149 < earliest second airborne181; stationary endpoints separately bounded',
        'truth_origin':'Independent constant-velocity line geometry and original hand timetable; not executor/detector outputs'}


def verify(root):
    dense=root/'dense-study';summary=read(dense/'summary.json');search=gzread(dense/'full-search.json.gz')
    selected=gzread(dense/'selected-result.json.gz');old=PREVIOUS/'validated/dense-study'
    baseline=read(old/'BASELINE-result.json');a_only=read(old/'A_ONLY-result.json');seed=read(old/'selected-result.json')
    original=read(SOURCE)['original'];plan=original['plan'];resources=original['resources'];checks=[]
    assert summary['deterministic'] and len({r['result_fingerprint'] for r in summary['runs']})==1
    assert read(dense/'selected-pair-audit.json')['status']=='PASS'
    for path in sorted(dense.glob('LOCAL_*.json.gz')):
        item=gzread(path);row=item['result'];e=row['execution'];m=row['metrics'];c=item['candidate']
        assert row['result_fingerprint']==digest({k:v for k,v in row.items() if k!='result_fingerprint'})
        if not row['hard_constraints_pass']:
            checks.append({'candidate':path.stem,'full':False,'classification':row['classification'],'reasons':row['reasons']});continue
        assert e['execution_status']=='COMPLETE' and m['completed_tasks']==40 and m['pairs']==190 and m['on_time_orders']==40
        cf=e['conflict_analysis'];assert cf['stats']['known_pair_seconds']==60800 and cf['stats']['unknown_pair_seconds']==0
        assert e['frozen_assignments']==plan['assignments'] and e['task_order']==plan['task_order']
        assert e['executed_resource_reference']['status']=='PASS' and len(e['executed_reservations'])==140
        assert m['ledger_complete'] and len(e['resource_ledger'])==440
        assert all(v['seconds']==30 for v in e['service_checks'])
        old_e=baseline['result']['execution']
        for tid,ms in e['milestones'].items():
            old_ms=old_e['milestones'][tid];w=c['fixed_schedule'][tid]['wait_seconds']
            assert c['fixed_schedule'][tid]['locked_charge'] is None
            for k in ('task_start','pickup_complete','first_airborne_motion','dropoff_arrival','delivered_at',
                      'station_arrival','landing_complete','turnaround_complete'):
                assert math.isclose(ms[k],old_ms[k]+w,abs_tol=1e-9)
            old_nodes=old_e['motion_evidence'][tid]['nodes'];new_nodes=e['motion_evidence'][tid]['nodes']
            assert [(r['id'],r['position']) for r in old_nodes]==[(r['id'],r['position']) for r in new_nodes]
            assert all(math.isclose(r['time'],v['time']+(w if v['time']>=old_ms['task_start'] else 0),abs_tol=1e-9)
                       for r,v in zip(new_nodes,old_nodes))
        assert all(abs(v['conservation_error_percentage_points'])<1e-7 for v in e['energy_balance'].values())
        checks.append({'candidate':c['candidate_id'],'full':True,'classification':row['classification'],
            'tasks':40,'pairs':190,'known_pair_seconds':60800,'resource_reference':'PASS','same_nodes_and_positions':True,
            'conflicts':m['conflicts'],'wait_seconds':m['total_wait_seconds']})
        del item,row,e,c
    assert len(checks)==search['unique_evaluations']
    row=selected['result'];assert row['classification']=='PASS' and row['metrics']['conflicts']==0
    proof=expected_distance_proofs(plan,selected['candidate'])
    save(root/'independent-geometry-proof.json',proof)
    four={}
    for label,item in [('BASELINE',baseline),('A_ONLY',a_only),('MULTI_STAGGER',seed),('REFINED_MULTI_STAGGER',selected)]:
        e=item['result']['execution'];m=item['result']['metrics'];peak=collections.defaultdict(int);usage=collections.defaultdict(float)
        for r in e['resource_ledger']:peak[r['pool_id']]=max(peak[r['pool_id']],r['occupied_after'])
        for r in e['executed_reservations']:
            for claim in resources['stations'][0]['action_claims'][r['action']]:usage[claim['pool_id']]+=(r['end']-r['start'])*claim['units']
        four[label]={'candidate_fingerprint':item['candidate']['payload_fingerprint'],
            'result_fingerprint':item['result']['result_fingerprint'],'metrics':m,'classification':item['result']['classification'],
            'pool_peak':dict(peak),'pool_unit_seconds':dict(usage),
            'battery_final_min':min(v['final_percent'] for v in e['energy_balance'].values()),
            'battery_final_max':max(v['final_percent'] for v in e['energy_balance'].values()),
            'comparison_to_multi':_comparison(seed['result']['execution']['conflict_analysis'],e['conflict_analysis'])}
    save(root/'four-way-comparison.json',four)
    def calendar(value):
        result=collections.Counter()
        for r in value['execution']['resource_ledger']:
            result[(r['time'],r['pool_id'],r['operation'],r['status'])]+=r['units']
        return result
    assert calendar(row)==calendar(seed['result'])
    same_pool_calendar={'status':'PASS','same_global_pool_time_series':True,
        'meaning':'Same multiset of complete-chain waits; pool usage identical at every acquisition/release time. Task/drone owners differ and were revalidated, not copied.',
        'changes':[]}
    for tid,r in selected['candidate']['fixed_schedule'].items():
        old=seed['candidate']['fixed_schedule'][tid]
        if r['wait_seconds']!=old['wait_seconds']:
            same_pool_calendar['changes'].append({'task_id':tid,'drone_id':r['drone_id'],
                'old_wait_seconds':old['wait_seconds'],'new_wait_seconds':r['wait_seconds'],
                'delivery_shift_vs_seed_seconds':r['wait_seconds']-old['wait_seconds']})
    save(root/'selected-resource-and-order-changes.json',same_pool_calendar)
    # Frontier representatives are full stored executions, not interpolated
    # points on a chart. Audit each distinct count/wait pair independently.
    representatives={};frontier=set(search['pareto_candidate_fingerprints'])
    for entry in search['evaluated']:
        if entry['candidate_fingerprint'] in frontier:
            axes=(entry['metrics']['conflicts'],entry['metrics']['total_wait_seconds'])
            representatives.setdefault(axes,entry)
    tradeoff=[]
    for (n,w),entry in sorted(representatives.items(),key=lambda v:(v[0][1],v[0][0])):
        item=gzread(dense/(entry['candidate_id']+'.json.gz'))
        proof=audit_pairs(item['result']['execution'],plan['detector_config'],end=320)
        assert proof['status']=='PASS' and proof['pair_count']==190
        save(root/('frontier-'+entry['candidate_id']+'-pair-audit.json'),proof)
        tradeoff.append({'candidate_id':entry['candidate_id'],'conflicts':n,'wait_seconds':w,
            'delivery_delta_seconds':entry['metrics']['total_delivery_delta_seconds'],
            'new_windows_vs_multi':entry['comparison_to_seed']['new_event_count'],
            'eliminated_windows_vs_multi':entry['comparison_to_seed']['eliminated_event_count'],
            'classification':entry['classification'],'pair_audit':'PASS','pairs':190,'move':entry['move']})
    save(root/'wait-conflict-tradeoff.json',tradeoff)
    with (root/'wait-conflict-tradeoff.csv').open('x',encoding='utf8',newline='') as f:
        fields=[k for k in tradeoff[0] if k!='move'];w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows({k:r[k] for k in fields} for r in tradeoff)
    save(root/'full-execution-verification.json',{'status':'PASS','checked':checks,'selected_all_constraints_pass':True,
        'selected_zero_is_full_fleet_not_target_pairs_only':True,'small_repeated_cases':len(read(root/'small-study/summary.json')),
        'comparison_scope':'Four groups reuse exact same original plan/config/assignments; old three outputs reused read-only',
        'previous_pair_audits':'Task40 archived three190-pair proofs protected by manifest; no silent recomputation',
        'new_frontier_pair_audits':len(tradeoff)})
    print('PASS',len(checks),'full candidate proofs; selected0 conflicts; independent190-pair radial proof; frontier',tradeoff,flush=True)


def minimum_witness(root):
    from algorithms.trajectory_conflicts import Config
    from experiments.verify_dense_attribution import archived_position
    plan=read(SOURCE)['original']['plan'];cfg=Config(**plan['detector_config'])
    selected=gzread(root/'dense-study/selected-result.json.gz')
    execution=selected['result']['execution'];assert execution['coverage_status']=='FULL'
    raw={did:archived_position(execution['trajectories'][did],56,cfg) for did in ('D','S')}
    a,b=raw['D']['enu_m'],raw['S']['enu_m'];h=math.hypot(a[0]-b[0],a[1]-b[1])
    expected=30*math.cos(math.radians(67.5))
    assert math.isclose(h,expected,abs_tol=1e-6) and h>cfg.horizontal_m
    save(root/'selected-minimum-position-witness.json',{'status':'PASS','pair':['D','S'],'time':56,
        'raw_trajectory_brackets':raw,'horizontal_m':h,'vertical_m':abs(a[2]-b[2]),
        'distance3d_m':math.dist(a,b),'independent_expected_horizontal_m':expected,
        'evidence_scope':'One attained minimum witness plus independent190-pair all-time bounds; no synthetic position added to the trajectory'})
    print('PASS D/S@56s raw minimum',h,'m',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=ROOT);p.add_argument('--witness-only',action='store_true')
    args=p.parse_args();minimum_witness(args.root) if args.witness_only else verify(args.root)
