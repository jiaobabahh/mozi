"""Task31 measurement only. No executor changes, global limit edits or services.

Diagnostic calls use an explicit private execution deadline in an owned child;
the formal P3 API and its 30-second ceiling remain untouched.
"""
import argparse
import ast
import copy
import ctypes
import gc
import hashlib
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tracemalloc

from algorithms.trajectory_conflicts import digest
from backend import fixed_plan_replay_p1 as shared
from backend import fixed_plan_replay_p2 as p2
from backend import fixed_plan_replay_p3 as p3


class Counters(ctypes.Structure):
    _fields_=[('cb',ctypes.c_ulong),('PageFaultCount',ctypes.c_ulong)]+[
        (name,ctypes.c_size_t) for name in ('PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage',
        'QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage','PrivateUsage')]


def process_memory(handle=None):
    """Kernel process counters; peak is lifetime working-set high-water, not VMS."""
    if os.name!='nt':return {'available':False,'reason':'Windows working-set measurement only'}
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.GetCurrentProcess.restype=ctypes.c_void_p
    psapi=ctypes.WinDLL('psapi',use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes=[ctypes.c_void_p,ctypes.POINTER(Counters),ctypes.c_ulong]
    psapi.GetProcessMemoryInfo.restype=ctypes.c_int
    value=Counters();value.cb=ctypes.sizeof(value)
    h=kernel.GetCurrentProcess() if handle is None else int(handle)
    if not psapi.GetProcessMemoryInfo(h,ctypes.byref(value),value.cb):
        return {'available':False,'winerror':ctypes.get_last_error()}
    return {'available':True,'working_set_bytes':value.WorkingSetSize,'peak_working_set_bytes':value.PeakWorkingSetSize,
        'private_usage_bytes':value.PrivateUsage,'peak_pagefile_bytes':value.PeakPagefileUsage}


class LedgerProbe:
    """Own-process diagnostic line probe. No source rewrite or runtime patch.

    Timed block includes trace dispatch overhead; never substitute for normal
    uninstrumented branch CPU time. Refuses to replace an existing debugger.
    """
    def __init__(self):
        source,base=inspect.getsourcelines(shared._execute)
        tree=ast.parse(''.join(source));matches=[]
        for node in ast.walk(tree):
            if isinstance(node,ast.If) and ast.unparse(node.test)=="kind in ('ACQUIRE', 'RELEASE')":matches.append(node)
        if len(matches)!=1:raise RuntimeError('Resource branch cannot be identified uniquely')
        branch=matches[0];self.first=base+branch.body[0].lineno-1;self.last=base+branch.body[-1].lineno-1
        self.frames={};self.results=[]
    def trace(self,frame,event,arg):
        if frame.f_code is not shared._execute.__code__:return None
        key=id(frame)
        if event=='call':self.frames[key]={'start':None,'seconds':0.0,'operations':0}
        state=self.frames.get(key)
        if state is None:return self.trace
        if event=='line':
            if frame.f_lineno==self.first:state['start']=time.perf_counter();state['operations']+=1
            if frame.f_lineno==self.last and state['start'] is not None:
                state['seconds']+=time.perf_counter()-state['start'];state['start']=None
        if event=='return':
            if state['start'] is not None:state['seconds']+=time.perf_counter()-state['start']
            self.results.append({k:v for k,v in state.items() if k!='start'});del self.frames[key]
        return self.trace
    def __enter__(self):
        if sys.gettrace() is not None:raise RuntimeError('Existing tracing session; probe not installed')
        sys.settrace(self.trace);return self
    def __exit__(self,*args):sys.settrace(None)


def diagnostic(payload,seconds,metrics):
    """Explicit research adapter, not a widened formal P3 control interface."""
    if not 30<seconds<=120:raise ValueError('Diagnostic budget must be explicit, >30 and <=120 seconds')
    p,c,r=p2.canonical_inputs(payload['plan'],payload['candidate'],payload['resource_model'])
    limits=copy.deepcopy(payload['limits']);before=time.perf_counter();deadline=before+seconds
    config,drones,orders,tasks,_,_,_=shared._validate(p,c,r,limits,profile=p3.PROFILE)
    metrics['validation_seconds']=time.perf_counter()-before
    out={'status':'COMPLETE','baseline':None,'candidate':None,'diagnostic_only':True,'not_formal_acceptance':True,
        'formal_limits':limits,'diagnostic_wall_seconds':seconds}
    for side,waits,charges in [('baseline',{tid:0 for tid in tasks},{tid:t['charge'] for tid,t in tasks.items()}),
        ('candidate',c['wait_seconds_by_task'],c['charge_windows_by_task'])]:
        stage={};start=time.perf_counter()
        value=shared._execute(p,drones,orders,tasks,r,waits,charges,config,limits,deadline,
            scope='EXPLICIT_SYNTHETIC_P3_ONLY_NOT_REAL_HISTORY_FEASIBILITY_OR_FLIGHT_SAFETY',measurements=stage)
        stage['execution_seconds']=time.perf_counter()-start;metrics[side]=stage
        if time.perf_counter()>deadline:
            value['execution_status']='ABORTED';value['reasons'].append({'code':'DIAGNOSTIC_WALL_LIMIT','message':'Explicit diagnostic budget exceeded'})
            value['declared_model_constraints_satisfied']=False
        value['coverage_status']='FULL' if value['conflict_analysis'] is not None else 'PARTIAL' if value['events'] else 'NOT_EXECUTED'
        value['fleet_pair_count']=len(drones)*(len(drones)-1)//2;out[side]=value
    out['status']=out['candidate']['execution_status']
    return out


def summarize(result):
    """Release no data here; only return scalars/hashes, never retain trajectories."""
    data={'status':result['status'],'sides':{}}
    for side in ('baseline','candidate'):
        value=result.get(side)
        if value is None:continue
        cf=value.get('conflict_analysis');events=value['events'];ledger=value['resource_ledger']
        data['sides'][side]={'status':value['execution_status'],'coverage':value.get('coverage_status'),
            'simulation_time':value.get('simulation_time'),'events':len(events),'points':sum(map(len,value['trajectories'].values())),
            'orders':len(value['order_results']),'delivered':sum(v['state']=='DELIVERED' for v in value['order_results']),
            'reservations':len(value['executed_reservations']),'pool_acquires':sum(v['operation']=='ACQUIRE' for v in ledger),
            'pool_releases':sum(v['operation']=='RELEASE' for v in ledger),'pairs':cf['stats']['candidate_pairs'] if cf else None,
            'conflicts':len(cf['events']) if cf else None,'unknown_pair_seconds':cf['stats']['unknown_pair_seconds'] if cf else None,
            'reasons':copy.deepcopy(value['reasons']),'complete_component_fingerprint':digest(value),
            'evidence_fingerprints':{key:digest(value.get(key)) for key in ('events','trajectories','resource_ledger','executed_reservations',
                'order_results','energy_balance','conflict_analysis','frozen_assignments','milestones')}}
    return data


def worker(input_path,output,mode,diagnostic_seconds=120):
    payload=json.loads(Path(input_path).read_text(encoding='utf8'))
    fingerprint=digest([payload[k] for k in ('plan','candidate','resource_model','limits')])
    gc.collect();objects_before=len(gc.get_objects());os_before=process_memory();metrics={};ledger=None
    tracing=mode in ('trace','diagnostic')
    if tracing:tracemalloc.start(1)
    py_before=tracemalloc.get_traced_memory()[0] if tracing else None
    start=time.perf_counter()
    if mode=='diagnostic':result=diagnostic(payload,diagnostic_seconds,metrics)
    elif mode=='ledger':
        with LedgerProbe() as ledger:
            result=p3.evaluate_fixed_plan(payload['plan'],payload['candidate'],payload['resource_model'],payload['limits'],measurements=metrics)
    else:result=p3.evaluate_fixed_plan(payload['plan'],payload['candidate'],payload['resource_model'],payload['limits'],measurements=metrics)
    elapsed=time.perf_counter()-start
    py_held,py_peak=tracemalloc.get_traced_memory() if tracing else (None,None)
    os_execution=process_memory();objects_held=len(gc.get_objects())
    allocation_top=[]
    if tracing:
        snapshot=tracemalloc.take_snapshot()
        allocation_top=[{'file_line':str(v.traceback),'bytes':v.size,'count':v.count} for v in snapshot.statistics('lineno')[:15]]
        del snapshot
    # Capture kernel peak and Python peak BEFORE evidence hashing/report work.
    summary=summarize(result);del result;gc.collect()
    py_released=tracemalloc.get_traced_memory()[0] if tracing else None
    if tracing:tracemalloc.stop()
    objects_released=len(gc.get_objects());os_released=process_memory()
    report={'mode':mode,'diagnostic_only':mode=='diagnostic','pid':os.getpid(),'python_executable':sys.executable,
        'python_version':sys.version,'input_fingerprint':fingerprint,
        'source_sha256':hashlib.sha256(Path(input_path).read_bytes()).hexdigest(),'elapsed_seconds':elapsed,
        'formal_limits':payload['limits'],'diagnostic_wall_seconds':diagnostic_seconds if mode=='diagnostic' else None,
        'metrics':metrics,'result':summary,'ledger_line_probe':ledger.results if ledger else None,
        'python_allocation_before_bytes':py_before,'python_allocation_held_bytes':py_held,
        'python_execution_peak_bytes':py_peak,'python_after_result_release_bytes':py_released,
        'os_before':os_before,'os_after_execution':os_execution,'os_after_result_release':os_released,
        'gc_objects_before':objects_before,'gc_objects_held':objects_held,'gc_objects_released':objects_released,
        'top_held_allocations':allocation_top,'measurement_scope':'Execution peak captured before snapshots, fingerprinting and report serialization',
        'limits_note':'Kernel peak is process-lifetime high-water including imports/input. Parent lifetime sampling also includes reporting.'}
    if fingerprint!=digest([payload[k] for k in ('plan','candidate','resource_model','limits')]):raise AssertionError('Input mutated')
    Path(output).write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8')
    # Parent gets one final kernel high-water query before acknowledging exit.
    sys.stdin.readline()


def run_owned_child(args,report_path,*,wall_seconds=65,memory_mib=512,poll_seconds=.02):
    """Only Popen-owned process handle is managed. No PID lookup/other service."""
    if not 0<wall_seconds<=180 or not 0<memory_mib<=512 or not .001<=poll_seconds<=.1:raise ValueError('Bounded child limits required')
    report_path=Path(report_path)
    if report_path.exists():raise FileExistsError(report_path)
    stdout_path=report_path.with_suffix('.stdout.txt');stderr_path=report_path.with_suffix('.stderr.txt')
    began=time.perf_counter();samples=[];stop=None;report_seen=False;last={}
    with stdout_path.open('x',encoding='utf8') as stdout,stderr_path.open('x',encoding='utf8') as stderr:
        # Windows venv python.exe can be a redirector with a different worker PID.
        # This stdlib-only worker uses the SAME base CPython directly, so the
        # monitored/killed handle belongs to the actual executing process.
        executable=getattr(sys,'_base_executable',sys.executable)
        proc=subprocess.Popen([executable,'-m','experiments.p3_memory_closeout',*args],stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,
            cwd=Path(__file__).resolve().parents[1],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            while proc.poll() is None:
                elapsed=time.perf_counter()-began
                last=process_memory(proc._handle) if os.name=='nt' else {'available':False}
                samples.append({'elapsed_seconds':elapsed,**last})
                if elapsed>wall_seconds:stop='EXTERNAL_WALL_LIMIT'
                if last.get('working_set_bytes',0)>memory_mib*1048576 or last.get('private_usage_bytes',0)>memory_mib*1048576:
                    stop='EXTERNAL_MEMORY_LIMIT'
                if stop:
                    proc.terminate();break
                if report_path.exists():
                    report_seen=True;proc.stdin.write(b'ack\n');proc.stdin.flush();break
                time.sleep(poll_seconds)
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:stop=stop or 'EXIT_TIMEOUT';proc.kill();proc.wait(timeout=5)
        finally:
            if proc.poll() is None:proc.kill();proc.wait(timeout=5)
            proc.stdin.close()
    record={'owned_pid':proc.pid,'python_executable':executable,'exit_code':proc.returncode,'external_stop_reason':stop,'report_seen':report_seen,
        'parent_wall_seconds':time.perf_counter()-began,'poll_seconds':poll_seconds,'hard_wall_seconds':wall_seconds,
        'hard_memory_mib':memory_mib,'samples':samples,'final_live_kernel_counters':last,
        'sampled_peak_working_set_bytes':max((s.get('working_set_bytes',0) for s in samples),default=0),
        'kernel_peak_working_set_bytes':max((s.get('peak_working_set_bytes',0) for s in samples),default=0),
        'limitations':'Sampling can miss current-RSS spikes; kernel PeakWorkingSetSize is a retained lifetime high-water. Sampled limit enforcement is not a Windows Job memory cap.'}
    report_path.with_suffix('.monitor.json').write_text(json.dumps(record,indent=2),encoding='utf8')
    return record


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--worker-input');parser.add_argument('--output');parser.add_argument('--mode',choices=['normal','trace','external','diagnostic','ledger'])
    parser.add_argument('--diagnostic-seconds',type=float,default=120);parser.add_argument('--test-pause',type=float)
    a=parser.parse_args()
    if a.test_pause is not None:
        if not 0<a.test_pause<=5:raise ValueError('Bounded owned-child test only')
        time.sleep(a.test_pause);return
    if not a.worker_input or not a.output or not a.mode:parser.error('Worker input/output/mode required')
    if Path(a.output).exists():raise FileExistsError(a.output)
    worker(a.worker_input,a.output,a.mode,a.diagnostic_seconds)


if __name__=='__main__':main()
