"""Bounded synthetic study, independent pair decomposition and raw measurements."""
import argparse
import copy
import csv
from dataclasses import asdict
import gc
import json
import math
from pathlib import Path
import platform
import statistics
import sys
import time
import tracemalloc

from algorithms.preflight_speed import study
from algorithms.trajectory_conflicts import Sample, detect, digest
from experiments.speed_adjustment_fixtures import fixture, NAMES, TRUTH


def save(path, value):
    with path.open('x', encoding='utf8') as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)


def pair_audit(tracks, analysis, config, *, start, end):
    """Independent nested enumeration, preserving original Sample semantics.

    Not independent detection truth: compares full evidence against per-pair
    calls to the unchanged existing detector, including safe/unknown pairs.
    """
    began = time.perf_counter(); ids = sorted(tracks); rows = []
    totals = {k: 0 for k in ('known_pair_seconds','unknown_pair_seconds','point_evaluations','temporal_cells')}
    for i in range(len(ids)):
        for j in range(i+1,len(ids)):
            if time.perf_counter()-began > 30:
                return {'status':'ABORTED','pairs':rows,'reason':'Independent audit wall budget'}
            pair = [ids[i], ids[j]]
            result = detect({k:[Sample(**{**s,'position':tuple(s['position'])}) for s in tracks[k]] for k in pair},
                            config,start=start,end=end,prefilter=False)
            expected = [{k:v for k,v in e.items() if k!='id'} for e in analysis['events'] if list(e['pair'])==pair]
            observed = [{k:v for k,v in e.items() if k!='id'} for e in result['events']]
            unknown = [e for e in analysis['unknown'] if list(e['pair'])==pair]
            same = digest(expected)==digest(observed) and digest(unknown)==digest(result['unknown'])
            for k in totals:
                totals[k] += result['stats'][k]
            rows.append({'pair':pair,'evidence_matches':same,'events':len(observed),
                         'known_pair_seconds':result['stats']['known_pair_seconds'],
                         'unknown_pair_seconds':result['stats']['unknown_pair_seconds'],
                         'input_fingerprint':result['input_fingerprint'],'event_evidence_fingerprint':digest(observed),
                         'unknown_fingerprint':digest(result['unknown'])})
    matches = all(math.isclose(totals[k],analysis['stats'][k],rel_tol=1e-10,abs_tol=1e-7) for k in totals)
    coverage = math.isclose(totals['known_pair_seconds']+totals['unknown_pair_seconds'],len(rows)*(end-start),abs_tol=1e-7)
    return {'status':'PASS' if matches and coverage and all(r['evidence_matches'] for r in rows) else 'FAIL',
            'pairs':rows,'pair_count':len(rows),'totals':totals,'full_pair_time_accounted':coverage,
            'limitation':'Independent enumeration/decomposition, same detector; analytic fixtures supply separate known truth'}


