"""Storage policy changes must preserve checkpoints, rollback and Unicode data."""
import copy
import ctypes
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
from experiments.multi_uav_baseline import make_document
from experiments.snapshot_optimization import semantic
from experiments.verify_algorithm_research import database_snapshot


class MemoryOptimizationTests(unittest.TestCase):
    def test_uncached_and_cached_sqlite_have_identical_recovery_records_and_frames(self):
        clock=[0.0]
        run=DeliveryRun(114,22,scenario=make_document(3,6),clock=lambda:clock[0],
                        dispatch_mode='rolling',recovery_enabled=True,city_name='中文🚁 "引号"')
        run.schedule_fault('pre-pickup','DRONE_FAILURE',20,drone_id='D01')
        run.schedule_fault('onboard','DRONE_FAILURE',150,drone_id='D02')
        run.control('start',1)
        connect=sqlite3.connect
        def cached(*args,**kwargs):
            kwargs['cached_statements']=128
            return connect(*args,**kwargs)
        with tempfile.TemporaryDirectory() as folder:
            actual=DeliveryStore(Path(folder)/'actual.sqlite3')
            with patch('backend.delivery_store.sqlite3.connect',cached):
                reference=DeliveryStore(Path(folder)/'reference.sqlite3')
            try:
                for at in (0,5,20,100,150,180,460,920,12000):
                    clock[0]=at;run.sync()
                    detached=DeliveryRun.from_record(run.to_record(),clock=lambda:clock[0])
                    actual.save(run);reference.save(detached)
                    a,b=actual.get(run.id),reference.get(run.id)
                    self.assertEqual(semantic(a,run.id),semantic(b,run.id))
                    self.assertEqual(actual.history_frames(run.id,0,2000),reference.history_frames(run.id,0,2000))
                    self.assertEqual(a['city_name'],'中文🚁 "引号"')
                self.assertEqual(run.state,'STOPPED')
                self.assertEqual(actual.db.execute('SELECT typeof(record) FROM delivery_runs').fetchone()[0],'text')
            finally:actual.close();reference.close()

    def test_failed_commit_retry_restart_and_read_only_history_are_unchanged(self):
        run=DeliveryRun(114,22,order_count=2,clock=lambda:0)
        run.control('start',1)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'archive.sqlite3';store=DeliveryStore(path)
            try:
                store.save(run,'unique',{})
                before=database_snapshot(path)
                pending=copy.deepcopy(run.recording.data['pending'])
                with self.assertRaises(sqlite3.IntegrityError):store.save(run,'unique',{})
                self.assertEqual(database_snapshot(path),before)
                self.assertEqual(run.recording.data['pending'],pending)
                store.save(run)
                expected=store.get(run.id)
            finally:store.close()
            before=database_snapshot(path)
            store=DeliveryStore(path)
            try:
                self.assertEqual(store.get(run.id),expected)
                for _ in range(3):
                    store.history_list();store.history_detail(run.id);store.history_frames(run.id,0,200)
                restored=DeliveryRun.from_record(store.get(run.id),clock=lambda:0)
                self.assertEqual(restored.recording.checkpoint(),run.recording.checkpoint())
            finally:store.close()
            self.assertEqual(database_snapshot(path),before)

    @unittest.skipUnless(__import__('os').name=='nt','Windows counter regression')
    def test_memory_probe_does_not_allocate_a_new_ctypes_pointer_type_on_each_sample(self):
        from experiments.memory_benchmark import memory
        memory();before=len(ctypes._pointer_type_cache)
        for _ in range(100):
            counters=memory()
            self.assertGreaterEqual(counters['lifetime_peak_working_set_bytes'],counters['current_working_set_bytes'])
        self.assertEqual(len(ctypes._pointer_type_cache),before)


if __name__=='__main__':unittest.main()
