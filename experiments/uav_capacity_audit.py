"""Read-only product audit plus bounded, valid fleet diagnostics in new DBs.

Never constructs or runs an over-limit model. 17/20 are rejection checks,
not successful capacity runs. Existing services/databases are not mutated.
"""
import argparse
import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from fastapi import FastAPI
from pydantic import ValidationError
from backend import delivery_api,delivery_workbench
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument
from backend.delivery_store import DeliveryStore
from experiments.multi_uav_baseline import make_document
from experiments.performance_benchmark import audit,freeze
from experiments.snapshot_optimization import checksum,semantic
from experiments.verify_algorithm_research import database_snapshot

ROOT=Path(__file__).resolve().parents[1]


def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


async def post(app,body):
    """Exercise real FastAPI routing/validation without an optional HTTP client."""
    sent=[];delivered=False
    async def receive():
        nonlocal delivered
        if not delivered:
            delivered=True
            return {'type':'http.request','body':json.dumps(body).encode(),'more_body':False}
        await asyncio.Future()
    async def send(message):sent.append(message)
    scope={'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':'POST','scheme':'http',
        'path':'/api/delivery/scenarios','raw_path':b'/api/delivery/scenarios','query_string':b'',
        'headers':[(b'content-type',b'application/json')],'client':('127.0.0.1',1),'server':('audit',0),'root_path':''}
    await app(scope,receive,send)
    return next(m['status'] for m in sent if m['type']=='http.response.start'),json.loads(b''.join(m.get('body',b'') for m in sent if m['type']=='http.response.body'))


def boundaries(out):
    path=out/'boundary-verified.sqlite3'
    assert not path.exists(),path
    store=DeliveryStore(path);app=FastAPI();app.include_router(delivery_workbench.router)
    rows=[]
    try:
        with patch.object(delivery_api,'initialize_storage',return_value=store):
            for size in (16,17,20):
                row={'fleet':size}
                try:
                    generated=make_document(size,20,42)
                    row['scenario_generator']='ACCEPTED';row['generator_count']=len(generated['drones'])
                except ValidationError as error:
                    row['scenario_generator']='REJECTED';row['generator_errors']=error.errors(include_input=False,include_url=False)
                # Deliberately invalid *request*, submitted to normal validators.
                # Never construct a validated over-limit object or edit run.scene.
                raw=copy.deepcopy(make_document(16,20,42))
                raw['drones']=[{**raw['drones'][0],'id':f'D{i+1:02}'} for i in range(size)]
                try:
                    doc=ScenarioDocument.model_validate(raw)
                    row['model']='ACCEPTED';row['validated_ids']=[d.id for d in doc.drones]
                except ValidationError as error:
                    row['model']='REJECTED';row['model_errors']=error.errors(include_input=False,include_url=False)
                before=database_snapshot(path)
                status,response=asyncio.run(post(app,{'scenario':raw,'request_id':f'capacity-{size}'}))
                row['http_status']=status
                if size>16:
                    assert status==422 and row['model']=='REJECTED'
                    row['http_detail']=response['detail']
                    assert database_snapshot(path)==before
                    row['rejected_request_db_unchanged']=True
                    try:
                        DeliveryRun(114,22,scenario=raw)
                    except ValidationError as error:row['runtime']='REJECTED_BEFORE_SCENE_CREATION';row['runtime_errors']=error.errors(include_input=False,include_url=False)
                    else:raise AssertionError('Over-limit runtime unexpectedly accepted')
                    try:freeze(size,20,42,'recovery')
                    except ValidationError:row['validated_generator']='REJECTED'
                    else:raise AssertionError('Over-limit experiment unexpectedly accepted')
                    row['simulation_executed']=False
                else:
                    assert status==200 and row['model']=='ACCEPTED'
                    saved=store.workbench_get('scenario',response['id'])
                    assert len(saved['document']['drones'])==16
                    row['persisted_scenario_drone_count']=16
                rows.append(row)
    finally:store.close()
    save(out/'boundary-results.json',rows)


