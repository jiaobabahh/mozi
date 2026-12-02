"""Read-only attribution of existing conflict intervals, never a simulator.

The input is the pinned pretty-printed research artifact. Decode one group at
a time, retaining compact statistics/evidence rather than all eight large cell
trees. Distance minima reuse the existing trusted-cell calculation unchanged.
"""
import argparse
import bisect
import collections
import copy
import csv
import gc
import hashlib
import itertools
import json
import math
from pathlib import Path
import re
import time

from algorithms.trajectory_conflicts import Config,Sample,digest,finite
from algorithms.preflight_speed import known_minima

ROOT=Path('logs/stage3-1-4-5-dense-attribution-20261029-01')
OLD=Path('logs/stage3-1-4-4-robustness-20261029-01')
METHODS=('BASELINE','STAGGER_ONLY','SPEED_ONLY','VERTICAL_ONLY','STAGGER_SPEED','STAGGER_VERTICAL','SPEED_VERTICAL','COMBINED_ALL')
SOURCE=OLD/'encoding-corrected-study/dense_twenty-result.json'
INPUT=OLD/'encoding-corrected-inputs/dense_twenty.json'


def save(path,value):
    with Path(path).open('x',encoding='utf8') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False)


def write_csv(path,rows):
    with Path(path).open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader()
        w.writerows({k:json.dumps(v,ensure_ascii=False,sort_keys=True) if isinstance(v,(list,tuple,dict)) else v for k,v in row.items()} for row in rows)


def merge_intervals(rows):
    out=[]
    for a,b in sorted(_intervals(rows)):
        if out and a<=out[-1][1]:out[-1]=(out[-1][0],max(out[-1][1],b))
        else:out.append((a,b))
    return out


def _intervals(rows):
    result=[]
    for row in rows:
        if not isinstance(row,(list,tuple)) or len(row)!=2:raise ValueError('start/end pair required')
        a,b=row
        if not finite(a) or not finite(b) or not 0<=a<=b:raise ValueError('Finite ordered nonnegative interval required')
        result.append((a,b))
    return result


def interval_seconds(rows):return math.fsum(b-a for a,b in merge_intervals(rows))


def _pair(event):
    pair=event['pair']
    if len(pair)!=2 or any(not isinstance(x,str) or not x for x in pair) or pair[0]==pair[1]:raise ValueError('Two distinct device IDs required')
    return tuple(sorted(pair))


def _by_pair(events):
    result=collections.defaultdict(list)
    for e in events:
        _intervals([(e['start'],e['end'])]);result[_pair(e)].append(e)
    return result


def _intersect_length(a,b):
    a,b=merge_intervals(a),merge_intervals(b);i=j=0;value=0.
    while i<len(a) and j<len(b):
        value+=max(0,min(a[i][1],b[j][1])-max(a[i][0],b[j][0]))
        if a[i][1]<=b[j][1]:i+=1
        else:j+=1
    return value


def compare_events(base,candidate):
    left,right=_by_pair(base),_by_pair(candidate);rows=[];added=[];removed=[]
    overlap=lambda x,y:max(x['start'],y['start'])<=min(x['end'],y['end'])
    for pair in sorted(set(left)|set(right)):
        a,b=left.get(pair,[]),right.get(pair,[])
        added.extend(e['id'] for e in b if not any(overlap(e,x) for x in a))
        removed.extend(e['id'] for e in a if not any(overlap(e,x) for x in b))
        ai=[(e['start'],e['end']) for e in a];bi=[(e['start'],e['end']) for e in b]
        common=_intersect_length(ai,bi);before=interval_seconds(ai);after=interval_seconds(bi)
        rows.append({'pair':list(pair),'before_events':len(a),'after_events':len(b),'event_count_delta':len(b)-len(a),
            'before_pair_seconds':before,'after_pair_seconds':after,'retained_pair_seconds':common,
            'removed_pair_seconds':max(0,before-common),'added_pair_seconds':max(0,after-common),
            'before_event_ids':[e['id'] for e in a],'after_event_ids':[e['id'] for e in b]})
    return {'new_event_ids':added,'eliminated_event_ids':removed,
        'added_pair_seconds':math.fsum(r['added_pair_seconds'] for r in rows),
        'removed_pair_seconds':math.fsum(r['removed_pair_seconds'] for r in rows),
        'retained_pair_seconds':math.fsum(r['retained_pair_seconds'] for r in rows),'pairs':rows,
        'correspondence':'Same unordered pair and intersecting closed intervals; IDs alone do not identify corresponding events'}


