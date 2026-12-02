"""Fresh-process offline reference/pruned measurements; never imports runtime.

Untraced timing and traced allocations are separate experiments. Windows peak
working set is a process lifetime high-water mark, not exclusive detector RSS.
"""
import argparse
import ctypes
import gc
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import tracemalloc

from algorithms.trajectory_conflicts import Config,detect,digest
from experiments.trajectory_conflict_input import load_archive


def memory():
    if os.name!='nt':
        return {'working_set_bytes':None,'lifetime_peak_working_set_bytes':None,'private_commit_bytes':None}
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_=[('cb',wintypes.DWORD),('faults',wintypes.DWORD)]+[(n,ctypes.c_size_t) for n in ('peak','working','p1','p2','n1','n2','page','peakpage')]
    kernel=ctypes.WinDLL('kernel32');kernel.GetCurrentProcess.restype=wintypes.HANDLE
    api=ctypes.WinDLL('psapi');api.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
    c=Counters();c.cb=ctypes.sizeof(c)
    if not api.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(c),c.cb):raise OSError('Process memory unavailable')
    return {'working_set_bytes':c.working,'lifetime_peak_working_set_bytes':c.peak,'private_commit_bytes':c.page}


def worker(a):
    if a.trace:tracemalloc.start()
    begin=time.perf_counter();archive=load_archive(a.database,a.run_id)
    load_time=time.perf_counter()-begin
    if archive.manifest['source_status']!='complete':raise ValueError('Benchmark requires complete frozen input')
    cfg=Config(*archive.origin,a.horizontal_m,a.vertical_m,a.max_gap_s,a.max_speed_mps)
    gc.collect();before=memory()
    load_heap=tracemalloc.get_traced_memory() if a.trace else (None,None)
    if a.trace:tracemalloc.reset_peak()
    begin=time.perf_counter();cpu=time.process_time()
    result=detect(archive.tracks,cfg,barriers=archive.barriers,start=archive.start,end=archive.end,prefilter=a.mode=='pruned')
    wall=time.perf_counter()-begin;cpu=time.process_time()-cpu
    heap=tracemalloc.get_traced_memory() if a.trace else (None,None)
    after=memory()
    # Fingerprinting output is outside timing/allocation measurements.
    semantic={k:v for k,v in result.items() if k!='stats'}
    return {'mode':a.mode,'traced':a.trace,'input_load_wall_seconds':load_time,
        'core_wall_seconds':wall,'core_cpu_seconds':cpu,'process_before':before,'process_after':after,
        'python_load_current_bytes':load_heap[0],'python_load_peak_bytes':load_heap[1],
        'python_core_current_bytes':heap[0],'python_core_peak_bytes':heap[1],
        'python_core_peak_above_entry_bytes':heap[1]-load_heap[0] if a.trace else None,
        'analysis_id':result['analysis_id'],'semantic_sha256':digest(semantic),'stats':result['stats'],
        'event_count':len(result['events']),'unknown_count':len(result['unknown'])}


def main():
    p=argparse.ArgumentParser();p.add_argument('--database',required=True);p.add_argument('--run-id',required=True)
    p.add_argument('--horizontal-m',type=float,required=True);p.add_argument('--vertical-m',type=float,required=True)
    p.add_argument('--max-gap-s',type=float,required=True);p.add_argument('--max-speed-mps',type=float,required=True)
    p.add_argument('--output');p.add_argument('--worker',action='store_true');p.add_argument('--mode',choices=('reference','pruned'))
    p.add_argument('--trace',action='store_true');a=p.parse_args()
    if a.worker:
        print(json.dumps(worker(a),allow_nan=False));return
    if not a.output:p.error('--output is required')
    out=Path(a.output);out.mkdir(parents=True,exist_ok=False)
    base=[sys.executable,'-m','experiments.benchmark_trajectory_conflicts','--worker','--database',a.database,'--run-id',a.run_id,
        '--horizontal-m',str(a.horizontal_m),'--vertical-m',str(a.vertical_m),'--max-gap-s',str(a.max_gap_s),'--max-speed-mps',str(a.max_speed_mps)]
    rows=[]
    # Alternate order for timing; memory instrumentation is measured separately.
    for repeat in range(4):
        modes=('reference','pruned') if repeat%2==0 else ('pruned','reference')
        for mode in modes:
            cmd=base+['--mode',mode]+(['--trace'] if repeat==3 else [])
            run=subprocess.run(cmd,capture_output=True,text=True,encoding='utf8',timeout=180,check=True)
            row=json.loads(run.stdout);row['repeat']=repeat;rows.append(row)
            (out/f'{mode}-{repeat}.json').write_text(json.dumps(row,indent=2),encoding='utf8')
            print(json.dumps({k:row[k] for k in ('mode','traced','core_wall_seconds','event_count','semantic_sha256')}),flush=True)
    if len({r['semantic_sha256'] for r in rows})!=1:raise AssertionError('Reference/pruned/repeat outputs differ')
    summary={'environment':{'python':sys.version,'platform':platform.platform(),'machine':platform.machine(),
        'processor':platform.processor(),'logical_cpus':os.cpu_count()},'semantic_outputs_equal':True,'rows':rows,
        'method':'Fresh processes; three untraced timings per mode, one separate tracemalloc run; 180s wall limit per worker.',
        'memory_caveat':'Windows working set is resident process memory; private commit differs; lifetime peak includes load/imports. Tracemalloc is Python allocations only.'}
    for mode in ('reference','pruned'):
        vals=[r['core_wall_seconds'] for r in rows if r['mode']==mode and not r['traced']]
        summary[mode]={'wall_median_seconds':statistics.median(vals),'wall_min_seconds':min(vals),'wall_max_seconds':max(vals)}
    (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8')


if __name__=='__main__':main()
