"""Independent ID-pair enumeration and per-pair replay of the existing detector.

This verifies coverage and decomposition, NOT independent algorithmic truth.
Known geometric truth is supplied separately by hand-authored fixtures.
"""
import math
import time
from algorithms.trajectory_conflicts import Config, Sample, detect, digest


def audit_pairs(execution,config,*,end,wall_budget_seconds=30):
    if execution.get('coverage_status')!='FULL' or execution.get('conflict_analysis') is None:
        return {'status':'UNVERIFIED','reason':'No complete executed window; partial zero-conflict is not safety','pairs':[]}
    started=time.perf_counter();native=execution['conflict_analysis'];raw=execution['trajectories'];ids=sorted(raw)
    if not 2<=len(ids)<=20 or not 0<wall_budget_seconds<=30:raise ValueError('Bounded 2-20 track audit required')
    tracks={did:[Sample(row['time'],i+1,tuple(row['position']),'P0_KINEMATIC_CONTINUOUS','SYNTHETIC_REPLAY',
        battery_percent=row['battery_percent']) for i,row in enumerate(raw[did])] for did in ids}
    if isinstance(config,dict):config=Config(**config)
    rows=[];totals={'known_pair_seconds':0.0,'unknown_pair_seconds':0.0,'temporal_cells':0,'point_evaluations':0}
    expected=[];i=0
    # Deliberately NOT itertools.combinations or the detector's pair counter.
    while i<len(ids):
        j=i+1
        while j<len(ids):
            expected.append((ids[i],ids[j]));j+=1
        i+=1
    for pair in expected:
        if time.perf_counter()-started>wall_budget_seconds:
            return {'status':'ABORTED','reason':'Independent pair audit wall budget','pairs':rows,'expected_pairs':expected}
        result=detect({did:tracks[did] for did in pair},config,start=0,end=end,prefilter=False)
        want_events=[{k:v for k,v in e.items() if k!='id'} for e in native['events'] if tuple(e['pair'])==pair]
        got_events=[{k:v for k,v in e.items() if k!='id'} for e in result['events']]
        want_unknown=[e for e in native['unknown'] if tuple(e['pair'])==pair]
        equal=digest(want_events)==digest(got_events) and digest(want_unknown)==digest(result['unknown'])
        for key in totals:totals[key]+=result['stats'][key]
        rows.append({'pair':pair,'evaluated':True,'match':equal,'time_horizon':result['time_horizon'],
            'input_fingerprint':result['input_fingerprint'],'events':len(result['events']),
            'event_evidence_fingerprint':digest(got_events),'unknown_intervals_and_points':len(result['unknown']),
            'unknown_evidence_fingerprint':digest(result['unknown']),
            'known_pair_seconds':result['stats']['known_pair_seconds'],'unknown_pair_seconds':result['stats']['unknown_pair_seconds']})
    counters_match=all(math.isclose(value,native['stats'][key],abs_tol=1e-7,rel_tol=1e-10) for key,value in totals.items())
    expected_pair_seconds=len(expected)*end
    horizon_match=math.isclose(totals['known_pair_seconds']+totals['unknown_pair_seconds'],expected_pair_seconds,abs_tol=1e-7,rel_tol=1e-10)
    good=all(row['match'] for row in rows) and counters_match and horizon_match and native['stats']['candidate_pairs']==len(expected)
    return {'status':'PASS' if good else 'FAIL','method':'Nested ID enumeration; independent two-track detect calls, full evidence excluding run-dependent event IDs',
        'limitation':'Independent coverage/decomposition verification, same detector implementation; not separate physical safety truth',
        'pair_count':len(rows),'expected_pairs':expected,'pairs':rows,'native_counters_match':counters_match,
        'full_pair_time_covered':horizon_match,'expected_pair_seconds':expected_pair_seconds,'summed_counters':totals,
        'native_analysis_id':native['analysis_id']}