def audit_event_intervals(events,epsilon=1e-8):
    if not finite(epsilon) or epsilon<=0:raise ValueError('Positive numerical diagnostic epsilon required')
    groups=_by_pair(events);duplicates=[];overlaps=[];tiny=[];gaps=[]
    for pair,rows in groups.items():
        seen={};ordered=sorted(rows,key=lambda e:(e['start'],e['end'],e['id']))
        for e in ordered:
            key=(e['start'],e['end'])
            if key in seen:duplicates.append({'pair':list(pair),'ids':[seen[key],e['id']],'interval':key})
            seen[key]=e['id']
        for a,b in zip(ordered,ordered[1:]):
            gap=b['start']-a['end']
            row={'pair':list(pair),'ids':[a['id'],b['id']],'gap_seconds':gap}
            if gap<=0:overlaps.append(row)
            else:
                gaps.append(gap)
                if gap<=epsilon:tiny.append(row)
    return {'duplicate_keys':duplicates,'overlapping_neighbors':overlaps,'tiny_positive_gaps':tiny,
        'minimum_positive_gap_s':min(gaps) if gaps else None,'diagnostic_epsilon_seconds':epsilon,
        'merging_rule':'Exact closed intersection/touch only; diagnostic epsilon never changes event count'}


def _peak_pairs(events,a,b):
    # Positive-measure activity; endpoint-only contacts do not add duration.
    groups=_by_pair(events);changes=collections.defaultdict(int)
    for rows in groups.values():
        for lo,hi in merge_intervals([(max(a,e['start']),min(b,e['end'])) for e in rows if min(b,e['end'])>max(a,e['start'])]):
            changes[lo]+=1;changes[hi]-=1
    count=best=0
    for t in sorted(changes):count+=changes[t];best=max(best,count)
    return best


def bin_events(events,start,end,width):
    if not all(finite(v) for v in (start,end,width)) or not 0<=start<end or width<=0 or (end-start)/width>10000:
        raise ValueError('Bounded positive half-open analysis bins required')
    _by_pair(events);rows=[];a=start
    while a<end:
        b=min(end,a+width);active=[];onsets=0
        for e in events:
            if a<=e['start']<b or b==end and e['start']==end:onsets+=1
            if min(b,e['end'])>max(a,e['start']) or e['start']==e['end'] and (a<=e['start']<b or b==end and e['start']==end):active.append(e)
        grouped=_by_pair(active)
        seconds=math.fsum(interval_seconds([(max(a,e['start']),min(b,e['end'])) for e in es]) for es in grouped.values())
        rows.append({'start':a,'end':b,'event_onsets':onsets,'active_events':len(active),'pair_seconds':seconds,
            'unique_pairs':len(grouped),'mean_active_pairs':seconds/(b-a),'peak_active_pairs':_peak_pairs(active,a,b)})
        a=b
    return rows


def analytic_crossing_minimum(v,scale,angle_degrees,lag):
    if not all(finite(x) for x in (v,scale,angle_degrees,lag)) or v<=0 or scale<=0 or not 0<=angle_degrees<=180:
        raise ValueError('Valid positive speeds, angle0..180 and finite lag required')
    theta=math.radians(angle_degrees);den=scale*scale+1-2*scale*math.cos(theta)
    if den<=0:return None
    return scale*v*abs(math.sin(theta))*abs(lag)/math.sqrt(den)


