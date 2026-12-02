"""Independent arithmetic/ledger reconciliation over compact read-only outputs."""
import collections
import copy
import hashlib
import json
import math
from pathlib import Path

from algorithms.trajectory_conflicts import Config,finite,to_enu
from experiments.dense_conflict_attribution import ROOT,METHODS,SOURCE,save,write_csv,analytic_crossing_minimum,iter_named_objects


def archived_position(rows,at,config):
    """Trusted complete replay only; preserve actual array-index/raw-row proof."""
    import bisect
    if not finite(at) or not rows:raise ValueError('Known query time and nonempty archive required')
    times=[r['time'] for r in rows]
    if any(not finite(t) for t in times) or any(b<=a for a,b in zip(times,times[1:])):
        raise ValueError('Strict finite stored time order required')
    i=bisect.bisect_right(times,at)-1
    if i<0 or at>times[-1]:raise ValueError('No extrapolation beyond archived positions')
    j=i if at==times[i] else i+1
    if times[j]-times[i]>config.max_gap_s:raise ValueError('No interpolation across a stored gap')
    fraction=0 if i==j else (at-times[i])/(times[j]-times[i])
    a,b=(to_enu(rows[k]['position'],config) for k in (i,j))
    return {'time':at,'source_array_indices':[i,j],'raw_rows':[copy.deepcopy(rows[i]),copy.deepcopy(rows[j])],
            'fraction':fraction,'enu_m':[x+(y-x)*fraction for x,y in zip(a,b)],
            'scope':'Only certified complete fault-free replay, not arbitrary history interpolation'}


def vertical_witness(root=ROOT):
    source=json.loads((root/'source-manifest.json').read_text())['files'][0]
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest()==source['sha256']
    for method,group in iter_named_objects(SOURCE,4,('SPEED_VERTICAL',)):
        e=group['execution'];cf=e['conflict_analysis'];config=Config(**cf['config'])
        assert e['coverage_status']=='FULL' and not cf['unknown']
        at=52.5;a=archived_position(e['trajectories']['A'],at,config);rows=[]
        assert any(x['kind']=='LAYER_CRUISE' and x['start']<=at<x['end'] for x in e['motion_evidence']['T-A']['phase_segments'])
        for did in ('S','T'):
            b=archived_position(e['trajectories'][did],at,config)
            horizontal=math.hypot(a['enu_m'][0]-b['enu_m'][0],a['enu_m'][1]-b['enu_m'][1]);vertical=abs(a['enu_m'][2]-b['enu_m'][2])
            assert horizontal<config.horizontal_m and vertical>config.vertical_m
            rows.append({'pair':['A',did],'time':at,'a':a,'b':b,'horizontal_m':horizontal,'vertical_m':vertical,
                         'interpretation':'Horizontal threshold is unmet but vertical separation prevents joint proximity at this archived time'})
        save(root/'analysis/vertical-position-witness.json',{'method':method,'source_sha256':source['sha256'],
             'source_group_fingerprint':group['result_fingerprint'],'points':rows,
             'limitation':'Concrete separation witness, not a complete causal decomposition of height versus compulsory climb-time changes'})
    print('PASS archived SPEED_VERTICAL at52.5s: A/S,A/T horizontal<10m,vertical>5m; no new simulation')


def verify_minimum_evidence(minimum,config):
    positions=[];errors=[]
    for key in ('a','b'):
        ev=minimum[key];fraction=ev['fraction']
        if not finite(fraction) or not 0<=fraction<=1:raise ValueError('Invalid bracket fraction')
        chosen=[]
        for bracket in ev['brackets']:
            rows=[r for r in bracket['raw_samples'] if r['seq']==bracket['chosen_seq']]
            if len(rows)!=1 or rows[0]['position'] is None:raise ValueError('Missing or ambiguous raw chosen position')
            chosen.append(rows[0])
        if len(chosen)!=2 or chosen[1]['time']<chosen[0]['time']:raise ValueError('Ordered pair of brackets required')
        at=chosen[0]['time']+(chosen[1]['time']-chosen[0]['time'])*fraction
        if abs(at-minimum['time'])>1e-7:raise ValueError('Minimum time does not match raw brackets')
        a,b=(to_enu(r['position'],config) for r in chosen)
        xyz=tuple(x+(y-x)*fraction for x,y in zip(a,b));error=math.dist(xyz,ev['enu_m'])
        if error>1e-6:raise ValueError('Minimum position does not reconstruct from raw WGS84 brackets')
        positions.append(xyz);errors.append(error)
    delta=tuple(a-b for a,b in zip(*positions))
    expected={'horizontal_m':math.hypot(*delta[:2]),'vertical_m':abs(delta[2]),'distance_3d_m':math.sqrt(sum(x*x for x in delta))}
    if any(abs(expected[k]-minimum[k])>1e-6 for k in expected):raise ValueError('Distance evidence disagrees with reconstructed positions')
    return {'max_position_error_m':max(errors),'reconstructed_distances':expected}


