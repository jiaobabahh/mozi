"""Bounded, fresh-process three-size measurement using existing detector workers."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch
from algorithms.trajectory_conflicts import Sample
from experiments.trajectory_conflict_input import Archive
from experiments.benchmark_trajectory_conflicts import worker
from experiments.conflict_quality import geographic,quality

DB='logs/stage3-0-5-2-20261028-01/browser.sqlite3'
RUN='5926580e52e04d8ab95127dc653a6022'

def synthetic(fleet):
    end=60 if fleet==2 else 600
    tracks={f'D{i:02}':[Sample(t,j+1,geographic((i%3)*8+t*(1 if i%2 else -1),i*12,100+(i%2)*3),
        'FLY','RUNNING',order_id=f'O{i}',attempt_id=f'A{i}') for j,t in enumerate(range(0,end+1,5))] for i in range(fleet)}
    return Archive(tracks,(),(0,0),0.0,float(end),{'source_status':'complete'})

def main():
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);p.add_argument('--worker',action='store_true')
    p.add_argument('--fleet',type=int,choices=(2,10,20));p.add_argument('--mode',choices=('reference','pruned'));p.add_argument('--trace',action='store_true');a=p.parse_args()
    if a.worker:
        args=SimpleNamespace(database=DB,run_id=RUN,horizontal_m=100 if a.fleet==20 else 10,vertical_m=30 if a.fleet==20 else 5,
            max_gap_s=7.5,max_speed_mps=1000,mode=a.mode,trace=a.trace)
        if a.fleet==20:row=worker(args)
        else:
            with patch('experiments.benchmark_trajectory_conflicts.load_archive',return_value=synthetic(a.fleet)):row=worker(args)
        row.update(fleet=a.fleet);print(json.dumps(row));return
    out=Path(a.output);out.mkdir(exist_ok=False,parents=True)
    (out/'quality.json').write_text(json.dumps(quality(),ensure_ascii=False,indent=2),encoding='utf8')
    rows=[]
    for fleet in (2,10,20):
        if fleet!=20:
            arc=synthetic(fleet);(out/f'synthetic-{fleet}.json').write_text(json.dumps({k:[asdict(s) for s in v] for k,v in arc.tracks.items()}))
        for repeat in range(4):
            for mode in (('reference','pruned') if repeat%2==0 else ('pruned','reference')):
                cmd=[sys.executable,'-m','experiments.evaluate_conflicts','--worker','--output',str(out),'--fleet',str(fleet),'--mode',mode]+(['--trace'] if repeat==3 else [])
                run=subprocess.run(cmd,capture_output=True,text=True,encoding='utf8',check=True,timeout=240)
                row=json.loads(run.stdout);row['repeat']=repeat;rows.append(row)
                (out/f'{fleet}-{mode}-{repeat}.json').write_text(json.dumps(row,indent=2))
                print(json.dumps({'fleet':fleet,'mode':mode,'trace':repeat==3,'seconds':row['core_wall_seconds']}),flush=True)
        assert len({r['semantic_sha256'] for r in rows if r['fleet']==fleet})==1
    (out/'measurements.json').write_text(json.dumps(rows,indent=2))

if __name__=='__main__':main()
