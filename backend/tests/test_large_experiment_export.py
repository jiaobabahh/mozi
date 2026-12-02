"""Bounded source, stable snapshot, disk cleanup and large legacy export tests."""
import asyncio
import copy
import csv
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
import zipfile

from backend import experiment_export as export
from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore, HistoryExportLimit
from experiments.multi_uav_baseline import make_document
from experiments.verify_algorithm_research import database_snapshot


class LargeExportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'exports.sqlite3'
        self.store=DeliveryStore(self.path);self.clock=[0.0]
        self.run=DeliveryRun(114,22,scenario=make_document(3,4),clock=lambda:self.clock[0],dispatch_mode='rolling',recovery_enabled=True)
        self.run.schedule_fault('uncollected','DRONE_FAILURE',20,drone_id='D01')
        self.run.control('start',1);self.clock[0]=10000;self.run.sync();self.store.save(self.run)

    def tearDown(self):
        self.store.close();self.temp.cleanup()

    def artifact(self,format='json'):
        return export.build_export(self.store,self.run.id,format)

    def content(self,format='json'):
        artifact=self.artifact(format)
        return b''.join(artifact.chunks())

    def source(self,**overrides):
        return self.store.history_export_source(self.run.id,max_source_bytes=overrides.get('max_source_bytes',export.MAX_SOURCE_BYTES),
            max_frames=export.MAX_FRAMES,max_record_bytes=overrides.get('max_record_bytes',export.MAX_RECORD_BYTES),
            max_frame_bytes=overrides.get('max_frame_bytes',export.MAX_FRAME_BYTES),check=overrides.get('check',lambda:None))

    def test_source_larger_than_old_limit_streams_valid_json_zip_and_all_csv(self):
        # Synthetic wide legacy frames exercise >16 MiB source input, without
        # claiming these copied frames are a new real simulation trajectory.
        template=json.loads(self.store.db.execute('SELECT frame FROM delivery_run_frames WHERE run_id=? ORDER BY seq LIMIT 1',(self.run.id,)).fetchone()[0])
        with self.store.db:
            self.store.db.execute('DELETE FROM delivery_run_frames WHERE run_id=?',(self.run.id,))
            for i in range(520):
                frame={**template,'seq':i+1,'time':i*5,'ignored_legacy_extension':'x'*32768}
                self.store.db.execute('INSERT INTO delivery_run_frames VALUES (?,?,?,?,?)',(self.run.id,i+1,i*5,None,json.dumps(frame)))
        before=database_snapshot(self.path)
        with self.assertRaises(HistoryExportLimit):self.store.history_export_data(self.run.id,max_source_bytes=16*1024*1024,max_frames=20000)
        document=json.loads(self.content());self.assertEqual(len(document['checkpoints']),520)
        with zipfile.ZipFile(io.BytesIO(self.content('zip'))) as archive:
            self.assertIsNone(archive.testzip());self.assertEqual(json.loads(archive.read('experiment.json')),document)
            for name in archive.namelist():
                if name.endswith('.csv'):
                    rows=list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
                    self.assertTrue(all(row['run_id']==self.run.id for row in rows))
            attempts=list(csv.DictReader(io.StringIO(archive.read('recovery_attempts.csv').decode('utf-8-sig'))))
            self.assertEqual(len(attempts),len(document['recovery']['attempts']))
        self.assertEqual(database_snapshot(self.path),before)

    def test_lazy_projection_has_identical_bytes_to_materialized_projection(self):
        data=self.store.history_export_data(self.run.id,max_source_bytes=export.MAX_SOURCE_BYTES,max_frames=20000)
        expected=export.export_document(data)
        with self.source() as streaming:
            lazy=export.export_document(streaming,stream_frames=True)
            self.assertIsInstance(lazy['checkpoints'],export.RepeatableFrames)
            self.assertEqual(b''.join(export.encoded_chunks(lazy)),b''.join(export.encoded_chunks(expected)))
            self.assertEqual(list(lazy['checkpoints']),expected['checkpoints'])
            self.assertEqual(list(lazy['checkpoints']),expected['checkpoints'])

    def test_dedicated_read_transaction_freezes_frames_despite_writer_changes(self):
        with self.source() as data:
            first=list(data['frames'])
            with self.store.db:
                self.store.db.execute('DELETE FROM delivery_run_frames WHERE run_id=?',(self.run.id,))
            self.assertEqual(list(data['frames']),first)
        self.assertEqual(self.store.history_detail(self.run.id)['recording']['frame_count'],0)

    def test_streaming_path_does_not_call_legacy_materializing_query(self):
        with patch.object(self.store,'history_export_data',side_effect=AssertionError('Full-list query')):
            self.assertEqual(json.loads(self.content())['experiment']['run_id'],self.run.id)

    def test_record_frame_total_and_output_limits_release_capacity(self):
        for setting in ('MAX_RECORD_BYTES','MAX_FRAME_BYTES','MAX_SOURCE_BYTES','MAX_OUTPUT_BYTES'):
            with patch.object(export,setting,1):
                with self.assertRaises(HistoryExportLimit):self.artifact()
        self.assertTrue(self.content('zip'))

    def test_cancel_during_build_closes_disk_file_and_releases_slot(self):
        event=Event();opened=[];original=export.LimitedTemporary.write
        def write(file,value):
            opened.append(file);result=original(file,value);event.set();return result
        with patch.object(export.LimitedTemporary,'write',write):
            with self.assertRaises(export.ExportCancelled):export.build_export(self.store,self.run.id,'json',cancelled=event)
        self.assertTrue(opened and all(file.closed for file in opened))
        self.assertTrue(self.content())

    def test_deadline_and_already_cancelled_requests_allocate_no_file(self):
        event=Event();event.set()
        with patch.object(export,'LimitedTemporary',side_effect=AssertionError('Unexpected temp')):
            with self.assertRaises(export.ExportCancelled):export.build_export(self.store,self.run.id,cancelled=event)
            with patch.object(export,'MAX_BUILD_SECONDS',-1):
                with self.assertRaises(HistoryExportLimit):self.artifact()

    def test_invalid_frame_or_disk_error_closes_file_and_keeps_database_unchanged(self):
        opened=[];init=export.LimitedTemporary.__init__
        def track(file,*a,**kw):init(file,*a,**kw);opened.append(file)
        with patch.object(export.LimitedTemporary,'__init__',track):
            with patch.object(export.LimitedTemporary,'write',side_effect=OSError('disk full')):
                with self.assertRaises(OSError):self.artifact('zip')
            with self.store.db:
                self.store.db.execute('UPDATE delivery_run_frames SET frame=? WHERE seq=1',('{invalid',))
            before=database_snapshot(self.path)
            with self.assertRaises(ValueError):self.artifact()
        self.assertEqual(database_snapshot(self.path),before)
        self.assertTrue(opened and all(file.closed for file in opened))

    def test_cancelled_transfer_closes_file_and_deletes_named_temp(self):
        artifact=self.artifact();name=artifact.file.name
        stream=artifact.chunks();next(stream);stream.close()
        self.assertTrue(artifact.closed)
        if isinstance(name,str):self.assertFalse(Path(name).exists())
        self.assertTrue(self.content())

    def test_close_io_error_still_releases_capacity_once(self):
        artifact=self.artifact();close=artifact.file.close
        def failing_close():
            close()
            raise OSError('flush failure after handle closed')
        with patch.object(artifact.file,'close',failing_close):
            with self.assertRaises(OSError):artifact.close()
        artifact.close()
        first,second=self.artifact(),self.artifact()
        first.close();second.close()

    def test_old_missing_and_partial_recordings_keep_gap_flags(self):
        record=self.store.get(self.run.id)
        record['recording']['origin']='legacy_checkpoint'
        with self.store.db:
            self.store.db.execute('UPDATE delivery_runs SET record=? WHERE id=?',(json.dumps(record),self.run.id))
        partial=json.loads(self.content());self.assertTrue(partial['recording']['has_earlier_gap'])
        self.assertEqual(partial['recording']['trajectory_status'],'partial')
        with self.store.db:self.store.db.execute('DELETE FROM delivery_run_frames WHERE run_id=?',(self.run.id,))
        missing=json.loads(self.content());self.assertEqual(missing['checkpoints'],[])
        self.assertEqual(missing['recording']['trajectory_status'],'missing')

    def test_repeated_exports_match_and_attempt_failure_is_not_order_failure(self):
        for format in ('json','zip'):self.assertEqual(self.content(format),self.content(format))
        data=json.loads(self.content());self.assertEqual(data['metrics']['recovered_delivered_count'],1)
        self.assertEqual(data['metrics']['failed'],0)
        self.assertEqual(data['metrics']['delivered'],4)
        self.assertEqual(data['metrics']['attempt_failed_count'],1)

    def test_abrupt_process_exit_cannot_leave_open_os_temporary_file(self):
        code="from backend.experiment_export import LimitedTemporary; import time; f=LimitedTemporary(lambda:None); f.write(b'test'); print(f.name,flush=True); time.sleep(20)"
        process=subprocess.Popen([sys.executable,'-c',code],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            name=process.stdout.readline().strip()
            self.assertTrue(name)
        finally:
            process.kill();process.communicate(timeout=5)
        if not name.isdigit():self.assertFalse(Path(name).exists())

    def test_http_disconnect_during_build_signals_worker_and_reaps_it(self):
        from backend import delivery_api as api
        from starlette.requests import Request, ClientDisconnect
        finished=Event()
        def building(*a,cancelled,**kw):
            try:
                if not cancelled.wait(2):raise AssertionError('Disconnect was not signalled')
                raise export.ExportCancelled()
            finally:finished.set()
        async def receive():return {'type':'http.disconnect'}
        async def run():
            with self.assertRaises(ClientDisconnect):await api.export_history(self.run.id,Request({'type':'http'},receive),'json')
        with patch.object(api,'initialize_storage',return_value=self.store),patch.object(api,'build_export',side_effect=building):asyncio.run(run())
        self.assertTrue(finished.is_set())

    def test_asgi_task_cancellation_reaps_builder_before_returning(self):
        from backend import delivery_api as api
        from starlette.requests import Request
        started,finished=Event(),Event()
        def building(*a,cancelled,**kw):
            started.set()
            try:
                if not cancelled.wait(2):raise AssertionError('Cancellation was not signalled')
                raise export.ExportCancelled()
            finally:finished.set()
        async def receive():return {'type':'http.request','body':b'','more_body':False}
        async def run():
            task=asyncio.create_task(api.export_history(self.run.id,Request({'type':'http'},receive),'json'))
            while not started.is_set():await asyncio.sleep(.001)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):await task
        with patch.object(api,'initialize_storage',return_value=self.store),patch.object(api,'build_export',side_effect=building):asyncio.run(run())
        self.assertTrue(finished.is_set())
