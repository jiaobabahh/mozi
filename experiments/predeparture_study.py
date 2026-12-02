"""Deterministic SYNTHETIC_TEST-only fixtures and an optional read-only real baseline."""
from dataclasses import replace,asdict
import argparse
import json
import time
import tracemalloc
import statistics
from pathlib import Path
from algorithms.predeparture_delay import study,DelayPolicy,TaskEvidence
from algorithms.trajectory_conflicts import Sample,Config
from experiments.conflict_quality import geographic

CONFIG=Config(0,0,10,5,5,200)


def scenario(name):
    paths={'A':((-100,0,100),(100,0,100)),'B':((0,-100,100),(0,100,100))}
    if name=='third_party':paths['C']=((-120,-8,100),(80,-8,100))
    if name=='two_groups':paths.update({'C':((900,0,100),(1100,0,100)),'D':((1000,-100,100),(1000,100,100))})
    if name=='twenty':paths.update({f'X{i:02}':((2000+i*100,0,100),(2000+i*100,200,100)) for i in range(18)})
    tracks={};tasks=[]
    for key,(a,b) in paths.items():
        times=list(range(0,41,5));depart=15 if name=='already_staggered' and key=='B' else 10;arrive=depart+20
        def pos(t):
            f=max(0,min(1,(t-depart)/20));return geographic(*(x+(y-x)*f for x,y in zip(a,b)))
        samples=[Sample(t,i+1,pos(t),'OFFLINE_PLAN','PLANNED',order_id='O-'+key,attempt_id='T-'+key) for i,t in enumerate(times)]
        tracks[key]=samples
        tasks.append(TaskEvidence(key,'flight-'+key,'O-'+key,'T-'+key,next(s.seq for s in samples if s.time==depart),next(s.seq for s in samples if s.time==arrive),
            'PAD-'+key,samples[0].position,tuple(s.seq for s in samples if s.time<=depart),60,can_delay=key in ('A','C') and name!='third_party' or key=='A'))
    policy=DelayPolicy();end=60
    if name=='third_party':policy=replace(policy,maximum_wait_s=2)
    if name=='max_wait':policy=replace(policy,maximum_wait_s=1)
    if name=='unreliable_pad':tasks[0]=replace(tasks[0],station_position=geographic(-90,0,100))
    if name=='gap':tracks['A'].pop(3)
    if name=='horizon':end=41
    if name=='dependency':tasks[0]=replace(tasks[0],dependent_task_ids=('next-flight',))
    if name=='fault':tracks['A'][3]=replace(tracks['A'][3],faulted=True,fault_id='fault')
    return tracks,tasks,policy,end


def run_suite(output):
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[]
    names=('crossing','already_staggered','third_party','max_wait','unreliable_pad','gap','horizon','dependency','two_groups','twenty','fault')
    for name in names:
        tr,tasks,policy,end=scenario(name);timings=[];result=None
        for _ in range(3):
            start=time.perf_counter();measured=study(tr,CONFIG,policy,tasks,start=0,end=end);timings.append(time.perf_counter()-start)
            if result is not None:assert result==measured
            result=measured
        tracemalloc.start();assert result==study(tr,CONFIG,policy,tasks,start=0,end=end);_,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
        (out/(name+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        (out/(name+'-input.json')).write_text(json.dumps({'tracks':{k:[asdict(s) for s in ps] for k,ps in tr.items()},'tasks':[asdict(t) for t in tasks],'policy':asdict(policy),'config':asdict(CONFIG),'start':0,'end':end,'source_kind':'SYNTHETIC_TEST'},ensure_ascii=False,indent=2),encoding='utf8')
        rows.append({'name':name,'source_kind':'SYNTHETIC_TEST','status':result['status'],'baseline_events':len(result['baseline_analysis']['events']),
            'candidate_events':len(result['candidate_analysis']['events']) if result['candidate_analysis'] else None,
            'wait_seconds':result.get('total_wait_seconds'),'candidates_evaluated':result['search_evaluated'],'wall_seconds':statistics.median(timings),'wall_measurements_seconds':timings,'python_peak_bytes':peak,'repeat_equal':True})
    (out/'measurements.json').write_text(json.dumps(rows,indent=2));print(json.dumps(rows,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args();run_suite(a.output)
