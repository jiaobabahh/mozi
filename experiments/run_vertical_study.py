"""New-directory-only offline evidence. No services, databases or P3 edits."""
import argparse
import csv
from dataclasses import asdict
import json
from pathlib import Path
import platform
import statistics
import sys

from algorithms.trajectory_conflicts import digest
from algorithms.vertical_separation import study, VERSION
from experiments.vertical_fixtures import fixture, NAMES, TRUTH, EXPECTATIONS
from experiments.run_speed_adjustment import pair_audit


def save(path,value):
    with path.open('x',encoding='utf8') as stream:
        json.dump(value,stream,ensure_ascii=False,allow_nan=False,indent=2)


def load(path):return json.loads(Path(path).read_text(encoding='utf8'))


def run(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[]
    save(out/'independent-truth.json',{'arithmetic':TRUTH,'classifications':EXPECTATIONS})
    for name in NAMES:
        p,c,cfg=fixture(name);frozen=digest([p,c,asdict(cfg)]);reference=None;metrics=[]
        save(out/(name+'-input.json'),{'plan':p,'candidate':c,'detector_config':asdict(cfg),'wall_seconds':30})
        for _ in range(3):
            measure={};value=study(p,cfg,c,measurements=measure);metrics.append(measure)
            assert (value['trajectory_status'],value['assessment_status'])==EXPECTATIONS[name],name
            assert value['execution_status']=='UNVERIFIED' and not value['full_fixed_plan_execution'],name
            assert digest([p,c,asdict(cfg)])==frozen,name
            if reference is None:reference=value
            else:assert value==reference,name
        save(out/(name+'-result.json'),reference);save(out/(name+'-timing.json'),metrics)
        if name in ('clear','third_party','five','twenty'):
            audits={side:pair_audit(reference[side]['tracks'],reference[side]['analysis'],cfg,start=0,end=200)
                    for side in ('baseline','candidate')}
            assert all(a['status']=='PASS' and a['pair_count']==len(p['missions'])*(len(p['missions'])-1)//2 for a in audits.values()),name
            save(out/(name+'-pair-audit.json'),audits)
        b=reference['baseline'] or {};a=reference['candidate'] or {};comparison=reference['comparison'] or {}
        ba=b.get('analysis');ca=a.get('analysis');mins=a.get('known_minima') or {};costs=reference.get('costs',[])
        def timing(key):
            values=[m[key] for m in metrics if key in m]
            return statistics.median(values) if values else None
        def total(field):return sum(v[field] for v in costs) if costs else None
        def events(analysis):return len(analysis['events']) if analysis is not None else None
        def duration(analysis):return sum(e['end']-e['start'] for e in analysis['events']) if analysis is not None else None
        def unknown(analysis):return analysis['stats']['unknown_pair_seconds'] if analysis is not None else None
        walls=[m['total_seconds'] for m in metrics]
        row={'case':name,'fleet':len(p['missions']),'primary_tasks':len(p['missions']),
            'trajectory_status':reference['trajectory_status'],'assessment_status':reference['assessment_status'],
            'execution_status':reference['execution_status'],'manual_expectation_matches':True,
            'input_fingerprint':frozen,'result_fingerprint':digest(reference),'study_id':reference.get('study_id'),
            'three_repeats_equal':True,'input_unchanged':True,
            'source_nodes':sum(len(m['nodes']) for m in p['missions']),
            'candidate_nodes':sum(len(t) for t in a.get('tracks',{}).values()) if ca else None,
            'original_node_mappings':sum(len(t['node_mapping']) for t in a.get('timelines',{}).values()) if ca else None,
            'device_pairs':ca['stats']['pairs'] if ca and 'pairs' in ca['stats'] else len(p['missions'])*(len(p['missions'])-1)//2 if ca else None,
            'baseline_events':events(ba),'candidate_events':events(ca),
            'new_events':comparison.get('new_event_count'),'eliminated_events':comparison.get('eliminated_event_count'),
            'baseline_conflict_pair_seconds':duration(ba),'candidate_conflict_pair_seconds':duration(ca),
            'baseline_unknown_pair_seconds':unknown(ba),'candidate_unknown_pair_seconds':unknown(ca),
            'unknown_delta_pair_seconds':unknown(ca)-unknown(ba) if ca is not None and ba is not None else None,
            'minimum_horizontal_m':(mins.get('horizontal_m') or {}).get('value'),
            'minimum_vertical_m':(mins.get('vertical_m') or {}).get('value'),
            'minimum_3d_m':(mins.get('distance_3d_m') or {}).get('value'),
            'total_vertical_distance_m':total('vertical_distance_m'),'height_conversion_count':total('height_conversion_count'),
            'total_flight_delta_seconds':total('flight_time_delta_seconds'),
            'total_delivery_delta_seconds':total('delivery_delta_seconds'),'total_return_delta_seconds':total('return_delta_seconds'),
            'deadline_failures':sum(x['deadline_status']=='FAIL' for x in costs) if costs else None,
            'energy_change_percentage_points':None,'wh':None,'resource_capacity_status':'UNVERIFIED',
            'wall_median_seconds':statistics.median(walls),'wall_min_seconds':min(walls),'wall_max_seconds':max(walls),
            'baseline_detection_median_seconds':timing('baseline_detection_seconds'),
            'candidate_detection_median_seconds':timing('candidate_detection_seconds'),
            'candidate_build_median_seconds':timing('candidate_build_seconds'),
            'baseline_minima_median_seconds':timing('baseline_minima_seconds'),
            'candidate_minima_median_seconds':timing('candidate_minima_seconds'),
            'reasons':reference['reasons']}
        rows.append(row)
        print(name,row['trajectory_status'],row['assessment_status'],round(row['wall_median_seconds'],4),flush=True)
    save(out/'measurements.json',rows)
    with (out/'measurements.csv').open('x',encoding='utf-8-sig',newline='') as stream:
        fields=[k for k in rows[0] if k!='reasons'];writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore')
        writer.writeheader();writer.writerows(rows)
    save(out/'environment.json',{'python':sys.version,'os':platform.platform(),'processor':platform.processor(),
        'strategy_version':VERSION,'method':'Three serial normal perf_counter repeats; no memory probe, no RSS, no browser',
        'bounds':'Same30 wall seconds, <=10000 source/generated fleet points, <=3600 simulation seconds; cooperative guard',
        'timing_excludes':'Input/output file I/O, output hashing and independent per-pair audits',
        'sampling':'Source2s or action endpoints; derived vertical<=explicit1s; holds<=2.5s; no source nodes deleted',
        'independence':'Deterministic repeats check reproducibility, not independent statistical samples',
        'unknown':'Unknown pair-time is never counted as conflict-free. Independent minima can occur at different times.',
        'scope':'Synthetic trajectory-only research. Continuous position, no acceleration, energy, terrain, pad or P3 proof.'})


def verify(output):
    """Re-run prior outputs unchanged; create a new directory for this audit."""
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    from experiments.run_speed_fixed_plan import verify as legacy_verify
    legacy_verify(out/'p0-p3-and-task32')
    from backend.speed_fixed_plan import evaluate_speed_plan
    from backend.combined_deconfliction import study as combined
    summaries=[]
    for task,folder,execute in [
        ('task33','logs/task33-speed-fixed-plan-20261029-01/study',
         lambda x:evaluate_speed_plan(x['plan'],x['candidate'],x['resource_model'],x['limits'])),
        ('task34','logs/task34-combined-study-20261029-01/study',
         lambda x:combined(x['plan'],x['resources'],x['request'],x['sources'],x['limits']))]:
        rows=[]
        for path in sorted(Path(folder).glob('*-input.json')):
            previous=load(path.with_name(path.name.replace('-input.json','-result.json')))
            now=execute(load(path));fp=digest(now);assert fp==digest(previous),str(path)
            rows.append({'source':str(path),'fingerprint':fp,'equal':True})
        save(out/(task+'-output-consistency.json'),{'all_equal':True,'count':len(rows),'cases':rows})
        summaries.append({'task':task,'count':len(rows),'all_equal':True})
    assert [r['count'] for r in summaries]==[25,23]
    save(out/'summary.json',{'count':135,'all_equal':True,'p0_p3':73,'task32':14,'additional':summaries})
    print('PASS135 prior outputs unchanged',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--verify',action='store_true')
    args=parser.parse_args();(verify if args.verify else run)(args.output)