def run(output):
    out = Path(output);out.mkdir(parents=True,exist_ok=False);rows=[]
    representatives = {'crossing','third_party','five','twenty'}
    for name in NAMES:
        p,c,cfg=fixture(name);frozen=digest([p,c,asdict(cfg)]);hashes=[];times=[];detect_times=[];reference=None
        save(out/(name+'-input.json'),{'plan':p,'candidates':c,'detector_config':asdict(cfg)})
        for i in range(3):
            gc.collect();measurement={};began=time.perf_counter();r=study(p,cfg,c,measurements=measurement)
            wall=time.perf_counter()-began;fp=digest(r);hashes.append(fp);times.append(wall);detect_times.append(measurement['detection_seconds'])
            if reference is None:
                reference=fp;save(out/(name+'-result.json'),r)
            assert fp==reference and digest([p,c,asdict(cfg)])==frozen
            del r
        # No complete normal result is retained while measuring Python peak.
        peak=None;probe_wall=None;probe_status=None;observed_peak=None
        if name in representatives:
            gc.collect();tracemalloc.start(1);began=time.perf_counter();measurement={}
            traced=study(p,cfg,c,measurements=measurement);probe_wall=time.perf_counter()-began
            _,observed_peak=tracemalloc.get_traced_memory();tracemalloc.stop()
            probe_status=traced['status'];equal=digest(traced)==reference
            if equal:peak=observed_peak
            save(out/(name+'-probe.json'),{'result_equal':equal,'status':probe_status,'wall_seconds':probe_wall,
                 'complete_python_peak_bytes':peak,'observed_peak_bytes':observed_peak,'measurements':measurement,
                 'reasons':traced['reasons'],'scope':'Input loaded before probe. Peak fixed before evidence hashes. Not RSS.'})
            del traced
        result=json.loads((out/(name+'-result.json')).read_text(encoding='utf8'))
        selected=next((v for v in result['candidates'] if v['id']==result['selected_candidate_id']),None)
        if name in representatives:
            audits={'baseline':pair_audit(result['baseline']['tracks'],result['baseline']['analysis'],cfg,start=0,end=p['window']['end'])}
            for candidate in result['candidates']:
                if candidate['analysis'] is not None:
                    audits[candidate['id']]=pair_audit(candidate['tracks'],candidate['analysis'],cfg,start=0,end=p['window']['end'])
            assert all(a['status']=='PASS' for a in audits.values())
            save(out/(name+'-pair-audit.json'),audits)
        rows.append({'case':name,'fleet_size':len(p['missions']),'candidates':len(c),
            'source_nodes':sum(len(m['nodes']) for m in p['missions']),
            'baseline_derived_nodes':sum(len(v) for v in result['baseline']['tracks'].values()),
            'status':result['status'],'selected_candidate_id':result['selected_candidate_id'],
            'baseline_events':len(result['baseline']['analysis']['events']),
            'selected_events':len(selected['analysis']['events']) if selected else None,
            'baseline_unknown_pair_seconds':result['baseline']['analysis']['stats']['unknown_pair_seconds'],
            'selected_unknown_pair_seconds':selected['analysis']['stats']['unknown_pair_seconds'] if selected else None,
            'wall_seconds_median':statistics.median(times),'wall_seconds_min':min(times),'wall_seconds_max':max(times),
            'normal_wall_samples_seconds':times,'detection_seconds_samples':detect_times,
            'detection_seconds_median':statistics.median(detect_times),'python_complete_peak_bytes':peak,
            'probe_seconds':probe_wall,'probe_status':probe_status,'observed_probe_peak_bytes':observed_peak,
            'input_fingerprint':result['input_fingerprint'],'result_fingerprint':reference,'normal_repeats_equal':len(set(hashes))==1})
        print(name,result['status'],round(statistics.median(times),4),'seconds','probe',probe_status,flush=True)
    save(out/'measurements.json',rows);save(out/'independent-truth.json',TRUTH)
    save(out/'environment.json',{'python':sys.version,'os':platform.platform(),'processor':platform.processor(),
         'timing':'Three serial normal repeats; separate tracemalloc1 probe on 2/3/5/20 cases; no retained reference output during probe',
         'units':'Seconds and bytes; Python allocations do not include native/RSS or preloaded input',
         'limits':{'wall_seconds':30,'candidate_vectors':16,'input_or_derived_points':10000},'source_kind':'SYNTHETIC_TEST'})
    with (out/'measurements.csv').open('x',encoding='utf-8-sig',newline='') as stream:
        fields=[k for k in rows[0] if not k.endswith('_samples_seconds') and k!='detection_seconds_samples']
        writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(rows)


def run_single_vector(output):
    """Separate, explicitly smaller candidate-set experiment, same20 full tracks.

    Does not replace the four-vector study or its incomplete peak measurement.
    """
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    p,c,cfg=fixture('twenty');c=[v for v in c if v['scales_by_drone']['A']==.8]
    save(out/'input.json',{'plan':p,'candidates':c,'config':asdict(cfg)})
    samples=[];hashes=[]
    for _ in range(3):
        gc.collect();m={};began=time.perf_counter();r=study(p,cfg,c,measurements=m)
        samples.append({'wall_seconds':time.perf_counter()-began,**m});hashes.append(digest(r))
        del r
    assert len(set(hashes))==1
    gc.collect();tracemalloc.start(1);began=time.perf_counter();m={}
    r=study(p,cfg,c,measurements=m);wall=time.perf_counter()-began;_,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
    equal=digest(r)==hashes[0]
    save(out/'result.json',r)
    save(out/'measurement.json',{'case':'twenty_single_vector','candidate_count':1,'full_fleet':20,
         'normal_samples':samples,'probe_seconds':wall,'probe_measurements':m,'result_equal':equal,
         'status':r['status'],'complete_python_peak_bytes':peak if equal else None,'observed_peak_bytes':peak,
         'result_fingerprint':digest(r),'note':'Explicit one-vector input, not full four-vector peak. Original30s budget unchanged.'})


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--single-vector',action='store_true')
    args=parser.parse_args()
    (run_single_vector if args.single_vector else run)(args.output)
