"""Bounded, subprocess-isolated measurements over the production rolling runtime.

No scheduler implementation lives here. Timers wrap existing functions, and all
archives are written below a newly created output directory. Wall/CPU observations
are deliberately excluded from deterministic business-result fingerprints.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import cProfile
import csv
import ctypes
import functools
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import pstats
import random
import statistics
import subprocess
import sys
import time
import tracemalloc
from unittest.mock import patch

from backend.delivery_benchmark import benchmark_metrics, digest, runtime_version
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import MAX_DELIVERY_DRONES, ScenarioDocument
from backend.delivery_store import DeliveryStore, HistoryExportLimit
from backend import delivery_rolling, delivery_recording
from backend.delivery_recovery import validate as validate_recovery
from backend.experiment_export import build_export
from experiments.multi_uav_baseline import make_document
from experiments.verify_algorithm_research import database_snapshot, trusted_builds

ROOT = Path(__file__).resolve().parents[1]
SEEDS = (42, 137, 2026)
FLEETS = (1, 3, 5, 10, 20)
LOADS = (20, 60, 120)
MODES = ('normal', 'dynamic', 'recovery')
CELLS = (('normal',1,20), ('normal',3,20), ('normal',5,20), ('normal',10,20),
         ('normal',5,60), ('normal',10,120), ('dynamic',1,20), ('dynamic',3,60),
         ('dynamic',5,60), ('dynamic',10,120), ('recovery',1,20), ('recovery',3,20),
         ('recovery',5,60), ('recovery',10,120), ('recovery',16,60))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                   allow_nan=False, indent=2)+'\n', encoding='utf8')


def percentile(values, fraction=.95):
    values = sorted(values)
    return values[max(0, math.ceil(len(values)*fraction)-1)] if values else None


def freeze(fleet, count, seed, mode):
    """Order geography and releases do not depend on fleet size."""
    if mode not in MODES:
        raise ValueError('Unknown workload')
    doc = make_document(fleet, count, seed)
    rng = random.Random(seed)
    for i, order in enumerate(doc['orders']):
        angle = 0 if i < 2 else rng.uniform(-math.pi, math.pi)
        pickup, dropoff = 600+rng.randrange(31), 1200+rng.randrange(31)
        order.update(pickup=[pickup*math.cos(angle), pickup*math.sin(angle)],
                     dropoff=[dropoff*math.cos(angle), dropoff*math.sin(angle)],
                     payload_kg=1+rng.randrange(3)*.2, deadline_minutes=180)
    doc = ScenarioDocument.model_validate(doc).model_dump(mode='json')
    releases = [{'order_id':o['id'], 'released_at':float((i//5)*30 if mode!='normal' else 0)}
                for i,o in enumerate(doc['orders'])]
    faults = []
    if mode == 'recovery':
        faults.append({'id':'F-uncollected', 'kind':'DRONE_FAILURE', 'at':20, 'drone_id':'D01'})
        if fleet >= 3:
            faults.append({'id':'F-onboard', 'kind':'DRONE_FAILURE', 'at':100, 'drone_id':'D02'})
    return {'schema_version':'mozi-performance-v1', 'document':doc, 'release_schedule':releases,
            'fault_plan':faults, 'method':'shortest', 'max_sim_seconds':14400,
            'step_seconds':30, 'save_interval_sim_seconds':60, 'max_steps':480,
            'max_reassignments':2}


def rss_peak_bytes():
    """OS process peak working set, includes interpreter/imports, not Python heap."""
    if os.name == 'nt':
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_=[('cb',wintypes.DWORD),('PageFaultCount',wintypes.DWORD)]+[
                (name,ctypes.c_size_t) for name in ('PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage',
                    'QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage')]
        counters=Counters();counters.cb=ctypes.sizeof(counters)
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.GetCurrentProcess.restype=wintypes.HANDLE
        psapi=ctypes.WinDLL('psapi',use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(counters),counters.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        return counters.PeakWorkingSetSize
    import resource
    value=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform=='darwin' else value*1024


class Timers:
    def __init__(self):
        self.values={}

    @contextlib.contextmanager
    def measure(self, name):
        start=time.perf_counter()
        try:
            yield
        finally:
            self.values.setdefault(name,[]).append(time.perf_counter()-start)

    def wrap(self, name, function):
        @functools.wraps(function)
        def measured(*args, **kwargs):
            with self.measure(name):
                return function(*args, **kwargs)
        return measured

    def report(self):
        return {name:{'calls':len(v),'total_wall_seconds':sum(v),
                      'mean_wall_seconds':statistics.mean(v), 'p95_wall_seconds':percentile(v)}
                for name,v in self.values.items()}


def audit(run, expected_count):
    """Attempt-level half-open ownership checks; recovery is allowed to reassign."""
    validate_recovery(run)
    attempts=run.recovery['attempts']
    for key in ('order_id','drone_id'):
        groups={}
        for attempt in attempts:
            job=attempt['job']
            end=job.get('cancelled_at',job['return_at']) if key=='order_id' else job.get('flight_ended_at',job['return_at'])
            if end>job['start']:
                groups.setdefault(attempt[key],[]).append((job['start'],end,attempt['id']))
        for group in groups.values():
            ordered=sorted(group)
            assert all(a[1]<=b[0]+1e-8 for a,b in zip(ordered,ordered[1:])),(key,ordered)
    for drone,emergency in run.emergencies.items():
        assert not any(a['drone_id']==drone and a['assigned_at']>emergency['at'] for a in attempts)
    for decision in run.recovery['decisions']:
        if decision['cargo']['state']!='AT_PICKUP':
            assert not decision['eligible']
            original=next(a for a in attempts if a['id']==decision['attempt_id'])
            assert not any(a['order_id']==decision['order_id'] and a['number']>original['number'] for a in attempts)
    delivered=[e['order_id'] for e in run.events if e['kind']=='DELIVERED']
    assert len(delivered)==len(set(delivered))
    metrics=benchmark_metrics(run,expected_count)
    assert metrics['pending_count']>=0
    assert metrics['delivered_count']+metrics['failed_count']+metrics['rejected_count']+metrics['pending_count']==expected_count
    if run.end_reason=='COMPLETED':
        assert metrics['pending_count']==0 and not run.pending_order_count
        assert all(e['resolved'] for e in run.emergencies.values())
        assert all('cancelled_at' in j or j['return_at']<=run.elapsed+1e-8 for j in run.jobs)
    return metrics


def business_metrics(run, count):
    result=benchmark_metrics(run,count)
    first={}
    queue=set();maximum=0
    for event in run.events:
        oid=event['order_id'];kind=event['kind']
        if kind in ('ORDER_ARRIVED','RECOVERY_QUEUED'):queue.add(oid)
        if kind in ('ASSIGNED','REJECTED','ORDER_FAILED','RECOVERY_EXHAUSTED','ORDER_STOPPED'):queue.discard(oid)
        maximum=max(maximum,len(queue))
        if kind=='DEPARTED':first.setdefault(oid,event['time'])
    waits=[first[o['id']]-o['created_at'] for o in run.orders if o['id'] in first]
    decisions=run.recovery['decisions'];attempts=run.recovery['attempts']
    delivered={e['order_id'] for e in run.events if e['kind']=='DELIVERED'}
    recovery_waits=[];eligible_orders=set();recovery_failed=set();recovery_pending=set()
    orders={o['id']:o for o in run.orders}
    for d in decisions:
        if not d['eligible']:continue
        eligible_orders.add(d['order_id'])
        next_attempt=next((a for a in attempts if a['order_id']==d['order_id'] and a['number']==d['reassignment_number']+1),None)
        if next_attempt:recovery_waits.append(next_attempt['assigned_at']-d['at'])
        o=orders[d['order_id']]
        if o.get('outcome')=='FAILED':recovery_failed.add(o['id'])
        elif o['id'] not in delivered:recovery_pending.add(o['id'])
    occupied=sum(max(0,min(run.elapsed,a['job'].get('cancelled_at',a['job']['return_at']))-a['job']['start']) for a in attempts)
    denominator=run.elapsed*len(run.scene['drones'])
    result.update(delivery_rate_all=result['delivered_count']/count if count else None,
        rejected_rate_all=result['rejected_count']/count if count else None,
        failed_rate_all=result['failed_count']/count if count else None,
        deliveries_per_sim_hour=result['delivered_count']*3600/run.elapsed if run.elapsed else None,
        p95_wait_sim_seconds=percentile(waits),wait_sample_count=len(waits),
        not_departed_count=count-len(waits),maximum_waiting_queue=maximum,
        busy_fraction_of_fleet_sim_time=occupied/denominator if denominator else None,
        recovery_eligible_unique_orders=len(eligible_orders),recovery_failed_unique_orders=len(recovery_failed),
        recovery_pending_unique_orders=len(recovery_pending),
        recovered_delivered_count=run.metrics()['recovered_delivered_count'],
        unrecoverable_fault_decisions=sum(not d['eligible'] for d in decisions),
        recovery_reassignment_wait_sample_count=len(recovery_waits),
        mean_reassignment_wait_sim_seconds=statistics.mean(recovery_waits) if recovery_waits else None,
        p95_reassignment_wait_sim_seconds=percentile(recovery_waits))
    return result


def execute(spec, output, *, diagnostics=False, max_wall=120, max_memory_mb=768):
    """One child only: patches/timers never affect the trusted server process."""
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    write_json(output/'input.json',spec)
    clock=[0.0];timers=Timers();steps=0;status='COMPLETED';checks=0
    db=DeliveryStore(output/'run.sqlite3')
    profile=cProfile.Profile() if diagnostics else None
    if diagnostics:tracemalloc.start()
    begin=time.perf_counter();cpu=time.process_time()
    try:
        with contextlib.ExitStack() as stack:
            for owner,name,label in [(delivery_rolling,'dispatch','dispatch'),(DeliveryRun,'_route','route'),
                    (delivery_recording.DeliveryRecording,'capture','capture'),(DeliveryRun,'_snapshot_current','snapshot'),
                    (DeliveryRun,'to_record','to_record'),(DeliveryStore,'save','db_save_including_serialization')]:
                stack.enter_context(patch.object(owner,name,timers.wrap(label,getattr(owner,name))))
            if profile:profile.enable()
            doc=copy.deepcopy(spec['document'])
            run=DeliveryRun(doc['center']['lon'],doc['center']['lat'],seed=doc['seed'],city_name=doc['city_name'],
                scenario=doc,method=spec['method'],clock=lambda:clock[0],dispatch_mode='rolling',
                recovery_enabled=True,max_reassignments=spec['max_reassignments'],release_schedule=spec['release_schedule'])
            for fault in spec['fault_plan']:
                run.schedule_fault(**{'fault_id':fault['id'],'kind':fault['kind'],'at':fault['at'],'drone_id':fault['drone_id']})
            run.control('start',1)
            next_save=spec['save_interval_sim_seconds']
            db.save(run)
            for step in range(1,spec['max_steps']+1):
                clock[0]=min(step*spec['step_seconds'],spec['max_sim_seconds'])
                with timers.measure('sync'):run.sync()
                steps+=1
                # Full ownership checks throughout the run, not merely the final frame.
                if step%10==0 or run.state=='STOPPED':
                    with timers.measure('correctness_audit'):audit(run,len(doc['orders']))
                    checks+=1
                if clock[0]>=next_save or run.state=='STOPPED':
                    db.save(run);next_save=clock[0]+spec['save_interval_sim_seconds']
                if run.state=='STOPPED':break
                if clock[0]>=spec['max_sim_seconds']:status='SIM_TIME_LIMIT';break
                if time.perf_counter()-begin>max_wall:status='WALL_TIME_LIMIT';break
                if rss_peak_bytes()>max_memory_mb*1024**2:status='MEMORY_LIMIT';break
            else:status='STEP_LIMIT'
            if run.state!='STOPPED':run.control('stop');db.save(run)
            if profile:profile.disable()
        wall=time.perf_counter()-begin;cpu_seconds=time.process_time()-cpu
        heap_peak=tracemalloc.get_traced_memory()[1] if diagnostics else None
        if diagnostics:tracemalloc.stop()
        metrics=business_metrics(run,len(doc['orders']));audit(run,len(doc['orders']))
        snapshot=run._snapshot_current(False)
        behavior={'orders':snapshot['orders'],'drones':snapshot['drones'],'events':run.events,
                  'recovery':run.recovery,'faults':run.faults,'metrics':metrics,'end_reason':run.end_reason}
        write_json(output/'business.json',behavior)
        before=database_snapshot(output/'run.sqlite3')
        frozen=digest(run.to_record());read_times={}
        with timers.measure('history_detail_read'):detail=db.history_detail(run.id)
        with timers.measure('history_frames_read'):
            frames=[];cursor=0
            while True:
                page=db.history_frames(run.id,cursor,200);frames.extend(page['frames'])
                if not page['has_more']:break
                cursor=page['next_after_seq']
        export_status='PASS';artifact=None
        try:
            with timers.measure('export_json'):
                artifact=build_export(db,run.id,'json')
            read_times['export_bytes']=artifact.size
        except HistoryExportLimit as error:
            export_status='BOUNDED_LIMIT';read_times['export_limit']=str(error)
        finally:
            if artifact:artifact.close()
        assert database_snapshot(output/'run.sqlite3')==before
        assert digest(run.to_record())==frozen
        assert detail['id']==run.id and frames and frames[-1]['time']==run.elapsed
        # A terminal clock must stay frozen, including metrics, events and recording.
        clock[0]+=100;run.sync();assert digest(run.to_record())==frozen
        stored=db.get(run.id)
        restored=DeliveryRun.from_record(stored,clock=lambda:0)
        assert restored.metrics()==run.metrics()
        payload_bytes=db.db.execute('SELECT length(CAST(record AS BLOB))+length(CAST(summary AS BLOB)) FROM delivery_runs').fetchone()[0]
        frame_bytes=db.db.execute('SELECT COALESCE(SUM(length(CAST(frame AS BLOB))),0) FROM delivery_run_frames').fetchone()[0]
        result={'schema_version':'mozi-performance-result-v1','associated_run_id':run.id,
            'input_fingerprint':digest(spec),'business_fingerprint':digest(behavior),'completion_status':status,
            'runtime_end_reason':run.end_reason,'metrics':metrics,'timers':timers.report(),
            'wall_seconds':wall,'cpu_seconds':cpu_seconds,'cpu_one_core_fraction':cpu_seconds/wall if wall else None,
            'steps':steps,'steps_per_wall_second':steps/wall if wall else None,
            'sim_seconds_per_wall_second':run.elapsed/wall if wall else None,'os_peak_working_set_bytes':rss_peak_bytes(),
            'python_tracemalloc_peak_bytes':heap_peak,'diagnostic_run':diagnostics,
            'correctness_audit_count':checks,'read_only_queries_unchanged':True,'terminal_clock_frozen':True,
            'restored_metrics_equal':True,'history_frame_count':len(frames),'history_logical_bytes':payload_bytes+frame_bytes,
            'history_record_bytes':payload_bytes,'history_frames_bytes':frame_bytes,
            'export_status':export_status,**read_times}
        write_json(output/'result.json',result)
        if profile:
            profile.dump_stats(output/'profile.pstats')
            with (output/'profile.txt').open('w',encoding='utf8') as stream:
                pstats.Stats(profile,stream=stream).strip_dirs().sort_stats('cumulative').print_stats(35)
        return result
    finally:
        if tracemalloc.is_tracing():tracemalloc.stop()
        db.close()


def requested_matrix():
    return [{'mode':m,'fleet':f,'orders':n,'seed':s,
             'coverage':f'UNSUPPORTED_FLEET_LIMIT_{MAX_DELIVERY_DRONES}' if f>MAX_DELIVERY_DRONES else 'SELECTED' if (m,f,n) in CELLS else 'NOT_SELECTED_RESOURCE_BUDGET'}
            for m in MODES for f in FLEETS for n in LOADS for s in SEEDS]


def run_batch(output, total_wall=1500, case_wall=120):
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=False)
    baseline=json.loads((ROOT/'logs/stage3-0-3-final/db-before.json').read_text())
    before={p:database_snapshot(ROOT/p) for p in baseline}
    write_json(output/'protected-before.json',before)
    write_json(output/'environment.json',{'platform':platform.platform(),'python':sys.version,
        'logical_cpu_count':os.cpu_count(),'runtime':runtime_version(),'trusted_builds':trusted_builds(),
        'protocol':'Offline single-worker; 30s controlled steps; production 5s recorder retained; 60 sim s save cadence; not HTTP load test',
        'limits':{'total_wall_seconds':total_wall,'child_wall_seconds':case_wall,'child_peak_working_set_mb':768,
                  'max_sim_seconds':14400,'max_steps':480}})
    entries=[];begin=time.perf_counter()
    specifications=[(mode,fleet,count,seed,0,False,60) for mode,fleet,count in CELLS for seed in SEEDS]
    # Deterministic repeats, and separately labelled paired persistence/profile diagnostics.
    specifications += [('normal',10,120,42,1,False,60),('recovery',5,60,42,1,False,60)]
    specifications += [('recovery',5,60,42,2,True,60),('recovery',5,60,42,3,False,30)]
    for index,(mode,fleet,count,seed,repeat,diagnostic,save_interval) in enumerate(specifications):
        name=f'{mode}-u{fleet}-o{count}-s{seed}-r{repeat}'
        row={'name':name,'mode':mode,'fleet':fleet,'orders':count,'seed':seed,'repeat':repeat,
             'diagnostic':diagnostic,'save_interval_sim_seconds':save_interval}
        if time.perf_counter()-begin>=total_wall:
            entries.append({**row,'status':'BATCH_BUDGET_NOT_RUN'});continue
        spec=freeze(fleet,count,seed,mode);spec['save_interval_sim_seconds']=save_interval
        input_path=output/(name+'-input.json');write_json(input_path,spec)
        command=[sys.executable,'-m','experiments.performance_benchmark','--worker',str(input_path),
                 '--output',str(output/name),'--case-wall',str(case_wall)]
        if diagnostic:command.append('--diagnostics')
        env=dict(os.environ,PYTHONPATH=str(ROOT)+';'+str(ROOT/'backend'))
        timeout=min(case_wall+15,max(1,total_wall-(time.perf_counter()-begin)))
        try:
            with (output/(name+'.log')).open('wb') as log:
                process=subprocess.run(command,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)
            if process.returncode:
                row.update(status='ERROR',returncode=process.returncode)
            else:
                row.update(status='MEASURED',result=json.loads((output/name/'result.json').read_text(encoding='utf8')))
        except subprocess.TimeoutExpired:
            row.update(status='CHILD_TIMEOUT')
        entries.append(row);write_json(output/'raw-results.json',{'entries':entries})
        print(json.dumps({**{k:row[k] for k in ('name','status')},
                          'wall_seconds':row.get('result',{}).get('wall_seconds')}),flush=True)
    after={p:database_snapshot(ROOT/p) for p in before}
    write_json(output/'protected-after.json',after);assert before==after
    write_json(output/'raw-results.json',{'entries':entries})
    matrix=requested_matrix()
    for row in matrix:
        match=next((e for e in entries if all(e[k]==row[k] for k in ('mode','fleet','orders','seed')) and e['repeat']==0),None)
        if match:row['coverage']=match['status']
    matrix += [{'mode':e['mode'],'fleet':e['fleet'],'orders':e['orders'],'seed':e['seed'],
                'coverage':e['status'],'supplemental':True} for e in entries if e['fleet']==16 and e['repeat']==0]
    write_json(output/'matrix.json',matrix)
    render_report(output)


def render_report(output):
    output=Path(output)
    entries=json.loads((output/'raw-results.json').read_text(encoding='utf8'))['entries']
    measured=[e for e in entries if e['status']=='MEASURED']
    rows=[]
    for e in measured:
        r=e['result'];m=r['metrics']
        rows.append({**{k:v for k,v in e.items() if k!='result'},
            **{k:v for k,v in r.items() if k not in ('metrics','timers')},**m,
            **{f'{label}_{field}':value for label,v in r['timers'].items() for field,value in v.items()}})
    fields=list(dict.fromkeys(k for row in rows for k in row))
    with (output/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=fields);writer.writeheader();writer.writerows(rows)
    repeats=[]
    for e in measured:
        if not e['repeat']:continue
        baseline=next(x for x in measured if x['repeat']==0 and all(e[k]==x[k] for k in ('mode','fleet','orders','seed')))
        comparable=e['result']['completion_status']==baseline['result']['completion_status']=='COMPLETED'
        equal=e['result']['business_fingerprint']==baseline['result']['business_fingerprint'] if comparable else None
        repeats.append({'name':e['name'],'baseline':baseline['name'],'business_equal':equal,
                        'diagnostic':e['diagnostic'],'save_interval':e['save_interval_sim_seconds'],
                        'comparison_status':'PAIRED_COMPLETE' if comparable else 'CUTOFF_NOT_COMPARABLE'})
        if comparable:assert equal, repeats[-1]
        elif not e['diagnostic']:raise ValueError('Incomplete non-diagnostic repeat: '+e['name'])
    write_json(output/'repeat-checks.json',repeats)
    lines=['# Measured multi-UAV performance','',
        'Single worker, shortest only. Three independent seeded geographies per measured cell; repeats are not independent samples.',
        'Wall times include initialization, 5-s history capture, audits and periodic durable saves; exclude final read/export validation. Timers overlap and must not be summed.',
        'Peak working set is OS process peak including imports; tracemalloc/cProfile only in labelled diagnostic runs. Not browser FPS or concurrent API throughput.',
        '', '| Workload | UAV | Orders | N | Wall mean s | Wall min–max s | Peak memory max MiB | Delivered mean | Pending max | Wait mean s | Wait P95 mean s | Delivered/sim h mean |',
        '| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    aggregate=[]
    for mode,fleet,count in CELLS:
        sample=[e for e in measured if e['repeat']==0 and (e['mode'],e['fleet'],e['orders'])==(mode,fleet,count)]
        if not sample:continue
        wall=[e['result']['wall_seconds'] for e in sample]
        def avg(key):
            values=[e['result']['metrics'][key] for e in sample if e['result']['metrics'][key] is not None]
            return statistics.mean(values) if values else None
        a={'mode':mode,'fleet':fleet,'orders':count,'n':len(sample),'wall_mean_seconds':statistics.mean(wall),
           'wall_min_seconds':min(wall),'wall_max_seconds':max(wall),'wall_sample_sd_seconds':statistics.stdev(wall) if len(wall)>1 else None,
           'peak_working_set_max_mib':max(e['result']['os_peak_working_set_bytes'] for e in sample)/1024**2,
           'delivered_mean':avg('delivered_count'),'pending_max':max(e['result']['metrics']['pending_count'] for e in sample),
           'wait_mean_sim_seconds':avg('average_wait_seconds'),'wait_p95_mean_sim_seconds':avg('p95_wait_sim_seconds'),
           'delivered_per_sim_hour_mean':avg('deliveries_per_sim_hour')}
        aggregate.append(a)
        fmt=lambda v:'N/A' if v is None else f'{v:.3f}'
        lines.append('| '+ ' | '.join([mode,str(fleet),str(count),str(len(sample)),fmt(a['wall_mean_seconds']),
            f'{min(wall):.3f}–{max(wall):.3f}',fmt(a['peak_working_set_max_mib']),fmt(a['delivered_mean']),
            str(a['pending_max']),fmt(a['wait_mean_sim_seconds']),fmt(a['wait_p95_mean_sim_seconds']),fmt(a['delivered_per_sim_hour_mean'])])+' |')
    write_json(output/'aggregate.json',aggregate)
    lines+=['','## Coverage and caveats','',
        f'Measured {len(measured)} executions; distinct configuration/seed observations: {sum(e["repeat"]==0 for e in measured)} (paired across fleet sizes; not that many independent random samples).',
        f'Naturally completed: {sum(e["result"]["completion_status"]=="COMPLETED" for e in measured)}; resource/time-limited: {sum(e["result"]["completion_status"]!="COMPLETED" for e in measured)}. Limited diagnostic runs are excluded from the main table.',
        f'Failed or budget-unrun: {sum(e["status"]!="MEASURED" for e in entries)}. Exact requested/supplemental coverage: matrix.json.',
        f'Current scenario fleet limit: {MAX_DELIVERY_DRONES}. This fixed matrix may leave supported cells unselected for its resource budget; a 16-UAV result is not a substituted successful 20-UAV test.',
        'Same load/seed/mode shares orders and releases across fleet sizes; aircraft IDs/heights and recovery fault count differ. One-UAV recovery cannot succeed without a healthy replacement.',
        'Waiting metrics cover first observed departure per order. not_departed_count/pending_count keep excluded observations visible. P95 is nearest rank; averaged per-run P95 is not pooled P95.',
        'Busy fraction integrates start-to-return/cancellation attempt intervals over fleet*observed simulation seconds, including service/return, excluding charging/emergency.',
        'No Wh estimate. No statistical significance claim from three seeds. No frontend frame-rate acceptance inferred from backend measurements.',
        '', '## Deterministic rechecks','', '```json',json.dumps(repeats,indent=2),'```','']
    (output/'report.md').write_text('\n'.join(lines),encoding='utf8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True);parser.add_argument('--worker')
    parser.add_argument('--diagnostics',action='store_true')
    parser.add_argument('--case-wall',type=float,default=120);parser.add_argument('--total-wall',type=float,default=1500)
    parser.add_argument('--report-only',action='store_true')
    args=parser.parse_args()
    if not 1<=args.case_wall<=600 or not 1<=args.total_wall<=3600:parser.error('Wall budget out of bounds')
    if args.worker:
        execute(json.loads(Path(args.worker).read_text(encoding='utf8')),args.output,
                diagnostics=args.diagnostics,max_wall=args.case_wall)
    elif args.report_only:render_report(args.output)
    else:run_batch(args.output,args.total_wall,args.case_wall)


if __name__=='__main__':main()
