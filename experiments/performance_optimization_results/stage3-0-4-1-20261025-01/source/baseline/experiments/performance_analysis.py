"""Read-only audit, paired summaries and unit definitions for performance batches."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import statistics

from backend.delivery_benchmark import digest
from experiments.performance_benchmark import ROOT, render_report, write_json
from experiments.verify_algorithm_research import database_snapshot


UNITS = {
    'wall_seconds':'Measured perf_counter seconds: initialization through terminal durable save, including audits/timers; excludes final queries/export.',
    'cpu_seconds':'process_time seconds over the same interval, one Python worker; CPU/wall is one-core occupancy, not machine-wide utilization.',
    'os_peak_working_set_bytes':'Process lifetime OS peak resident working set including imports and final export/read checks; not sampled RSS or Python heap.',
    'python_tracemalloc_peak_bytes':'Python allocations traced during the measured run only; diagnostic runs, null otherwise. Excludes native allocations.',
    'steps_per_wall_second':'Outer clock sync calls / measured wall seconds; does not count internal event boundaries.',
    'sim_seconds_per_wall_second':'Observed simulation seconds / wall seconds; not delivered-order throughput.',
    'deliveries_per_sim_hour':'Delivered unique orders * 3600 / observed simulation seconds; null if zero observed duration.',
    'on_time_rate_all':'On-time delivered unique orders / frozen total order count.',
    'on_time_rate_accepted':'On-time delivered unique orders / ever-admitted unique orders, including failed or still pending admissions.',
    'on_time_rate_delivered':'On-time delivered unique orders / delivered unique orders.',
    'delivery_rate_all':'Delivered unique orders / frozen total count. Failed/rejected/unreleased/pending remain in denominator.',
    'rejected_rate_all':'Rejected unique orders / frozen total count.',
    'failed_rate_all':'Final failed unique orders / frozen total count; failed attempts are not failed orders.',
    'average_wait_seconds':'Simulation seconds, first observed DEPARTED minus release per unique order. Denominator wait_sample_count; not_departed_count retained.',
    'p95_wait_sim_seconds':'Nearest rank ceil(.95*N) of the same first-departure waits. Aggregate means are means of per-run P95, not pooled P95.',
    'maximum_waiting_queue':'Exact event-order high-water count of released, unassigned orders, including recovery requeues; includes transient arrival batch before same-time assignment.',
    'busy_fraction_of_fleet_sim_time':'Union-equivalent non-overlapping attempt start-to-return/cancellation duration / (fleet size * observed simulation seconds); includes service and return, excludes charging and emergency descent.',
    'recovery_eligible_unique_orders':'Unique orders with at least one eligible recovery decision.',
    'recovered_delivered_count':'Unique delivered orders whose successful task attempt number >1.',
    'recovery_failed_unique_orders':'Eligible-recovery unique orders whose FINAL outcome is FAILED; not all fault decisions.',
    'recovery_pending_unique_orders':'Eligible-recovery unique orders neither delivered nor finally failed; includes cutoff censoring.',
    'unrecoverable_fault_decisions':'Ineligible recovery decisions (e.g. onboard cargo), not recoverable orders waiting for a drone.',
    'mean_reassignment_wait_sim_seconds':'Next attempt assigned_at - eligible decision at; denominator recovery_reassignment_wait_sample_count. Unreassigned outcomes remain explicitly counted.',
    'history_logical_bytes':'UTF-8 bytes of run record+summary+retained frame JSON in SQLite, excluding indexes/WAL/free pages; not network or total DB footprint.',
    'db_save_including_serialization':'Inclusive wall seconds for production DeliveryStore.save, including to_record/deepcopy/snapshot/JSON/SQLite transaction and durable commit.',
    'history_detail_read':'Inclusive history-detail SQL and JSON decode, seconds.',
    'history_frames_read':'All paginated trajectory queries + decode, seconds.',
    'export_json':'Read-only bounded JSON export construction including serialization, seconds. BOUNDED_LIMIT is an explicit product limit, not a complete export.',
    'timers':'Calls and inclusive seconds; dispatch contains route, capture contains snapshot, save contains snapshot/to_record; NEVER add overlapping totals.',
    'unmeasured':'Pure physical disk latency, per-process instantaneous RSS trace, network/HTTP concurrent throughput, GPU/VRAM/FPS, Wh energy are N/A.',
}


def summarize(values):
    present=[v for v in values if v is not None]
    return {'n':len(present),'missing':len(values)-len(present),
            'mean':statistics.mean(present) if present else None,
            'minimum':min(present) if present else None,'maximum':max(present) if present else None,
            'sample_sd':statistics.stdev(present) if len(present)>1 else None}


def analyze(output, check_protected=False):
    output=Path(output)
    entries=json.loads((output/'raw-results.json').read_text(encoding='utf8'))['entries']
    measured=[e for e in entries if e['status']=='MEASURED']
    # Re-render from original measurements; never rewrite raw business data/archives.
    render_report(output)
    orders_by_load_seed={};geographies={};fingerprints={};reads=0
    for e in measured:
        spec=json.loads((output/e['name']/'input.json').read_text(encoding='utf8'))
        r=e['result'];assert digest(spec)==r['input_fingerprint']
        original=json.loads((output/e['name']/'business.json').read_text(encoding='utf8'))
        assert digest(original)==r['business_fingerprint']
        case=(e['mode'],e['fleet'],e['orders'],e['seed'])
        if r['completion_status']=='COMPLETED':
            assert case not in fingerprints or fingerprints[case]==r['business_fingerprint']
            fingerprints[case]=r['business_fingerprint']
        geo=digest(spec['document']['orders'])
        key=e['orders'],e['seed']
        assert key not in orders_by_load_seed or orders_by_load_seed[key]==geo
        orders_by_load_seed[key]=geo
        geographies.setdefault(e['orders'],{})[e['seed']]=geo
        m=r['metrics']
        assert m['delivered_count']+m['failed_count']+m['rejected_count']+m['pending_count']==e['orders']
        assert m['wait_sample_count']+m['not_departed_count']==e['orders']
        if m['busy_fraction_of_fleet_sim_time'] is not None:
            assert 0<=m['busy_fraction_of_fleet_sim_time']<=1+1e-8
        assert r['read_only_queries_unchanged'] and r['terminal_clock_frozen']
        reads+=1
    for load,by_seed in geographies.items():
        assert len(set(by_seed.values()))==len(by_seed),('Fake independent seeds',load)
    paired=[]
    base=[e for e in measured if e['repeat']==0]
    # Run-level statistics; never pool duplicate executions into seed samples.
    distributions=[]
    groups=sorted({(e['mode'],e['fleet'],e['orders']) for e in base})
    for mode,fleet,load in groups:
        sample=[e for e in base if (e['mode'],e['fleet'],e['orders'])==(mode,fleet,load)]
        for key in sample[0]['result']['metrics']:
            values=[e['result']['metrics'][key] for e in sample]
            if all(v is None or isinstance(v,(int,float)) for v in values):
                distributions.append({'mode':mode,'fleet':fleet,'orders':load,'orders_per_drone':load/fleet,
                    'metric':key,'completed_n':sum(e['result']['completion_status']=='COMPLETED' for e in sample),
                    **summarize(values)})
        for key in ('wall_seconds','cpu_seconds','os_peak_working_set_bytes','history_logical_bytes',
                    'steps_per_wall_second','sim_seconds_per_wall_second'):
            distributions.append({'mode':mode,'fleet':fleet,'orders':load,'orders_per_drone':load/fleet,
                'metric':key,'completed_n':sum(e['result']['completion_status']=='COMPLETED' for e in sample),
                **summarize([e['result'][key] for e in sample])})
    with (output/'metric-distributions.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=list(distributions[0]) if distributions else ['metric'])
        writer.writeheader();writer.writerows(distributions)
    for mode in ('normal','dynamic','recovery'):
        for load in (20,60,120):
            for fleet in sorted({e['fleet'] for e in base if e['mode']==mode and e['orders']==load and e['fleet']!=1}):
                diffs=[]
                for e in base:
                    if (e['mode'],e['orders'],e['fleet'])!=(mode,load,fleet):continue
                    ref=next((b for b in base if (b['mode'],b['orders'],b['seed'],b['fleet'])==(mode,load,e['seed'],1)),None)
                    if ref:
                        diffs.append(e['result']['metrics']['deliveries_per_sim_hour']-ref['result']['metrics']['deliveries_per_sim_hour'])
                if diffs:paired.append({'mode':mode,'orders':load,'fleet':fleet,'reference_fleet':1,
                                        'metric':'deliveries_per_sim_hour_difference',**summarize(diffs)})
    write_json(output/'paired-fleet-differences.json',paired)
    write_json(output/'field-units.json',UNITS)
    baseline=json.loads((output/'protected-before.json').read_text())
    after=json.loads((output/'protected-after.json').read_text())
    assert baseline==after,'Protected before/after batch snapshots differ'
    if check_protected:
        current={p:database_snapshot(ROOT/p) for p in baseline}
        assert baseline==current,'Existing database changed since batch start; distinguish concurrent legitimate writes from benchmark writes'
    # Reopened, read-only per-run archives: selected IDs, one row/run, terminal state and full event sequence.
    import sqlite3
    from contextlib import closing
    for e in measured:
        with closing(sqlite3.connect((output/e['name']/'run.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
            records=db.execute('SELECT id,record FROM delivery_runs').fetchall()
            assert len(records)==1 and records[0][0]==e['result']['associated_run_id']
            raw=json.loads(records[0][1])
            business=json.loads((output/e['name']/'business.json').read_text(encoding='utf8'))
            assert raw['events']==business['events'] and raw['recovery']==business['recovery']
            assert raw['state']=='STOPPED'
            count,maximum=db.execute('SELECT COUNT(*),MAX(time) FROM delivery_run_frames').fetchone()
            assert count==e['result']['history_frame_count'] and maximum==raw['elapsed']
    result={'measured':len(measured),'distinct_configuration_seed_observations':len(base),
            'independence_note':'Three independent seeds within each cell. Fleet sizes and loads are paired/nested; deterministic repeats and diagnostics are not additional independent samples.',
            'independent_geographies_by_order_load':{str(load):len(v) for load,v in geographies.items()},
            'status_counts':dict(Counter(e['status'] for e in entries)),
            'completion_counts':dict(Counter(e['result']['completion_status'] for e in measured)),
            'export_counts':dict(Counter(e['result']['export_status'] for e in measured)),
            'all_archives_reopened':len(measured),'read_only_checks_passed':reads,
            'protected_databases_unchanged':len(after),'current_protected_databases_checked':check_protected,
            'seed_geography_and_cross_fleet_pairing_verified':True}
    write_json(output/'analysis-verification.json',result)
    # Retain the exact measurement and analysis sources; no token/env files.
    import shutil
    sources={}
    for file in ('experiments/performance_benchmark.py','experiments/performance_analysis.py','backend/tests/test_performance_benchmark.py'):
        destination=output/'source'/file;destination.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(ROOT/file,destination);sources[file]=hashlib.sha256(destination.read_bytes()).hexdigest()
    write_json(output/'measurement-source-manifest.json',sources)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',required=True)
    parser.add_argument('--check-protected',action='store_true')
    args=parser.parse_args()
    print(json.dumps(analyze(args.output,args.check_protected),ensure_ascii=True))
