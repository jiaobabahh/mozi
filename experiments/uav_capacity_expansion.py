"""Bounded 16/17/20 capacity runs and API fixtures, using fresh output DBs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request

from experiments.performance_benchmark import freeze

ROOT=Path(__file__).resolve().parents[1]


def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


def measure(out):
    rows=[]
    for fleet,orders in ((16,120),(17,40),(20,120)):
        input_file=out/f'input-u{fleet}-o{orders}.json';spec=freeze(fleet,orders,42,'recovery');save(input_file,spec)
        for repeat in (0,1):
            name=f'u{fleet}-o{orders}-r{repeat}';folder=out/name
            assert not folder.exists()
            with (out/(name+'.log')).open('w',encoding='utf8') as log:
                subprocess.run([sys.executable,'-m','experiments.memory_benchmark','--input',str(input_file),'--output',str(folder)],cwd=ROOT,
                    env={**os.environ,'PYTHONPATH':str(ROOT)+os.pathsep+str(ROOT/'backend'),'PYTHONIOENCODING':'utf-8'},
                    stdout=log,stderr=subprocess.STDOUT,timeout=240,check=True)
            result=json.loads((folder/'result.json').read_text(encoding='utf8'))
            rows.append({'fleet':fleet,'orders':orders,'repeat':repeat,'name':name,'result':result})
            save(out/'measurements.json',rows)
            print(name,round(result['runtime']['wall_seconds'],3),result['frame_count'],flush=True)
        a,b=rows[-2:]
        for key in ('business_sha256','checkpoint_sha256','frame_sha256','archive_logical_bytes'):
            assert a['result'][key]==b['result'][key],key


def fixtures(out,base):
    def request(path,body=None):
        req=urllib.request.Request(base+'/api/delivery'+path,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=30) as r:return json.load(r)
    result={}
    for fleet in (16,20):
        spec=freeze(fleet,40,42,'normal')
        spec['fault_plan']=[{'id':'F-pre','kind':'DRONE_FAILURE','at':20,'drone_id':'D01'},
                            {'id':'F-onboard','kind':'DRONE_FAILURE','at':100,'drone_id':'D02'}]
        scene=request('/scenarios',{'scenario':spec['document'],'request_id':f'capacity3046-scene-{fleet}'})
        run=request('/runs',{'scenario_id':scene['id'],'order_count':0,'request_id':f'capacity3046-run-{fleet}',
            'dispatch_mode':'rolling','recovery_enabled':True,'strategy':'shortest','release_schedule':spec['release_schedule']})
        for fault in spec['fault_plan']:request(f'/runs/{run["id"]}/faults',fault)
        result[str(fleet)]={'id':run['id'],'scenario_id':scene['id'],'spec':spec,'ready':request('/runs/'+run['id'])}
    save(out/'live-fixtures.json',result);print({k:v['id'] for k,v in result.items()},flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--mode',choices=('measure','fixtures'),required=True)
    parser.add_argument('--base',default='http://127.0.0.1:8005');args=parser.parse_args()
    out=Path(args.output).resolve();assert out.is_dir()
    measure(out) if args.mode=='measure' else fixtures(out,args.base)
