"""Owned history projections and atomic borrowed-view persistence contracts."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch

from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
from backend.delivery_recording import ORDER_STATE_KEYS, ROLLING_ORDER_KEYS, RECOVERY_ORDER_KEYS
from experiments.multi_uav_baseline import make_document
from experiments.verify_algorithm_research import database_snapshot


def recorded_fields(run, snapshot):
    keys=ORDER_STATE_KEYS+(ROLLING_ORDER_KEYS if run.rolling is not None else ())+(RECOVERY_ORDER_KEYS if run.recovery is not None else ())
    return {'orders':[{k:o.get(k) for k in keys} for o in snapshot['orders']],
            'drones':snapshot['drones'],'metrics':snapshot['metrics'],
            **({'dispatch':snapshot['dispatch']} if run.rolling is not None else {})}


class SnapshotOptimizationTests(unittest.TestCase):
    def make(self, recovery=True, method='shortest'):
        clock=[0.0]
        run=DeliveryRun(114,22,scenario=make_document(3,6),clock=lambda:clock[0],method=method,
                        dispatch_mode='rolling' if recovery else 'reserved',recovery_enabled=recovery)
        return run,clock

    def test_light_projection_equals_full_snapshot_at_all_recovery_boundaries(self):
        for method in ('shortest','nearest','distance_eta'):
            run,clock=self.make(method=method)
            run.schedule_fault('before','DRONE_FAILURE',20,drone_id='D01')
            run.schedule_fault('onboard','DRONE_FAILURE',150,drone_id='D02')
            run.control('start',1)
            for at in (0,5,20,50,100,130,150,180,460,920,12000):
                clock[0]=at;run.sync()
                full=recorded_fields(run,run._snapshot_current(False))
                light=recorded_fields(run,run._snapshot_current(False,for_recording=True))
                self.assertEqual(full,light,(method,at))

    def test_full_projection_reference_has_identical_frames_signatures_and_events(self):
        for recovery in (False,True):
            actual,clock=self.make(recovery)
            reference,ref_clock=self.make(recovery)
            original=reference._snapshot_current
            with patch.object(reference,'_snapshot_current',side_effect=lambda include_plan=True,**kw:original(include_plan)):
                for run in (actual,reference):
                    run.schedule_fault('failure','DRONE_FAILURE',20,drone_id='D01')
                    run.control('start',1)
                for at in (5,20,50,100,460,920,12000):
                    clock[0]=ref_clock[0]=at;actual.sync();reference.sync()
                    self.assertEqual(actual.recording.checkpoint(),reference.recording.checkpoint())
                    self.assertEqual(actual.events,reference.events)

    def test_projection_excludes_ui_only_large_payloads(self):
        run,clock=self.make();run.control('start',1)
        light=run._snapshot_current(False,for_recording=True)
        full=run._snapshot_current(False)
        for field in ('events','zones','faults','input_events','plan'):
            self.assertNotIn(field,light)
        self.assertIn('candidates',full['orders'][0])
        self.assertNotIn('candidates',light['orders'][0])
        self.assertNotIn('explanation',light['orders'][0])

    def test_old_frames_cannot_be_changed_by_runtime_or_public_snapshot_mutation(self):
        run,clock=self.make();run.schedule_fault('failure','DRONE_FAILURE',20,drone_id='D01')
        run.control('start',1);clock[0]=20;run.sync()
        frames=copy.deepcopy(run.recording.data['pending'])
        public=run._snapshot_current(False)
        public['drones'][0]['position']['lon']=999
        public['orders'][0]['cargo']['state']='UNKNOWN'
        public['orders'][0]['attempts'][0]['status']='CHANGED'
        run.recovery['attempts'][0]['job']['timeline'][0]['lon']=888
        run.emergencies['D01']['position']['lon']=777
        run.orders[0]['cargo']['pickup_local'][0]=666
        self.assertEqual(run.recording.data['pending'],frames)

    def test_public_record_and_recording_checkpoint_stay_deeply_detached(self):
        run,clock=self.make();run.control('start',1);clock[0]=5;run.sync()
        before=run.to_record();record=run.to_record();checkpoint=run.recording.checkpoint()
        record['jobs'][0]['timeline'][0]['lon']=999
        record['events'][0]['message']='changed'
        record['rolling']['inputs'][0]['pickup'][0]=999
        record['recovery']['attempts'][0]['job']['timeline'][0]['lon']=999
        checkpoint['pending'][0]['drones'][0]['position']['alt']=999
        self.assertEqual(run.to_record(),before)

    def test_storage_view_encodes_exact_public_checkpoint_without_public_copy(self):
        run,clock=self.make();run.control('start',1);clock[0]=25;run.sync()
        expected=run.to_record()
        with tempfile.TemporaryDirectory() as temp:
            store=DeliveryStore(Path(temp)/'state.sqlite3')
            try:
                with patch.object(run,'to_record',side_effect=AssertionError('Redundant public copy')):
                    store.save(run)
                record=store.get(run.id)
                expected['recording']['pending']=[]
                for key,value in expected.items():
                    if key!='saved_at':self.assertEqual(record[key],json.loads(json.dumps(value)),key)
                self.assertEqual(record['schema_version'],1)
            finally:store.close()

    def test_serialization_failure_keeps_database_pending_frames_and_ack_unchanged(self):
        run,clock=self.make();run.control('start',1)
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'state.sqlite3';store=DeliveryStore(path)
            try:
                store.save(run);clock[0]=15;run.sync()
                before=database_snapshot(path);pending=copy.deepcopy(run.recording.data['pending']);ack=run.saved_at
                city=run.city_name;run.city_name=float('nan')
                with self.assertRaises(ValueError):store.save(run)
                self.assertEqual(database_snapshot(path),before)
                self.assertEqual(run.recording.data['pending'],pending)
                self.assertEqual(run.saved_at,ack)
                run.city_name=city;store.save(run)
                self.assertFalse(run.recording.data['pending'])
            finally:store.close()

    def test_transaction_failure_rolls_back_all_rows_then_retry_commits_once(self):
        run,clock=self.make();run.control('start',1)
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'state.sqlite3';store=DeliveryStore(path)
            try:
                store.save(run,'existing',{});clock[0]=15;run.sync()
                before=database_snapshot(path);pending=copy.deepcopy(run.recording.data['pending']);ack=run.saved_at
                with self.assertRaises(sqlite3.IntegrityError):store.save(run,'existing',{})
                self.assertEqual(database_snapshot(path),before)
                self.assertEqual(run.recording.data['pending'],pending)
                self.assertEqual(run.saved_at,ack)
                store.save(run);count=store.history_detail(run.id)['recording']['frame_count']
                store.save(run)
                self.assertEqual(store.history_detail(run.id)['recording']['frame_count'],count)
                self.assertEqual(store.get(run.id)['events'],run.events)
            finally:store.close()

    def test_encoding_holds_run_lock_against_concurrent_state_changes(self):
        run,clock=self.make();entered,release=Event(),Event();errors=[]
        original=json.dumps
        def encode(value,*args,**kwargs):
            if isinstance(value,dict) and 'algorithm_version' in value:
                entered.set()
                if not release.wait(3):raise RuntimeError('Test barrier expired')
            return original(value,*args,**kwargs)
        with tempfile.TemporaryDirectory() as temp:
            store=DeliveryStore(Path(temp)/'state.sqlite3')
            def save():
                try:store.save(run)
                except Exception as error:errors.append(error)
            try:
                with patch('backend.delivery_store.json.dumps',side_effect=encode):
                    thread=Thread(target=save);thread.start()
                    try:
                        self.assertTrue(entered.wait(3))
                        acquired=run.lock.acquire(blocking=False)
                        if acquired:run.lock.release()
                        self.assertFalse(acquired)
                    finally:release.set();thread.join(3)
                self.assertFalse(errors)
                self.assertFalse(thread.is_alive())
            finally:release.set();store.close()

    def test_comparison_normalizes_real_time_but_not_business_time_or_position(self):
        from experiments.snapshot_optimization import semantic,checksum
        a={'id':'aaa','created_at':'2026-10-25T00:00:00+00:00','saved_at_utc':'2026-10-25T00:00:00+00:00',
           'orders':[{'id':'O1','created_at':12,'ended_at':50,'alt':120}]}
        b=copy.deepcopy(a);b.update(id='bbb',created_at='2026-10-25T01:00:00+00:00',saved_at_utc='2026-10-25T01:00:00+00:00')
        self.assertEqual(semantic(a,'aaa'),semantic(b,'bbb'))
        for key in ('created_at','ended_at','alt'):
            modified=copy.deepcopy(b);modified['orders'][0][key]+=1
            self.assertNotEqual(checksum(semantic(a,'aaa')),checksum(semantic(modified,'bbb')))

    def test_sql_probe_counts_only_native_calls_in_active_measurement_window(self):
        from experiments.snapshot_optimization import Measurements,SQLProbe
        connection=sqlite3.connect(':memory:');connection.execute('CREATE TABLE test (id INTEGER)')
        measure=Measurements();probe=SQLProbe(connection,measure);measure.active=True
        try:
            with probe:
                probe.execute('INSERT INTO test VALUES (?)',(1,))
                probe.executemany('INSERT INTO test VALUES (?)',[(2,),(3,)])
            self.assertEqual({k:v['calls'] for k,v in measure.values.items()},
                             {'sqlite_execute':1,'sqlite_executemany':1,'sqlite_transaction_exit':1})
            measure.active=False
            self.assertEqual(probe.execute('SELECT COUNT(*) FROM test').fetchone()[0],3)
            self.assertEqual(measure.values['sqlite_execute']['calls'],1)
        finally:connection.close()

    def test_pair_comparator_rejects_changed_history_frames(self):
        from experiments.snapshot_optimization import compare
        result={'wall_seconds':1,'cpu_seconds':1,'os_peak_working_set_bytes':1,'history_logical_bytes':1,
            'history_frame_count':1,'steps_per_wall_second':1,'sim_seconds_per_wall_second':1,
            'business_fingerprint':'same','all_frames_semantic_sha256':'before','input_fingerprint':'same',
            'checkpoint_semantic_sha256':'same','component_measurements':{}}
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);index=[]
            for variant in ('baseline','optimized'):
                path=root/variant;path.mkdir()
                data=copy.deepcopy(result)
                if variant=='optimized':data['all_frames_semantic_sha256']='changed'
                (path/'result.json').write_text(json.dumps(data))
                index.append({'name':variant,'fleet':5,'orders':20,'seed':42,'repeat':0,'variant':variant,'profile':False})
            (root/'run-index.json').write_text(json.dumps(index))
            with self.assertRaises(AssertionError):compare(root)


if __name__=='__main__':unittest.main()