def iter_named_objects(path,indent,names,max_bytes=96*1024**2):
    """Bounded decoder for pinned indent=2 pretty JSON object artifacts.

    This rejects missing/duplicate names rather than silently reading another
    serialization. It is not an arbitrary-file API and never executes content.
    """
    if Path(path).stat().st_size>512*1024**2:raise ValueError('Analysis input file cap512MiB')
    pattern=re.compile(r'^'+' '*indent+r'"([A-Z_a-z]+)": \{\s*$');seen=set()
    with Path(path).open(encoding='utf8') as f:
        for line in f:
            match=pattern.match(line)
            if not match or match[1] not in names:continue
            name=match[1]
            if name in seen:raise ValueError('Duplicate named object '+name)
            lines=['{\n'];size=2
            for line in f:
                size+=len(line.encode('utf8'))
                if size>max_bytes:raise ValueError('One object exceeds bounded96MiB serialized cap')
                if line.startswith(' '*indent+'}') and line.strip() in ('}', '},'):
                    lines.append('}\n');break
                lines.append(line)
            else:raise ValueError('Truncated named object '+name)
            value=json.loads(''.join(lines));del lines
            seen.add(name);yield name,value
            del value;gc.collect()
    if seen!=set(names):raise ValueError('Missing expected pretty-JSON objects '+str(set(names)-seen))


def _task_state(did,at,tasks,milestones,phase_maps):
    ids=[t for t,v in tasks.items() if v['drone_id']==did and milestones[t]['task_start']<=at<=milestones[t]['turnaround_complete']]
    if len(ids)!=1:return None,'NO_UNIQUE_ACTIVE_TASK'
    tid=ids[0];edges=phase_maps[tid]['phase_segments']
    matches=[e['kind'] for e in edges if e['start']<=at<e['end']]
    return tid, matches[0] if matches else 'OUTSIDE_RECORDED_MOVEMENT_EDGES'


def _compact_event(event,tasks,milestones,phase_maps):
    a,b=_pair(event);cuts={event['start'],event['end']}
    for tid,t in tasks.items():
        if t['drone_id'] not in (a,b):continue
        for edge in phase_maps[tid]['phase_segments']:
            cuts.update(v for v in (edge['start'],edge['end']) if event['start']<v<event['end'])
    spans=[]
    for lo,hi in zip(sorted(cuts),sorted(cuts)[1:]):
        at=(lo+hi)/2;ta,pa=_task_state(a,at,tasks,milestones,phase_maps);tb,pb=_task_state(b,at,tasks,milestones,phase_maps)
        spans.append({'start':lo,'end':hi,'task_a':ta,'task_b':tb,'phase_a':pa,'phase_b':pb})
    at=event['minimum']['time'];ta,pa=_task_state(a,at,tasks,milestones,phase_maps);tb,pb=_task_state(b,at,tasks,milestones,phase_maps)
    cells=[(c['conflict_start'],c['conflict_end']) for c in event['cells']]
    union=merge_intervals(cells)
    uncovered=max(0,(event['end']-event['start'])-interval_seconds(cells))
    return {'id':event['id'],'pair':[a,b],'start':event['start'],'end':event['end'],
        'duration_seconds':event['end']-event['start'],'min_horizontal_m':event['min_horizontal_m'],
        'min_vertical_m':event['min_vertical_m'],'minimum':copy.deepcopy(event['minimum']),
        'task_ids_at_minimum':[ta,tb],'phases_at_minimum':[pa,pb],'attribution_spans':spans,
        'supporting_cell_count':len(cells),'supporting_cell_union':union,'cell_uncovered_duration_seconds':uncovered,
        'raw_event_fingerprint':digest(event)}


