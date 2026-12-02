"""Segmented simulation-memory worker over production code and frozen inputs.

Each output directory/database is new. Runtime time and OS peak are captured
before history validation/export, so analysis objects cannot inflate run peaks.
"""
import argparse
from collections import defaultdict
import copy
import ctypes
import gc
import hashlib
import json
import os
from pathlib import Path
import sys
from threading import Event, Thread
import time
import tracemalloc
from unittest.mock import patch

from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
from backend.experiment_export import build_export
from experiments.performance_benchmark import audit, business_metrics
from experiments.snapshot_optimization import semantic, checksum, SQLProbe, Measurements


if os.name=='nt':
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_=[('cb',wintypes.DWORD),('faults',wintypes.DWORD)]+[(n,ctypes.c_size_t) for n in ('peak','working','p1','p2','n1','n2','page','peakpage')]
    kernel=ctypes.WinDLL('kernel32');kernel.GetCurrentProcess.restype=wintypes.HANDLE
    psapi=ctypes.WinDLL('psapi');psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]


def memory():
    if os.name=='nt':
        c=Counters();c.cb=ctypes.sizeof(c)
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(c),c.cb):raise OSError('Process memory not available')
        return {'current_working_set_bytes':c.working,'lifetime_peak_working_set_bytes':c.peak,'private_commit_bytes':c.page}
    raise RuntimeError('This measured environment uses Windows working-set counters; no guessed RSS')


class Phases:
    def __init__(self,trace):
        self.trace=trace;self.rows=[];self.label=None;self.samples=defaultdict(list);self.stop=Event()
        self.thread=Thread(target=self.sample,daemon=True);self.thread.start()
    def sample(self):
        while not self.stop.wait(.02):
            label=self.label
            if label is not None and len(self.samples[label])<10000:
                self.samples[label].append(memory()['current_working_set_bytes'])
    def call(self,label,fn,*args,**kwargs):
        if self.trace:tracemalloc.reset_peak()
        before=memory();heap_before=tracemalloc.get_traced_memory()[0] if self.trace else None
        self.label=label;start=time.perf_counter();cpu=time.process_time()
        result=fn(*args,**kwargs)
        elapsed=time.perf_counter()-start;cpu=time.process_time()-cpu;after=memory()
        heap=tracemalloc.get_traced_memory() if self.trace else (None,None)
        self.label=None;samples=self.samples.pop(label,[])
        self.rows.append({'phase':label,'wall_seconds':elapsed,'cpu_seconds':cpu,'before':before,'after':after,
            'sampled_working_set_peak_bytes':max([before['current_working_set_bytes'],after['current_working_set_bytes'],*samples]),
            'sample_count':len(samples),'python_current_before_bytes':heap_before,'python_current_after_bytes':heap[0],
            'python_peak_bytes':heap[1],'python_transient_above_entry_bytes':heap[1]-heap_before if self.trace else None})
        return result
    def close(self):self.stop.set();self.thread.join(2)


def object_size(value):
    seen=set();stack=[value];total=0;types=defaultdict(int)
    while stack:
        obj=stack.pop();identity=id(obj)
        if identity in seen:continue
        seen.add(identity);total+=sys.getsizeof(obj);types[type(obj).__name__]+=1
        if isinstance(obj,dict):stack.extend(obj.keys());stack.extend(obj.values())
        elif isinstance(obj,(tuple,list,set,frozenset)):stack.extend(obj)
        elif hasattr(obj,'__dataclass_fields__'):stack.extend(vars(obj).values())
    return {'unique_python_shallow_bytes':total,'unique_objects':len(seen),'types':dict(types)}


