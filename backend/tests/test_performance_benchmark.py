"""Measurement protocol correctness, independent of machine speed."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from pydantic import ValidationError
from backend.delivery_benchmark import digest
from backend.delivery_runtime import DeliveryRun
from experiments.performance_benchmark import (
    Timers, audit, business_metrics, execute, freeze, percentile, render_report, requested_matrix, rss_peak_bytes,
)


class PerformanceProtocolTests(unittest.TestCase):
    def test_seed_changes_real_geography_not_only_metadata(self):
        a,b=freeze(3,20,42,'normal'),freeze(3,20,137,'normal')
        self.assertNotEqual(a['document']['orders'],b['document']['orders'])
        self.assertEqual(a,freeze(3,20,42,'normal'))

    def test_same_load_seed_orders_and_releases_independent_of_fleet(self):
        for mode in ('normal','dynamic','recovery'):
            a,b=freeze(3,20,42,mode),freeze(10,20,42,mode)
            self.assertEqual(a['document']['orders'],b['document']['orders'])
            self.assertEqual(a['release_schedule'],b['release_schedule'])
            self.assertEqual(a['fault_plan'],b['fault_plan'])
            original=copy.deepcopy(b)
            a['document']['orders'][0]['pickup'][0]=999
            self.assertEqual(b,original)

    def test_current_twenty_drone_boundary_is_reported_not_bypassed(self):
        self.assertEqual(len(freeze(20,20,42,'normal')['document']['drones']),20)
        with self.assertRaises(ValidationError):freeze(21,20,42,'normal')
        rows=requested_matrix()
        self.assertEqual(len(rows),135)
        self.assertEqual(sum(r['coverage'].startswith('UNSUPPORTED') for r in rows),0)
        self.assertTrue(all(r['coverage']=='NOT_SELECTED_RESOURCE_BUDGET' for r in rows if r['fleet']==20))

    def test_nearest_rank_percentile_null_and_real_zero(self):
        self.assertIsNone(percentile([]))
        self.assertEqual(percentile([0]),0)
        self.assertEqual(percentile(list(range(1,21))),19)

    def test_cpu_memory_and_timers_have_explicit_measured_values(self):
        self.assertGreater(rss_peak_bytes(),0)
        timers=Timers()
        with timers.measure('operation'):sum(range(20))
        r=timers.report()['operation']
        self.assertEqual(r['calls'],1)
        self.assertGreaterEqual(r['total_wall_seconds'],0)

    def test_pending_orders_visible_and_busy_denominator(self):
        doc=freeze(3,3,42,'dynamic')['document'];clock=[0]
        run=DeliveryRun(114,22,scenario=doc,clock=lambda:clock[0],dispatch_mode='rolling',recovery_enabled=True)
        run.control('start',1)
        m=business_metrics(run,3)
        self.assertEqual(m['pending_count'],3)
        self.assertEqual(m['not_departed_count'],0)
        self.assertIsNone(m['busy_fraction_of_fleet_sim_time'])
        clock[0]=30;run.sync();m=business_metrics(run,3)
        self.assertAlmostEqual(m['busy_fraction_of_fleet_sim_time'],1)
        self.assertEqual(m['delivery_rate_all'],0)
        audit(run,3)

    def test_pause_and_idempotent_input_do_not_advance_dispatch(self):
        doc=freeze(3,3,42,'normal')['document'];clock=[0]
        run=DeliveryRun(114,22,scenario=doc,clock=lambda:clock[0],dispatch_mode='rolling',recovery_enabled=True)
        run.control('start',1);clock[0]=10;run.control('pause')
        oid=run.add_order((600,0),(1200,0),1,3600,'test-key','external',release_at=20)
        before=digest(run.to_record());clock[0]=1000;run.sync()
        self.assertEqual(before,digest(run.to_record()))
        self.assertEqual(oid,run.add_order((600,0),(1200,0),1,3600,'test-key','external',release_at=20))
        self.assertEqual(before,digest(run.to_record()))
        self.assertEqual(len(run.rolling['inputs']),4)

    def test_flight_and_order_overlap_are_rejected_by_audit(self):
        doc=freeze(3,3,42,'normal')['document']
        run=DeliveryRun(114,22,scenario=doc,clock=lambda:0,dispatch_mode='rolling',recovery_enabled=True)
        run.control('start',1)
        run.recovery['attempts'][1]['drone_id']=run.recovery['attempts'][0]['drone_id']
        with self.assertRaises((AssertionError,ValueError)):audit(run,3)

    def test_repeat_with_read_only_archive_export_and_recovery(self):
        spec=freeze(3,4,42,'recovery');original=copy.deepcopy(spec)
        with tempfile.TemporaryDirectory() as temp:
            a=execute(spec,Path(temp)/'a')
            b=execute(spec,Path(temp)/'b')
            self.assertEqual(a['business_fingerprint'],b['business_fingerprint'])
            self.assertNotEqual(a['associated_run_id'],b['associated_run_id'])
            self.assertEqual(a['metrics']['failed_count'],1)
            self.assertEqual(a['metrics']['recovered_delivered_count'],1)
            self.assertEqual(a['metrics']['pending_count'],0)
            self.assertTrue(a['read_only_queries_unchanged'])
            self.assertTrue(a['terminal_clock_frozen'])
            self.assertEqual(a['export_status'],'PASS')
            self.assertTrue((Path(temp)/'a'/'run.sqlite3').exists())
            with self.assertRaises(FileExistsError):execute(spec,Path(temp)/'a')
        self.assertEqual(spec,original)

    def test_cutoff_retains_pending_denominator(self):
        spec=freeze(1,4,42,'normal');spec.update(max_sim_seconds=30,max_steps=1)
        with tempfile.TemporaryDirectory() as temp:
            r=execute(spec,Path(temp)/'limited')
            self.assertEqual(r['completion_status'],'SIM_TIME_LIMIT')
            self.assertEqual(r['metrics']['pending_count'],4)
            self.assertEqual(r['metrics']['delivery_rate_all'],0)
            self.assertIsNone(r['metrics']['simulation_end_time_seconds'])
            self.assertEqual(r['runtime_end_reason'],'MANUAL')

    def test_high_load_pause_and_duplicate_input_do_not_mutate_ownership(self):
        spec=freeze(10,120,42,'dynamic');clock=[0.0]
        run=DeliveryRun(114,22,scenario=spec['document'],clock=lambda:clock[0],dispatch_mode='rolling',
                        recovery_enabled=True,release_schedule=spec['release_schedule'])
        run.control('start',1);clock[0]=30;run.sync();run.control('pause')
        run.add_order((600,0),(1200,0),1,3600,'pressure-input','external',release_at=60)
        before=digest(run.to_record());clock[0]=30000;run.sync()
        self.assertEqual(before,digest(run.to_record()))
        run.add_order((600,0),(1200,0),1,3600,'pressure-input','external',release_at=60)
        self.assertEqual(before,digest(run.to_record()))
        audit(run,121)
        run.control('resume',1);clock[0]+=30;run.sync()
        self.assertIn('external',{o['id'] for o in run.orders})
        audit(run,121)

    def test_statistical_summary_keeps_missing_zero_and_correct_n(self):
        from experiments.performance_analysis import summarize
        self.assertEqual(summarize([None,None]),{'n':0,'missing':2,'mean':None,'minimum':None,'maximum':None,'sample_sd':None})
        actual=summarize([None,0,2])
        self.assertEqual((actual['n'],actual['missing'],actual['mean']),(2,1,1))
        self.assertAlmostEqual(actual['sample_sd'],2**.5)

    def test_profile_cutoff_is_not_falsely_reported_as_failed_determinism(self):
        baseline={'name':'base','mode':'normal','fleet':1,'orders':20,'seed':42,'repeat':0,
            'diagnostic':False,'save_interval_sim_seconds':60,'status':'MEASURED','result':{
                'wall_seconds':1,'os_peak_working_set_bytes':1024,'timers':{},
                'business_fingerprint':'completed','completion_status':'COMPLETED','metrics':{
                    'delivered_count':20,'pending_count':0,'average_wait_seconds':0,
                    'p95_wait_sim_seconds':0,'deliveries_per_sim_hour':20}}}
        diagnostic=copy.deepcopy(baseline)
        diagnostic.update(name='diagnostic',repeat=2,diagnostic=True)
        diagnostic['result'].update(completion_status='WALL_TIME_LIMIT',business_fingerprint='partial')
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)
            (p/'raw-results.json').write_text(json.dumps({'entries':[baseline,diagnostic]}))
            render_report(p)
            result=json.loads((p/'repeat-checks.json').read_text())
            self.assertIsNone(result[0]['business_equal'])
            self.assertEqual(result[0]['comparison_status'],'CUTOFF_NOT_COMPARABLE')


if __name__=='__main__':unittest.main()