def verify(root=ROOT):
    folder=root/'analysis';results={};reconciliation=[];position_errors=[]
    for method in METHODS:
        value=json.loads((folder/(method+'.json')).read_text(encoding='utf8'));results[method]=value
        s=value['summary'];n=s['events'];seconds=s['pair_seconds'];audit=s['integrity'];cfg=Config(**s['source_config'])
        assert not audit['duplicate_keys'] and not audit['overlapping_neighbors'] and not audit['tiny_positive_gaps']
        assert audit['max_cell_uncovered_seconds']<=1e-8 and audit['events_crossing_task_boundary']==0
        assert audit['unattributed_pair_seconds']==0 and s['unknown_pair_seconds']==0
        assert len(value['pairs'])==190
        assert sum(r['events'] for r in value['pairs'])==n
        assert sum(r['incident_events'] for r in value['devices'])==2*n
        assert sum(r['event_incidence_at_minimum'] for r in value['tasks'])==2*n
        assert sum(r['event_onsets'] for r in value['time_bins'])==n
        for actual in (sum(r['pair_seconds'] for r in value['pairs']),
                       sum(r['incident_pair_seconds'] for r in value['devices'])/2,
                       sum(r['incident_pair_seconds'] for r in value['tasks'])/2,
                       sum(r['pair_seconds'] for r in value['time_bins'])):
            assert math.isclose(actual,seconds,abs_tol=1e-7)
        for event in value['events']:
            proof=verify_minimum_evidence(event['minimum'],cfg);position_errors.append(proof['max_position_error_m'])
            assert all(x is not None for x in event['task_ids_at_minimum'])
        reconciliation.append({'method':method,'events':n,'pairs':190,'pair_seconds':seconds,
            'event_duration_classes':[s[k] for k in ('short_le_1s','medium_1_to_5s','sustained_ge_5s')],
            'reconciled_devices_tasks_and_time_bins':True,'unattributed_point_events':0})
    assert results['BASELINE']['summary']['events']==760
    assert results['SPEED_ONLY']['summary']['events']==692
    assert results['COMBINED_ALL']['summary']['events']==688
    controls=[];changed_rows=[]
    for method in ('SPEED_ONLY','COMBINED_ALL'):
        ref={r['task_id']:r for r in results['BASELINE']['tasks']};now={r['task_id']:r for r in results[method]['tasks']}
        unchanged=[tid for tid,r in now.items() if ref[tid]['kinematic_fingerprint']==r['kinematic_fingerprint']]
        assert all(tid in unchanged for tid,r in now.items() if r['drone_id']!='A')
        controls.append({'method':method,'unchanged_task_kinematics_vs_baseline':unchanged,
            'changed_tasks':[tid for tid in ref if tid not in unchanged]})
    a={r['task_id']:r for r in results['SPEED_ONLY']['tasks']};b={r['task_id']:r for r in results['COMBINED_ALL']['tasks']}
    assert all(a[k]['kinematic_fingerprint']==b[k]['kinematic_fingerprint'] for k in a if k!='T-A')
    for before,after in (('BASELINE','SPEED_ONLY'),('BASELINE','COMBINED_ALL'),('SPEED_ONLY','COMBINED_ALL')):
        cmp=json.loads((folder/(before+'__'+after+'.json')).read_text(encoding='utf8'))
        delta={tuple(r['pair']):r for r in cmp['pairs']}
        left={(r['a'],r['b']):r for r in results[before]['pairs']};right={(r['a'],r['b']):r for r in results[after]['pairs']}
        for pair,x in left.items():
            y=right[pair];r=delta.get(pair,{})
            changed_rows.append({'before':before,'after':after,'a':pair[0],'b':pair[1],
                'before_events':x['events'],'after_events':y['events'],
                'before_pair_seconds':x['pair_seconds'],'after_pair_seconds':y['pair_seconds'],
                'added_pair_seconds':r.get('added_pair_seconds',0),'removed_pair_seconds':r.get('removed_pair_seconds',0),
                'before_global_min3d_m':x['known_window_minima']['distance_3d_m']['value'],
                'after_global_min3d_m':y['known_window_minima']['distance_3d_m']['value']})
    wave_rows=[]
    for method in ('BASELINE','SPEED_ONLY','COMBINED_ALL'):
        for start,end,label in ((0,76,'TASK1_OUTBOUND'),(76,150,'TASK1_RETURN'),(150,226,'TASK2_OUTBOUND'),(226,320,'TASK2_RETURN')):
            ev=[e for e in results[method]['events'] if start<=e['minimum']['time']<end]
            wave_rows.append({'method':method,'wave':label,'start':start,'end':end,'events':len(ev),
                'pair_seconds':sum(e['duration_seconds'] for e in ev),'count_basis':'Minimum3D time; no event spans two declared waves'})
    examples=[]
    for method,pair,task in (('BASELINE',['C','D'],'T-C'),('SPEED_ONLY',['A','R'],'T-A'),
                             ('SPEED_ONLY',['A','T'],'T-A2'),('COMBINED_ALL',['A','R'],'T-A2')):
        event=next(e for e in results[method]['events'] if e['pair']==pair and task in e['task_ids_at_minimum'])
        examples.append({'method':method,'source_pointer':'groups.'+method+'.execution.conflict_analysis.events[id='+event['id']+']',
                         'event':copy.deepcopy(event)})
    angle_rows=[]
    for device,angle in (('R',153),('S',162),('T',171)):
        for leg,lag in (('OUTBOUND',2.5),('RETURN',7.5)):
            minimum=analytic_crossing_minimum(15,.8,angle,lag)
            angle_rows.append({'pair':['A',device],'leg':leg,'angle_degrees':angle,'center_lag_seconds':lag,
                'analytic_horizontal_min_m':minimum,'within_horizontal_10m':minimum<=10,'vertical_0m':True,
                'scope':'Known simultaneous straight flight; original endpoints and service clocks, not speed tuning'})
    save(folder/'reconciliation.json',{'status':'PASS','methods':reconciliation,'raw_minima_checked':len(position_errors),
        'max_reconstructed_position_error_m':max(position_errors),'control_proof':controls,
        'speed_vs_all_only_changed_task':'T-A','all_minimum_coordinates_reconstructed_from_raw_brackets':True})
    save(folder/'pair-changes.json',changed_rows);write_csv(folder/'pair-changes.csv',changed_rows)
    save(folder/'waves.json',wave_rows);write_csv(folder/'waves.csv',wave_rows)
    save(folder/'key-coordinate-evidence.json',examples);save(folder/'analytic-angle-evidence.json',angle_rows)
    print('PASS reconciled',len(METHODS),'groups;',len(position_errors),'raw minimum brackets;190 pairs each; onlyA1 differs S->ALL')