def worker(args):
    out=Path(args.output).resolve();out.mkdir(parents=True,exist_ok=False)
    spec=json.loads(Path(args.input).read_text(encoding='utf8'))
    (out/'input.json').write_text(json.dumps(spec,ensure_ascii=False),encoding='utf8')
    clock=[0.0];store=DeliveryStore(out/'run.sqlite3');sql=Measurements();store.db=SQLProbe(store.db,sql);sql.active=True
    if args.trace:
        # Imported before tracing: tracked heap is new allocation, not all RSS.
        from backend import delivery_api as api
        tracemalloc.start()
    phases=Phases(args.trace);start_rss=memory();start=time.perf_counter();cpu=time.process_time()
    encode_stats={'calls':0,'wall_seconds':0,'largest_output_chars':0,'max_new_peak_over_entry_bytes':0}
    dumps=json.dumps
    def encode(*a,**kw):
        entry,prior=tracemalloc.get_traced_memory() if args.trace else (0,0)
        at=time.perf_counter();result=dumps(*a,**kw)
        encode_stats['calls']+=1;encode_stats['wall_seconds']+=time.perf_counter()-at
        encode_stats['largest_output_chars']=max(encode_stats['largest_output_chars'],len(result))
        if args.trace:
            peak=tracemalloc.get_traced_memory()[1]
            if peak>prior:encode_stats['max_new_peak_over_entry_bytes']=max(encode_stats['max_new_peak_over_entry_bytes'],peak-entry)
        return result
    try:
        with patch('json.dumps',encode):
            doc=spec['document']
            run=phases.call('construct',DeliveryRun,doc['center']['lon'],doc['center']['lat'],seed=doc['seed'],city_name=doc['city_name'],
                scenario=copy.deepcopy(doc),method=spec['method'],clock=lambda:clock[0],dispatch_mode='rolling',
                recovery_enabled=True,max_reassignments=spec['max_reassignments'],release_schedule=spec['release_schedule'])
            for fault in spec['fault_plan']:run.schedule_fault(fault_id=fault['id'],kind=fault['kind'],at=fault['at'],drone_id=fault['drone_id'])
            phases.call('control_start',run.control,'start',1)
            phases.call('save',store.save,run)
            next_save=spec['save_interval_sim_seconds'];poll_done=False
            for step in range(1,spec['max_steps']+1):
                clock[0]=min(step*spec['step_seconds'],spec['max_sim_seconds'])
                phases.call('sync',run.sync)
                if step%10==0 or run.state=='STOPPED':audit(run,len(doc['orders']))
                if args.trace and not poll_done and clock[0]>=1500 and run.state=='RUNNING':
                    with patch.object(api,'initialize_storage',return_value=store):
                        response=phases.call('api_poll_diagnostic',api.persisted_response,run,include_plan=False)
                    del response;poll_done=True
                if clock[0]>=next_save or run.state=='STOPPED':
                    phases.call('save',store.save,run);next_save=clock[0]+spec['save_interval_sim_seconds']
                if run.state=='STOPPED':break
                if time.perf_counter()-start>(600 if args.trace else 180):raise RuntimeError('Bounded run wall limit reached')
                if memory()['current_working_set_bytes']>768*1024**2:raise RuntimeError('Cooperative 768 MiB working-set limit reached')
            assert run.state=='STOPPED' and run.end_reason=='COMPLETED'
            runtime={'wall_seconds':time.perf_counter()-start,'cpu_seconds':time.process_time()-cpu,'start_memory':start_rss,
                'end_memory':memory(),'steps':step,'sim_seconds':run.elapsed,
                'python_current_bytes':tracemalloc.get_traced_memory()[0] if args.trace else None,
                'python_peak_bytes':max(r['python_peak_bytes'] for r in phases.rows) if args.trace else None,
                'python_main_peak_bytes':max(r['python_peak_bytes'] for r in phases.rows if r['phase']!='api_poll_diagnostic') if args.trace else None,
                'sql_native':copy.deepcopy(sql.values),'json_dumps':copy.deepcopy(encode_stats)}
        sql.active=False
        if args.trace:
            snapshot=tracemalloc.take_snapshot()
            top=[{'file':str(s.traceback[0].filename),'line':s.traceback[0].lineno,'bytes':s.size,'count':s.count} for s in snapshot.statistics('lineno')[:25]]
            del snapshot;gc.collect()
        else:top=None
        # All below stages are explicitly excluded from runtime peak/time.
        ui=phases.call('ui_snapshot',run._snapshot_current,False);del ui;gc.collect()
        checkpoint=phases.call('public_checkpoint_deepcopy',run.to_record);del checkpoint;gc.collect()
        listing=phases.call('history_list',store.history_list);del listing;gc.collect()
        detail=phases.call('history_detail',store.history_detail,run.id);del detail;gc.collect()
        h=hashlib.sha256();h.update(b'[');count=0;cursor=0
        with (out/'frames.jsonl').open('w',encoding='utf8') as stream:
            while True:
                page=phases.call('history_frame_page',store.history_frames,run.id,cursor,200)
                for frame in page['frames']:
                    encoded=dumps(frame,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
                    if count:h.update(b',')
                    h.update(encoded);count+=1;stream.write(encoded.decode()+'\n')
                more=page['has_more'];cursor=page['next_after_seq'];del page
                if not more:break
        h.update(b']')
        artifacts={}
        for format in ('json','zip'):
            artifact=phases.call('export_'+format,build_export,store,run.id,format)
            artifacts[format]={'bytes':artifact.size,'sha256':artifact.sha256}
            with (out/('export.'+format)).open('wb') as file:
                for chunk in artifact.chunks():file.write(chunk)
            del artifact;gc.collect()
        phases.close()
        if args.trace:tracemalloc.stop()
        # Post-measurement validation/graphs cannot contaminate reported peaks.
        group={key:getattr(run,key) for key in ('scene','orders','jobs','events','rolling','recovery')}
        group['recording']=run.recording.data
        sizes={key:object_size(value) for key,value in group.items()};sizes['combined_unique']=object_size(list(group.values()))
        metrics=business_metrics(run,len(doc['orders']));audit(run,len(doc['orders']))
        raw=store.get(run.id);checkpoint_hash=checksum(semantic(raw,run.id))
        business={'orders':run._snapshot_current(False)['orders'],'drones':run._snapshot_current(False)['drones'],
            'events':run.events,'recovery':run.recovery,'faults':run.faults,'metrics':metrics,'end_reason':run.end_reason}
        business_hash=checksum(business)
        frozen=checksum(semantic(run.to_record(),run.id));clock[0]+=100;run.sync();assert checksum(semantic(run.to_record(),run.id))==frozen
        restored=DeliveryRun.from_record(raw,clock=lambda:0);assert restored.metrics()==run.metrics()
        archive=store.db.execute('SELECT length(CAST(record AS BLOB))+length(CAST(summary AS BLOB))+(SELECT SUM(length(CAST(frame AS BLOB))) FROM delivery_run_frames) FROM delivery_runs').fetchone()[0]
        result={'trace':args.trace,'source_file':sys.modules[DeliveryRun.__module__].__file__,'runtime':runtime,'phases':phases.rows,
            'retained_objects':sizes,'top_retained_allocations':top,'metrics':metrics,'frame_count':count,'frame_sha256':h.hexdigest(),
            'business_sha256':business_hash,'checkpoint_sha256':checkpoint_hash,'run_id':run.id,'archive_logical_bytes':archive,
            'artifacts':artifacts,'natural_clock_frozen':True,'restored_metrics_equal':True,
            'measurement_notes':'Windows working set vs lifetime peak; phase peak sampled at 20 ms is a lower bound. Traced run includes one API-poll diagnostic; never mix traced wall/OS numbers into untraced performance.'}
        with (out/'business.json').open('w',encoding='utf8') as file:json.dump(business,file,ensure_ascii=False,sort_keys=True)
        (out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        print(json.dumps({'result':str(out),'runtime':runtime,'frame_count':count,'objects_bytes':sizes['combined_unique']['unique_python_shallow_bytes']}),flush=True)
    finally:
        phases.close()
        if tracemalloc.is_tracing():tracemalloc.stop()
        store.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--input',required=True);parser.add_argument('--output',required=True);parser.add_argument('--trace',action='store_true')
    worker(parser.parse_args())
