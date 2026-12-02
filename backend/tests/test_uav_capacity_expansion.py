"""20-UAV protocol, mutual exclusion, recovery and legacy checkpoint contracts."""
import asyncio
import copy
import json
from pathlib import Path
import re
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from pydantic import ValidationError
from backend import delivery_api as api, delivery_workbench as workbench
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument, MAX_DELIVERY_DRONES
from backend.delivery_store import DeliveryStore
from experiments.multi_uav_baseline import make_document
from experiments.performance_benchmark import freeze, audit
from experiments.snapshot_optimization import semantic
from experiments.uav_capacity_audit import post
from experiments.verify_algorithm_research import database_snapshot


class CapacityExpansionTests(unittest.TestCase):
    def finish(self,run,clock,count):
        for step in range(1,481):
            clock[0]=step*30;run.sync();audit(run,count)
            if run.state=='STOPPED':break
        self.assertEqual((run.state,run.end_reason),('STOPPED','COMPLETED'))
        return run._snapshot_current(False)

    def test_model_accepts_16_through_20_rejects_21_and_contract_matches_ui(self):
        for count in range(16,21):self.assertEqual(len(make_document(count,1)['drones']),count)
        raw=make_document(20,1);raw['drones'].append({**raw['drones'][0],'id':'D21'})
        with self.assertRaises(ValidationError):ScenarioDocument.model_validate(raw)
        self.assertEqual(ScenarioDocument.model_json_schema()['properties']['drones']['maxItems'],20)
        text=(Path(__file__).resolve().parents[2]/'frontend/src/services/scenarioWorkbench.ts').read_text(encoding='utf8')
        self.assertEqual(int(re.search(r'export const MAX_DELIVERY_DRONES = (\d+)',text)[1]),MAX_DELIVERY_DRONES)

    def test_http_boundary_and_exact_checkpoint_import_reject_21_without_writes(self):
        app=FastAPI();app.include_router(workbench.router);app.include_router(api.router)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'boundary.sqlite3';store=DeliveryStore(path)
            try:
                with patch.object(api,'initialize_storage',return_value=store),patch.dict(api.runs,{},clear=True),patch.dict(api.creation_keys,{},clear=True):
                    for size in (16,17,20):
                        status,saved=asyncio.run(post(app,{'scenario':make_document(size,1),'request_id':f'capacity-{size}'}))
                        self.assertEqual(status,200)
                        self.assertEqual(len(saved['document']['drones']),size)
                    raw=make_document(20,1);raw['drones'].append({**raw['drones'][0],'id':'D21'})
                    before=database_snapshot(path)
                    status,error=asyncio.run(post(app,{'scenario':raw,'request_id':'capacity-21'}))
                    self.assertEqual(status,422);self.assertIn('20',error['detail'])
                    self.assertEqual(database_snapshot(path),before)
                    run=DeliveryRun(114,22,scenario=make_document(20,0))
                    record=run.to_record();record['scene']['drones'].append({**record['scene']['drones'][0],'id':'D21'})
                    with self.assertRaisesRegex(ValueError,'20'):DeliveryRun.from_record(record)
            finally:store.close()

    def test_checkpoint_rejects_duplicate_ids_without_changing_valid_legacy_record(self):
        run=DeliveryRun(114,22,scenario=make_document(16,0),clock=lambda:0)
        record=run.to_record();restored=DeliveryRun.from_record(record,clock=lambda:0)
        self.assertEqual(semantic(restored.to_record(),run.id),semantic(record,run.id))
        record['scene']['drones'][1]['id']=record['scene']['drones'][0]['id']
        with self.assertRaisesRegex(ValueError,'重复'):DeliveryRun.from_record(record)

    def test_twenty_parallel_distinct_orders_all_policies_complete_once(self):
        for method in ('shortest','nearest','distance_eta'):
            clock=[0.0];run=DeliveryRun(114,22,scenario=make_document(20,20),method=method,
                clock=lambda:clock[0],dispatch_mode='rolling',recovery_enabled=True)
            run.control('start',1);snapshot=run._snapshot_current(False)
            self.assertEqual(len({d['id'] for d in snapshot['drones']}),20)
            self.assertEqual(len({d['order_id'] for d in snapshot['drones']}),20)
            self.assertTrue(all(d['phase']=='前往取货' for d in snapshot['drones']))
            self.assertEqual(self.finish(run,clock,20)['metrics']['delivered'],20)

    def test_twenty_pause_fault_recovery_ownership_history_and_restart(self):
        spec=freeze(20,40,42,'recovery');clock=[0.0]
        run=DeliveryRun(114,22,scenario=spec['document'],clock=lambda:clock[0],dispatch_mode='rolling',
            release_schedule=spec['release_schedule'],recovery_enabled=True)
        for f in spec['fault_plan']:run.schedule_fault(f['id'],f['kind'],f['at'],drone_id=f['drone_id'])
        run.control('start',1);clock[0]=10;run.sync();run.control('pause')
        frozen=run.to_record();clock[0]=11;run.sync();self.assertEqual(run.to_record(),frozen)
        run.control('resume',1)
        final=self.finish(run,clock,40)
        self.assertEqual((final['metrics']['delivered'],final['metrics']['failed'],final['metrics']['recovered_delivered_count']),(39,1,1))
        carried=[d for d in run.recovery['decisions'] if d['cargo']['state']=='ON_DRONE']
        self.assertTrue(carried);self.assertTrue(all(not d['eligible'] for d in carried))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'history.sqlite3';store=DeliveryStore(path)
            try:
                store.save(run)
                for (payload,) in store.db.execute('SELECT frame FROM delivery_run_frames'):
                    self.assertEqual(len({d['id'] for d in json.loads(payload)['drones']}),20)
            finally:store.close()
            store=DeliveryStore(path)
            try:
                restored=DeliveryRun.from_record(store.get(run.id),clock=lambda:0)
                self.assertEqual(restored.metrics(),run.metrics())
                clock[0]+=1000;run.sync();self.assertEqual(run.elapsed,final['time'])
            finally:store.close()

    def test_unknown_cargo_is_not_reassigned_with_twenty_available_devices(self):
        clock=[0.0];run=DeliveryRun(114,22,scenario=make_document(20,1),clock=lambda:clock[0],dispatch_mode='rolling',recovery_enabled=True)
        run.schedule_fault('unknown','DRONE_FAILURE',20,drone_id='D01');run.control('start',1)
        run.orders[0]['cargo']['state']='UNKNOWN'
        final=self.finish(run,clock,1)
        self.assertEqual(final['metrics']['failed'],1);self.assertEqual(len(run.recovery['attempts']),1)

    def test_fresh_backend_process_recovers_twenty_running_devices_as_paused(self):
        run=DeliveryRun(114,22,scenario=make_document(20,20),clock=lambda:0,dispatch_mode='rolling',recovery_enabled=True)
        run.control('start',1)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'restart.sqlite3';store=DeliveryStore(path)
            try:store.save(run)
            finally:store.close()
            code="""import json,sys
from backend import delivery_api as api
api.initialize_storage(sys.argv[1])
run=next(iter(api.runs.values()))
s=run._snapshot_current(False)
print(json.dumps({'state':run.state,'time':run.elapsed,'ids':[d['id'] for d in s['drones']],'orders':[o['id'] for o in s['orders']],'metrics':run.metrics()}))
api.close_storage()
"""
            result=subprocess.run([sys.executable,'-c',code,str(path)],cwd=Path(__file__).resolve().parents[2],
                env={**os.environ,'PYTHONIOENCODING':'utf-8'},capture_output=True,text=True,encoding='utf8',
                timeout=15,check=True,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            restored=json.loads(result.stdout)
            self.assertEqual(restored['state'],'PAUSED');self.assertEqual(restored['time'],0)
            self.assertEqual(len(set(restored['ids'])),20);self.assertEqual(len(set(restored['orders'])),20)
            self.assertEqual(restored['metrics'],run.metrics())

    def test_twenty_devices_share_sixteen_charging_slots_without_raising_slot_limit(self):
        doc=make_document(20,20);doc['stations'][0]['charging_slots']=16
        for drone in doc['drones']:drone['battery_percent']=20
        clock=[0.0];run=DeliveryRun(114,22,scenario=doc,clock=lambda:clock[0],dispatch_mode='rolling',recovery_enabled=True)
        run.control('start',1);first=run._snapshot_current(False)['stations'][0]
        self.assertEqual((first['charging_count'],first['waiting_count']),(16,4))
        for step in range(1,481):
            clock[0]=step*30;run.sync();audit(run,20)
            self.assertLessEqual(run._snapshot_current(False)['stations'][0]['charging_count'],16)
            if run.state=='STOPPED':break
        self.assertEqual(run.metrics()['delivered'],20)


if __name__=='__main__':unittest.main()
