"""Bounded isolated HTTP/lifespan integration; never control service 8002/8001."""
import argparse
import csv
import io
import json
import os
from pathlib import Path
import socket
from threading import Thread
import time
import urllib.request
import zipfile


def run(output):
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=False)
    database=output/'integration.sqlite3'
    os.environ['MOZI_DELIVERY_DB']=str(database)
    os.environ['MOZI_PX4_ENABLED']='0'
    import uvicorn
    from backend.main import app
    from backend.build_info import capture_build_info
    from experiments.performance_benchmark import freeze,write_json
    from experiments.verify_algorithm_research import database_snapshot

    server=thread=None;base=None;ports=[]
    def start():
        nonlocal server,thread,base
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(32)
        port=listener.getsockname()[1];ports.append(port);base=f'http://127.0.0.1:{port}'
        server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='error'))
        thread=Thread(target=lambda:server.run(sockets=[listener]),daemon=True);thread.start()
        for _ in range(100):
            if server.started:return
            time.sleep(.05)
        raise RuntimeError('Isolated server did not start')
    def stop():
        if server is not None:
            server.should_exit=True;thread.join(10)
            assert not thread.is_alive(),'Isolated server failed graceful shutdown'
    def request(path,data=None,raw=False):
        req=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,
            headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=10) as response:
            payload=response.read()
            return (dict(response.headers),payload) if raw else json.loads(payload)
    try:
        start()
        build=request('/api/build')['runtime_source_sha256']
        assert build==capture_build_info()['runtime_source_sha256']
        spec=freeze(5,6,42,'recovery')
        saved=request('/api/delivery/scenarios',{'scenario':spec['document'],'request_id':'stage3041-scene'})
        creation={'scenario_id':saved['id'],'order_count':0,'request_id':'stage3041-run','dispatch_mode':'rolling',
            'recovery_enabled':True,'strategy':'shortest','release_schedule':spec['release_schedule']}
        ready=request('/api/delivery/runs',creation);path='/api/delivery/runs/'+ready['id']
        for f in spec['fault_plan']:request(path+'/faults',f)
        request(path+'/control',{'action':'start','speed':120})
        for _ in range(60):
            s=request(path)
            if s['time']>=25:break
            time.sleep(.02)
        paused=request(path+'/control',{'action':'pause'})
        assert paused['state']=='PAUSED'
        time.sleep(.2);same=request(path)
        for key in ('time','drones','orders','metrics','faults'):assert same[key]==paused[key]
        paused_db=database_snapshot(database)
        stop();start()
        # Exercise the same optimized app's real shutdown/startup and registry
        # clear/reload, not a new algorithm run. Full regressions also test cold
        # abrupt process restart separately.
        assert database_snapshot(database)==paused_db
        restored=request(path)
        for key in ('id','state','time','drones','orders','metrics','faults'):assert restored[key]==paused[key]
        assert request('/api/delivery/runs',creation)['id']==ready['id']
        request(path+'/control',{'action':'resume','speed':120})
        for _ in range(200):
            terminal=request(path)
            if terminal['state']=='STOPPED':break
            time.sleep(.1)
        assert terminal['end_reason']=='COMPLETED'
        assert (terminal['metrics']['delivered'],terminal['metrics']['failed'],terminal['metrics']['recovered_delivered_count'])==(5,1,1)
        original=database_snapshot(database)
        detail=request('/api/delivery/history/'+ready['id'])
        headers,export_json=request('/api/delivery/history/'+ready['id']+'/export?format=json',raw=True)
        zip_headers,export_zip=request('/api/delivery/history/'+ready['id']+'/export?format=zip',raw=True)
        document=json.loads(export_json);counts={}
        assert document['experiment']['run_id']==ready['id']
        with zipfile.ZipFile(io.BytesIO(export_zip)) as archive:
            assert archive.testzip() is None and archive.read('experiment.json')==export_json
            for name in archive.namelist():
                if name.endswith('.csv'):
                    rows=list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
                    assert all(row['run_id']==ready['id'] for row in rows);counts[name]=len(rows)
        time.sleep(.2);final=request(path)
        assert final['time']==terminal['time'] and final['drones']==terminal['drones']
        assert database_snapshot(database)==original
        (output/'export.json').write_bytes(export_json);(output/'export.zip').write_bytes(export_zip)
        write_json(output/'result.json',{'source_fingerprint':build,'ports':ports,'database':str(database),
            'run_id':ready['id'],'paused_and_restored_exactly':True,'idempotent_create_after_restart':True,
            'final_metrics':terminal['metrics'],'terminal_clock_frozen':True,'history_read_export_no_mutation':True,
            'json_zip_json_bytes_equal':True,'csv_rows':counts,'recording':detail['recording'],
            'scope':'Isolated actual HTTP plus two ASGI lifespans; not port 8002 and not a browser download test.'})
        print(json.dumps({'isolated_http':'PASS','ports':ports,'delivered':5,'failed':1,'recovered':1}),flush=True)
    finally:stop()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',required=True)
    run(parser.parse_args().output)
