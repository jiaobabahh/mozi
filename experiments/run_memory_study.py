"""Sequential, resource-bounded workers over explicitly frozen source trees.

Run from the real workspace. Each worker gets a new database/output directory;
an existing result is never overwritten. Technical repeats are not new seeds.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


def run(out):
    manifest=json.loads((out/'source-before-manifest.json').read_text())
    changed=[name for name,sha in manifest.items() if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=sha]
    assert changed==['backend/delivery_store.py'],changed
    target=out/'source'/'after'
    for name in manifest:
        dest=target/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/name,dest)
    write(out/'source-after-manifest.json',{name:hashlib.sha256((target/name).read_bytes()).hexdigest() for name in manifest})
    shutil.copy2(ROOT/'experiments/memory_benchmark.py',target/'experiments/memory_benchmark.py')
    # Baseline workers called this same harness by absolute path; freeze that
    # separately from the already-frozen product manifest for module invocation.
    common=out/'source/before/experiments/memory_benchmark.py'
    if not common.exists():shutil.copy2(ROOT/'experiments/memory_benchmark.py',common)
    assert (target/'experiments/memory_benchmark.py').read_bytes()==(out/'source/before/experiments/memory_benchmark.py').read_bytes()
    index=[]
    # Extra before controls follow each large clean after repeat to expose drift.
    schedule=[('after',f,n,r,r==2) for f,n in ((5,20),(10,60),(16,120)) for r in range(3)]
    for r in (0,1):
        pos=schedule.index(('after',16,120,r,False))+1
        schedule.insert(pos,('before',16,120,r+3,False))
    for variant,fleet,count,repeat,trace in schedule:
        name=f'{variant}-u{fleet}-o{count}-r{repeat}';folder=out/name
        row={'name':name,'variant':variant,'fleet':fleet,'orders':count,'repeat':repeat,'trace':trace}
        if not (folder/'result.json').exists():
            source=out/'source'/variant
            env={**os.environ,'PYTHONPATH':str(source)+os.pathsep+str(source/'backend'),'PYTHONIOENCODING':'utf-8'}
            command=[sys.executable,'-m','experiments.memory_benchmark','--input',str(out/f'u{fleet}-o{count}-s42-input.json'),'--output',str(folder)]
            if trace:command+=['--trace']
            print('RUN',name,flush=True)
            with (out/(name+'.log')).open('w',encoding='utf8') as log:
                subprocess.run(command,cwd=source,env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=700 if trace else 240)
        index.append(row);write(out/'after-index.json',index)
        print('DONE',name,flush=True)


def controls(out):
    """Adjacent small/medium controls: do not attribute machine drift to code."""
    index=[]
    for f,n in ((5,20),(10,60)):
        for repeat in (3,4):
            for variant in ('before','after'):
                name=f'{variant}-u{f}-o{n}-r{repeat}';folder=out/name;source=out/'source'/variant
                if not (folder/'result.json').exists():
                    env={**os.environ,'PYTHONPATH':str(source)+os.pathsep+str(source/'backend'),'PYTHONIOENCODING':'utf-8'}
                    with (out/(name+'.log')).open('w',encoding='utf8') as log:
                        subprocess.run([sys.executable,'-m','experiments.memory_benchmark','--input',str(out/f'u{f}-o{n}-s42-input.json'),'--output',str(folder)],
                            cwd=source,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=240,check=True)
                index.append({'name':name,'variant':variant,'fleet':f,'orders':n,'repeat':repeat,'trace':False})
                write(out/'controls-index.json',index);print('CONTROL',name,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--controls',action='store_true')
    args=parser.parse_args();(controls if args.controls else run)(Path(args.output).resolve())