def analyze_group(name,g,plan,pair_audit,deadline):
    e=g['execution'];cf=e['conflict_analysis'];cfg=Config(**plan['detector_config'])
    if e['coverage_status']!='FULL' or cf['config']!=plan['detector_config'] or cf['time_horizon']!={'start':0,'end':plan['window']['end']}:
        raise ValueError('Complete same-config source window required; partial counts are not safety')
    if digest({k:v for k,v in g.items() if k!='result_fingerprint'})!=g['result_fingerprint']:
        raise ValueError('Archived group result fingerprint mismatch')
    if pair_audit['status']!='PASS' or pair_audit['native_analysis_id']!=cf['analysis_id']:raise ValueError('Source pair-audit binding mismatch')
    tasks={t['id']:t for t in plan['tasks']};milestones=e['milestones'];phases=e['motion_evidence']
    events=[_compact_event(v,tasks,milestones,phases) for v in cf['events']]
    integrity=audit_event_intervals(events)
    integrity['max_cell_uncovered_seconds']=max((v['cell_uncovered_duration_seconds'] for v in events),default=0)
    integrity['raw_cells']=sum(len(v['cells']) for v in cf['events'])
    integrity['merged_events']=len(events)
    integrity['unattributed_pair_seconds']=math.fsum(v['end']-v['start'] for ev in events for v in ev['attribution_spans'] if v['task_a'] is None or v['task_b'] is None)
    integrity['events_crossing_task_boundary']=sum(len({(v['task_a'],v['task_b']) for v in ev['attribution_spans']})>1 for ev in events)
    tracks={did:[Sample(r['time'],i+1,tuple(r['position']),'P0_KINEMATIC_CONTINUOUS','SYNTHETIC_REPLAY',battery_percent=r['battery_percent']) for i,r in enumerate(rows)] for did,rows in e['trajectories'].items()}
    grouped=_by_pair(events);pair_rows=[];audit_index={tuple(v['pair']):v for v in pair_audit['pairs']}
    for pair in itertools.combinations(sorted(tracks),2):
        if time.perf_counter()>deadline:raise TimeoutError('Read-only analysis deadline; not an execution budget change')
        values=grouped.get(pair,[]);mins=known_minima({k:tracks[k] for k in pair},cfg,0,plan['window']['end'],deadline)
        pa=audit_index[pair]
        pair_rows.append({'method':name,'a':pair[0],'b':pair[1],'events':len(values),
            'pair_seconds':interval_seconds([(v['start'],v['end']) for v in values]),
            'min_conflict_horizontal_m':min((v['min_horizontal_m'] for v in values),default=None),
            'min_conflict_vertical_m':min((v['min_vertical_m'] for v in values),default=None),
            'min_conflict_3d_m':min((v['minimum']['distance_3d_m'] for v in values),default=None),
            'known_window_minima':mins,'unknown_pair_seconds':pa['unknown_pair_seconds'],
            'known_pair_seconds':pa['known_pair_seconds'],'source_pair_evidence_match':pa['match'],
            'event_ids':[v['id'] for v in values]})
    drone_rows=[];task_rows=[]
    for did in sorted(tracks):
        incident=[v for v in events if did in v['pair']]
        drone_rows.append({'method':name,'drone_id':did,'incident_events':len(incident),
            'incident_pair_seconds':math.fsum(v['duration_seconds'] for v in incident),
            'any_contact_seconds':interval_seconds([(v['start'],v['end']) for v in incident]),
            'contact_pairs':len({tuple(v['pair']) for v in incident})})
    for tid,t in sorted(tasks.items()):
        incident=[v for v in events if tid in v['task_ids_at_minimum']]
        duration=math.fsum(s['end']-s['start'] for ev in events for s in ev['attribution_spans'] if tid in (s['task_a'],s['task_b']))
        task_rows.append({'method':name,'task_id':tid,'drone_id':t['drone_id'],'order_id':t['order_id'],
            'event_incidence_at_minimum':len(incident),'incident_pair_seconds':duration,'fixed_start':t['task_start'],
            'actual_milestones':milestones[tid],
            'kinematic_fingerprint':digest({'nodes':[(n['time'],n['position']) for n in phases[tid]['nodes']],
                'phases':[(x['kind'],x['start'],x['end']) for x in phases[tid]['phase_segments']]}),
            'control':e['applied_controls'][tid],
            'vertical_phases':sum(x['kind'] in ('CLIMB','DESCENT') for x in phases[tid]['phase_segments'])})
    durations=[v['duration_seconds'] for v in events];total=math.fsum(durations)
    sorted_counts=sorted((r['events'] for r in pair_rows),reverse=True);sorted_duration=sorted((r['pair_seconds'] for r in pair_rows),reverse=True)
    any_intervals=merge_intervals([(v['start'],v['end']) for v in events])
    summary={'method':name,'classification':g['classification'],'execution_status':g['execution_status'],
        'events':len(events),'event_pairs':sum(r['events']>0 for r in pair_rows),'pairs':len(pair_rows),
        'pair_seconds':total,'any_conflict_seconds':interval_seconds(any_intervals),'any_conflict_intervals':any_intervals,
        'peak_active_pairs':_peak_pairs(events,0,plan['window']['end']),
        'short_le_1s':sum(d<=1 for d in durations),'medium_1_to_5s':sum(1<d<5 for d in durations),'sustained_ge_5s':sum(d>=5 for d in durations),
        'uncontrolled_non_A_events':sum(r['events'] for r in pair_rows if r['a']!='A' and r['b']!='A'),
        'uncontrolled_non_A_pair_seconds':math.fsum(r['pair_seconds'] for r in pair_rows if r['a']!='A' and r['b']!='A'),
        'top10_pair_event_share':sum(sorted_counts[:10])/len(events) if events else None,
        'top10_pair_duration_share':sum(sorted_duration[:10])/total if total else None,
        'unknown_pair_seconds':cf['stats']['unknown_pair_seconds'],'unknown_records':len(cf['unknown']),
        'source_analysis_id':cf['analysis_id'],'source_group_fingerprint':g['result_fingerprint'],
        'constraints':e['constraint_summary'],'declared_model_constraints_satisfied':e['declared_model_constraints_satisfied'],
        'on_time_orders':g['metrics']['on_time_orders'],'source_config':cf['config'],'window':cf['time_horizon'],
        'source_unknown':copy.deepcopy(cf['unknown']),'integrity':integrity}
    return {'summary':summary,'pairs':pair_rows,'devices':drone_rows,'tasks':task_rows,'events':events,
        'time_bins':bin_events(events,0,plan['window']['end'],10)}