def correctness(out):
    results=[]
    for repeat in (0,1):
        clock=[0.0];spec=freeze(16,32,42,'dynamic');doc=spec['document']
        run=DeliveryRun(doc['center']['lon'],doc['center']['lat'],scenario=copy.deepcopy(doc),clock=lambda:clock[0],
            dispatch_mode='rolling',release_schedule=spec['release_schedule'],recovery_enabled=True)
        for name,at,drone in (('F-a',20,'D01'),('F-b',20,'D02'),('F-onboard',100,'D03')):
            run.schedule_fault(name,'DRONE_FAILURE',at,drone_id=drone)
        run.control('start',1);clock[0]=19;run.sync();run.control('pause')
        paused=checksum(semantic(run.to_record(),run.id));clock[0]=100;run.sync()
        assert checksum(semantic(run.to_record(),run.id))==paused
        run.control('resume',1)
        checked=0;max_parallel=0
        for step in range(1,481):
            clock[0]=100+step*30;run.sync();audit(run,32)
            snapshot=run._snapshot_current(False)
            assert len(snapshot['drones'])==len({d['id'] for d in snapshot['drones']})==16
            if run.state=='RUNNING':
                assert sum(snapshot['dispatch'][key] for key in ('available_drone_count','busy_drone_count','unavailable_drone_count'))==16
            checked+=1
            max_parallel=max(max_parallel,sum(d['phase'] in ('前往取货','配送中','返站中','取货中','交付中') for d in snapshot['drones']))
            if run.state=='STOPPED':break
        assert run.state=='STOPPED' and run.end_reason=='COMPLETED'
        terminal=checksum(semantic(run.to_record(),run.id));clock[0]+=1000;run.sync()
        assert checksum(semantic(run.to_record(),run.id))==terminal
        path=out/f'correctness-{repeat}.sqlite3';assert not path.exists();store=DeliveryStore(path)
        try:
            store.save(run);saved=store.get(run.id)
            restored=DeliveryRun.from_record(saved,clock=lambda:0)
            assert restored.metrics()==run.metrics()
            frame_ids=[]
            for (raw,) in store.db.execute('SELECT frame FROM delivery_run_frames ORDER BY seq'):
                frame=json.loads(raw);ids=[d['id'] for d in frame['drones']]
                assert len(ids)==len(set(ids))==16;frame_ids.append(ids)
            result={'repeat':repeat,'checked_snapshots':checked,'max_simultaneously_flying':max_parallel,'frame_count':len(frame_ids),
                'time':run.elapsed,'end_reason':run.end_reason,'metrics':run.metrics(),
                'business_fingerprint':checksum({'events':run.events,'orders':snapshot['orders'],'drones':snapshot['drones'],'recovery':run.recovery}),
                'pause_frozen':True,'terminal_frozen':True,'restored_metrics_equal':True,
                'same_time_fault_order':[e['fault_id'] for e in run.events if e['kind']=='FAULT_TRIGGERED' and e.get('time')==20]}
            # All three fault events must have stable identity; no injected task
            # transfer or change to any production selector is used here.
            assert len([f for f in run.faults if f['status']=='TRIGGERED'])==3
            assert result['same_time_fault_order']==['F-a','F-b']
            results.append(result)
        finally:store.close()
    assert results[0]['business_fingerprint']==results[1]['business_fingerprint']
    save(out/'correctness-results.json',results)


def parallel(out):
    results=[]
    for repeat in (0,1):
        clock=[0.0];doc=make_document(16,16,42)
        run=DeliveryRun(114,22,scenario=doc,clock=lambda:clock[0],dispatch_mode='rolling',recovery_enabled=True)
        run.control('start',1);snapshot=run._snapshot_current(False)
        assert len(snapshot['drones'])==len({d['id'] for d in snapshot['drones']})==16
        assert len({d['order_id'] for d in snapshot['drones']})==16
        assert all(d['phase']=='前往取货' for d in snapshot['drones'])
        for step in range(1,481):
            clock[0]=step*30;run.sync();audit(run,16)
            if run.state=='STOPPED':break
        assert run.end_reason=='COMPLETED' and run.metrics()['delivered']==16
        results.append({'repeat':repeat,'simultaneously_flying':16,'delivered':16,'end_time':run.elapsed,
            'business_fingerprint':checksum({'events':run.events,'snapshot':semantic(run._snapshot_current(False),run.id)})})
    assert results[0]['business_fingerprint']==results[1]['business_fingerprint']
    save(out/'parallel-results.json',results)


def measure(out):
    spec=out/'u16-o120-s42-input.json';assert spec.exists()
    results=[]
    for repeat in range(3):
        folder=out/f'u16-o120-r{repeat}';assert not folder.exists()
        command=[sys.executable,'-m','experiments.memory_benchmark','--input',str(spec),'--output',str(folder)]
        if repeat==2:command+=['--trace']
        env={**os.environ,'PYTHONPATH':str(ROOT)+os.pathsep+str(ROOT/'backend'),'PYTHONIOENCODING':'utf-8'}
        with (out/f'worker-{repeat}.log').open('w',encoding='utf8') as log:
            subprocess.run(command,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=700 if repeat==2 else 240)
        row=json.loads((folder/'result.json').read_text(encoding='utf8'));results.append(row)
        print('MEASURED',repeat,row['runtime']['wall_seconds'],row['frame_count'],flush=True)
    for row in results[1:]:
        for field in ('business_sha256','checkpoint_sha256','frame_sha256','frame_count','archive_logical_bytes'):
            assert row[field]==results[0][field],field
    save(out/'measurement-results.json',results)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--mode',choices=('boundary','correctness','parallel','measure'),required=True)
    args=parser.parse_args();out=Path(args.output).resolve();assert out.is_dir()
    {'boundary':boundaries,'correctness':correctness,'parallel':parallel,'measure':measure}[args.mode](out)