def protect(root=ROOT):
    old=json.loads((root/'protected-before.json').read_text())['sha256']
    after={k:hashlib.sha256(Path(k).read_bytes()).hexdigest() for k in old if Path(k).is_file()}
    changes=[k for k,v in old.items() if after.get(k)!=v]
    databases=[k for k in old if Path(k).suffix.lower() in ('.db','.sqlite','.sqlite3')]
    prev=json.loads((Path('logs/stage3-1-4-4-robustness-20261029-01')/'protection-final.json').read_text())
    save(root/'protection-final.json',{'status':'PASS' if not changes else 'FAIL','protected_count':len(old),
         'unchanged_count':len(old)-len(changes),'changes':changes,'database_count':len(databases),
         'database_unchanged':all(k not in changes for k in databases),'environment_proxy_files':prev['environment_proxy_files'],
         'environment_proxy_unchanged':all(k not in changes for k in prev['environment_proxy_files']),'after_sha256':after})
    assert not changes,changes
    print('PASS protected',len(old),'files;',len(databases),'DB;',len(prev['environment_proxy_files']),'environment/proxy')


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('action',nargs='?',choices=('verify','protect','vertical-witness'),default='verify')
    parser.add_argument('--root',type=Path,default=ROOT)
    arguments=parser.parse_args()
    {'verify':verify,'protect':protect,'vertical-witness':vertical_witness}[arguments.action](arguments.root)