def run(root):
    manifest=json.loads((root/'source-manifest.json').read_text(encoding='utf8'))
    for row in manifest['files']:
        if hashlib.sha256(Path(row['path']).read_bytes()).hexdigest()!=row['sha256']:raise ValueError('Pinned source changed')
    output=root/'analysis';output.mkdir(exist_ok=False);began=time.perf_counter();deadline=began+600
    save(output/'analysis-config.json',{'version':'dense-conflict-attribution-v1','source':str(SOURCE.resolve()),
         'time_bin_seconds':10,'short_event_le_seconds':1,'sustained_event_ge_seconds':5,
         'merge_audit_epsilon_seconds':1e-8,'scope':'Read-only archived cells, no simulation, parameter tuning or new avoidance',
         'analysis_wall_budget_seconds':600,'group_serialized_size_cap_bytes':96*1024**2})
    plan=dict(iter_named_objects(INPUT,4,('plan',)))['plan']
    audits=json.loads((OLD/'encoding-corrected-study/dense_twenty-pair-audit.json').read_text(encoding='utf8'))
    with (OLD/'final-measurements.csv').open(encoding='utf-8-sig',newline='') as f:
        bindings={r['method']:r for r in csv.DictReader(f) if r['scenario']=='dense_twenty'}
    results={};timing={}
    for name,group in iter_named_objects(SOURCE,4,METHODS):
        if group['result_fingerprint']!=bindings[name]['result_fingerprint'] or group['input_fingerprint']!=bindings[name]['input_fingerprint']:
            raise ValueError('Archived group/input differs from pinned Task38 final measurement ledger')
        t=time.perf_counter();result=analyze_group(name,group,plan,audits[name],deadline)
        save(output/(name+'.json'),result);results[name]=result;timing[name]=time.perf_counter()-t
        print(name,result['summary']['events'],result['summary']['pair_seconds'],'audit',result['summary']['integrity'],flush=True)
        del group;gc.collect()
    comparisons={}
    for a,b in (('BASELINE','SPEED_ONLY'),('BASELINE','COMBINED_ALL'),('SPEED_ONLY','COMBINED_ALL')):
        key=a+'__'+b;comparisons[key]=compare_events(results[a]['events'],results[b]['events'])
        save(output/(key+'.json'),comparisons[key])
    pair_rows=[r for v in results.values() for r in v['pairs']]
    for name,rows in [('pairs',pair_rows),('devices',[r for v in results.values() for r in v['devices']]),
                      ('tasks',[r for v in results.values() for r in v['tasks']]),
                      ('time-bins',[{'method':m,**r} for m,v in results.items() for r in v['time_bins']])]:
        save(output/(name+'.json'),rows);write_csv(output/(name+'.csv'),rows)
    save(output/'summary.json',{m:v['summary'] for m,v in results.items()})
    save(output/'measurements.json',{'method_seconds':timing,'total_seconds':time.perf_counter()-began,
         'simulation_runs':0,'distance_minima_scope':'Existing trusted-cell function recomputed over stored positions, not new simulation',
         'retained_original_source_bytes':SOURCE.stat().st_size})


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=ROOT);args=p.parse_args();run(args.root)
