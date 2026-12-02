"""Attempt failure is distinct from order failure; deterministic simulation only."""
import copy
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore
from backend.experiment_export import build_export
from backend import delivery_api as api
from experiments.multi_uav_baseline import make_document
from experiments.dynamic_dispatch import replay_input_trace


class RecoveryTests(unittest.TestCase):
    def make(self, size=3, count=1, limit=2):
        clock = [0.0]
        run = DeliveryRun(114, 22, scenario=make_document(size,0), clock=lambda:clock[0],
                          dispatch_mode='rolling', recovery_enabled=True, max_reassignments=limit)
        for i in range(count):
            run.add_order((1000,0),(2000,0),1,3600,f'K{i}',f'O{i}',0)
        return run, clock

    def finish(self, run, clock):
        clock[0]=20000; run.sync()
        self.assertEqual(run.end_reason,'COMPLETED')
        return run.snapshot()

    def fault(self, run, at=50, drone='D01', name='F'):
        run.schedule_fault(name,'DRONE_FAILURE',at,drone_id=drone)

    def test_uncollected_fault_reassigns_same_order_without_duplicate_delivery(self):
        run,clock=self.make();self.fault(run);run.control('start',1)
        clock[0]=50;s=run.snapshot()
        self.assertEqual(s['orders'][0]['drone_id'],'D02')
        self.assertEqual(s['orders'][0]['attempt_count'],2)
        self.assertEqual(len(run.jobs),1)
        self.assertEqual(run.recovery['attempts'][0]['status'],'FAILED')
        self.assertEqual(s['metrics']['failed'],0)
        s=self.finish(run,clock)
        self.assertEqual((s['metrics']['delivered'],s['metrics']['failed'],s['metrics']['attempt_failed_count']),(1,0,1))
        self.assertEqual(sum(e['kind']=='DELIVERED' for e in run.events),1)
        self.assertEqual(run.recovery['attempts'][1]['status'],'RETURNED')
        self.assertEqual(s['drones'][0]['cargo']['state'],'AT_PICKUP')

    def test_onboard_fault_is_final_failure_and_keeps_original_cargo_holder(self):
        run,clock=self.make();self.fault(run,150);run.control('start',1)
        s=self.finish(run,clock)
        self.assertEqual((s['metrics']['delivered'],s['metrics']['failed']),(0,1))
        self.assertEqual(s['orders'][0]['cargo']['state'],'ON_DRONE')
        self.assertEqual(s['orders'][0]['cargo']['holder_drone_id'],'D01')
        self.assertEqual(len(run.recovery['attempts']),1)

    def test_handover_interval_and_exact_pickup_boundary_are_unknown_not_recovered(self):
        for at in (100,110,130):
            run,clock=self.make();self.fault(run,at);run.control('start',1);s=self.finish(run,clock)
            self.assertEqual(s['metrics']['failed'],1)
            self.assertFalse(run.recovery['decisions'][0]['eligible'])

    def test_explicit_unknown_cargo_never_recovers(self):
        run,clock=self.make();self.fault(run);run.control('start',1)
        run.orders[0]['cargo']['state']='UNKNOWN'
        s=self.finish(run,clock)
        self.assertEqual(s['metrics']['failed'],1)
        self.assertEqual(len(run.recovery['attempts']),1)

    def test_absent_custody_evidence_is_not_invented_from_route_alone(self):
        run,clock=self.make();self.fault(run);run.control('start',1)
        run.orders[0].pop('cargo')
        s=self.finish(run,clock)
        self.assertEqual(s['metrics']['failed'],1)
        self.assertEqual(s['orders'][0]['cargo']['state'],'UNKNOWN')

    def test_all_healthy_drones_busy_waits_until_return(self):
        run,clock=self.make(3,3);self.fault(run);run.control('start',1)
        clock[0]=60;s=run.snapshot()
        self.assertEqual(s['orders'][0]['recovery_status'],'WAITING')
        self.assertIsNone(s['orders'][0]['drone_id'])
        self.assertIsNone(s['orders'][0]['start_at'])
        self.assertEqual(s['dispatch']['waiting_count'],1)
        clock[0]=460;s=run.snapshot()
        self.assertEqual(s['orders'][0]['drone_id'],'D02')
        self.assertEqual(self.finish(run,clock)['metrics']['delivered'],3)

    def test_same_time_faults_and_repeat_inputs_have_stable_exclusive_attempts(self):
        results=[]
        for _ in range(2):
            run,clock=self.make(5,5)
            for d in ('D02','D01'):self.fault(run,50,d,'F'+d)
            run.control('start',1);s=self.finish(run,clock)
            self.assertEqual(s['metrics']['delivered'],5)
            self.assertEqual(len({a['id'] for a in run.recovery['attempts']}),7)
            for drone in run.scene['drones']:
                jobs=[a['job'] for a in run.recovery['attempts'] if a['drone_id']==drone['id']]
                self.assertTrue(all(a.get('flight_ended_at',a['return_at'])<=b['start'] for a,b in zip(jobs,jobs[1:])))
            results.append((run.events,run.recovery,run.metrics()))
        self.assertEqual(*results)

    def test_pause_freezes_recovery_and_repeated_fault_is_idempotent(self):
        run,clock=self.make();self.fault(run);self.fault(run);run.control('start',1)
        clock[0]=40;run.control('pause');clock[0]=4000;run.sync()
        self.assertEqual(len(run.recovery['attempts']),1)
        run.control('resume',1);clock[0]+=10;run.sync()
        self.assertEqual(len(run.recovery['attempts']),2)
        self.fault(run)
        run.add_order((1000,0),(2000,0),1,3600,'K0','O0',0)
        self.assertEqual(len(run.recovery['attempts']),2)

    def test_retry_limit_and_no_healthy_candidate_are_finite_order_failures(self):
        run,clock=self.make(3,1,limit=1)
        self.fault(run);self.fault(run,70,'D02','F2');run.control('start',1)
        s=self.finish(run,clock)
        self.assertEqual((s['metrics']['failed'],len(run.recovery['attempts'])),(1,2))
        self.assertIn('上限',s['orders'][0]['recovery_reason'])
        run,clock=self.make(1);self.fault(run);run.control('start',1)
        self.assertEqual(self.finish(run,clock)['metrics']['failed'],1)

    def test_post_delivery_fault_never_resurrects_or_undoes_delivery(self):
        run,clock=self.make();self.fault(run,300);run.control('start',1)
        s=self.finish(run,clock)
        self.assertEqual((s['metrics']['delivered'],s['metrics']['failed']),(1,0))
        self.assertEqual(s['orders'][0]['cargo']['state'],'DELIVERED')
        self.assertEqual(len(run.recovery['attempts']),1)

    def test_no_fault_and_ten_drone_normal_load(self):
        run,clock=self.make(10,30);run.control('start',1);s=self.finish(run,clock)
        self.assertEqual((s['metrics']['delivered'],s['metrics']['failed']),(30,0))
        self.assertEqual(s['metrics']['reassigned_count'],0)

    def test_restart_waiting_and_input_trace_reproduce_full_recovery(self):
        run,clock=self.make(3,3);self.fault(run);run.control('start',1)
        clock[0]=60;run.sync()
        with tempfile.TemporaryDirectory() as d:
            store=DeliveryStore(Path(d)/'r.sqlite3');store.save(run);raw=store.get(run.id);store.close()
            restored=DeliveryRun.from_record(raw,clock=lambda:clock[0],recover=True)
            self.assertEqual(restored.recovery,run.recovery)
            self.assertEqual(restored.state,'PAUSED')
            restored.control('resume',1);self.finish(restored,clock)
            replay=replay_input_trace(restored.to_record())
            self.assertEqual(replay.events,restored.events)
            self.assertEqual(replay.recovery,restored.recovery)

    def test_legacy_disabled_records_keep_failure_semantics(self):
        run,clock=self.make();run.recovery=None;self.fault(run);run.control('start',1)
        s=self.finish(run,clock)
        self.assertEqual(s['metrics']['failed'],1)
        restored=DeliveryRun.from_record(run.to_record(),clock=lambda:0)
        self.assertIsNone(restored.recovery)
        self.assertNotIn('recovery',restored.to_record())

    def test_archive_and_export_include_full_attempts_and_read_only_queries(self):
        run,clock=self.make(3,3);self.fault(run);run.control('start',1);self.finish(run,clock)
        with tempfile.TemporaryDirectory() as d:
            store=DeliveryStore(Path(d)/'archive.sqlite3')
            try:
                store.save(run)
                before=list(store.db.execute('SELECT * FROM delivery_runs'))
                detail=store.history_detail(run.id)
                self.assertEqual(len(detail['snapshot']['orders'][0]['attempts']),2)
                data=json.loads(b''.join(build_export(store,run.id,'json').chunks()))
                self.assertEqual(data['recovery'],run.recovery)
                self.assertTrue(any(e.get('attempt_id')=='O0::attempt:2' for e in data['events']))
                with zipfile.ZipFile(io.BytesIO(b''.join(build_export(store,run.id,'zip').chunks()))) as z:
                    rows=list(csv.DictReader(io.StringIO(z.read('recovery_attempts.csv').decode('utf-8-sig'))))
                    self.assertEqual(len(rows),4)
                self.assertEqual(before,list(store.db.execute('SELECT * FROM delivery_runs')))
            finally:store.close()

    def test_api_flag_compatibility_export_import_and_terminal_readonly(self):
        with tempfile.TemporaryDirectory() as d:
            api.close_storage();store=api.initialize_storage(Path(d)/'api.sqlite3')
            try:
                document=make_document(3,0)
                saved,_=store.workbench_create('scenario','S',document,{'document':document})
                request=api.RunRequest(order_count=0,scenario_id=saved['id'],dispatch_mode='rolling',recovery_enabled=True,request_id='create')
                state=api.create_run(request);self.assertEqual(api.create_run(request)['id'],state['id'])
                run=api.get_run(state['id']);run.clock=lambda:0;run.anchor=0
                run.add_order((1000,0),(2000,0),1,3600,'X','X',0)
                self.fault(run);run.control('start',1)
                run.clock=lambda:10000;run.sync();store.save(run)
                before=list(store.db.execute('SELECT * FROM delivery_runs'))
                api.run_snapshot(run.id);store.history_detail(run.id);store.history_frames(run.id)
                self.assertEqual(before,list(store.db.execute('SELECT * FROM delivery_runs')))
                imported=api.import_scene(api.ImportRequest(request_id='import',scene=run.export()))
                self.assertEqual(imported['recovery']['version'],'uncollected-recovery-v1')
            finally:api.close_storage()

    def test_recovery_preserves_original_deadline_and_fails_when_no_timely_candidate(self):
        run,clock=self.make(2,2)
        self.fault(run);run.control('start',1)
        run.orders[0]['deadline_at']=500
        clock[0]=50;s=run.snapshot()
        self.assertEqual(s['metrics']['failed'],1)
        self.assertEqual(len(run.recovery['attempts']),2)
        self.assertEqual(s['orders'][0]['deadline_at'],500)
        self.assertEqual(self.finish(run,clock)['metrics']['delivered'],1)

    def test_preflight_route_failure_recovery_uses_other_plane(self):
        run,clock=self.make()
        for drone in run.scene['drones']:drone['battery']=5
        run.schedule_fault('R','ROUTE_UNREACHABLE',10,order_id='O0')
        # Charging leaves a genuine assigned-but-not-departed interval.
        run.control('start',1)
        clock[0]=10;s=run.snapshot()
        self.assertEqual(run.faults[0]['status'],'TRIGGERED')
        self.assertEqual(s['orders'][0]['drone_id'],'D02')
        self.assertEqual(len(run.recovery['attempts']),2)
        self.assertEqual(self.finish(run,clock)['metrics']['delivered'],1)

    def test_large_and_small_steps_match_and_terminal_clock_freezes(self):
        states=[]
        for small in (False,True):
            run,clock=self.make(5,15);self.fault(run);run.control('start',1)
            for t in (range(1,3000) if small else [3000]):
                clock[0]=t;run.sync()
            states.append((run.events,run.recovery,run.metrics()))
            before=run.to_record();clock[0]=100000;run.sync()
            self.assertEqual(run.elapsed,before['elapsed'])
            self.assertEqual(run.recovery,before['recovery'])
        self.assertEqual(*states)

    def test_unknown_timeline_blocks_recovery_even_with_old_pickup_label(self):
        run,clock=self.make();self.fault(run);run.control('start',1)
        job=run.jobs[0]
        # Invalid stage ordering is not evidence of uncollected goods.
        job['depart_at']=job['pickup_at']-1
        self.assertEqual(self.finish(run,clock)['metrics']['failed'],1)
        self.assertEqual(run.recovery['decisions'][0]['cargo']['state'],'UNKNOWN')

    def test_evaluation_distance_includes_executed_part_of_failed_attempt(self):
        from backend.delivery_benchmark import benchmark_metrics
        run,clock=self.make();self.fault(run);run.control('start',1);self.finish(run,clock)
        metric=benchmark_metrics(run,1)
        self.assertAlmostEqual(metric['executed_horizontal_distance_m'],4500,places=5)
        self.assertEqual(metric['accepted_count'],1)
        self.assertEqual(metric['delivery_sample_count'],1)

    def test_tampered_checkpoint_attempt_identity_is_rejected(self):
        run,clock=self.make();run.control('start',1)
        raw=run.to_record();raw['jobs'][0]['attempt_id']='wrong'
        with self.assertRaises(ValueError):DeliveryRun.from_record(raw)


if __name__=='__main__':unittest.main()
