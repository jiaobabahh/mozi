import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from experiments.fixed_plan_p3_fixtures import fixture
from backend.fixed_plan_replay_p3 import evaluate_fixed_plan
from backend.fixed_plan_replay import LIMITS
from experiments.p3_memory_closeout import diagnostic, summarize, LedgerProbe, process_memory, run_owned_child


class MemoryCloseoutTests(unittest.TestCase):
    def payload(self):
        p,c,r,l,_=fixture('scale5')
        return {'plan':p,'candidate':c,'resource_model':r,'limits':l}

    def test_diagnostic_full_components_equal_formal_without_limit_mutation(self):
        data=self.payload();before=copy.deepcopy(data);limits=copy.deepcopy(LIMITS)
        official=evaluate_fixed_plan(data['plan'],data['candidate'],data['resource_model'],data['limits'])
        measured=diagnostic(data,31,{})
        self.assertEqual(summarize(official),summarize(measured))
        self.assertTrue(measured['diagnostic_only']);self.assertTrue(measured['not_formal_acceptance'])
        self.assertEqual(data,before);self.assertEqual(LIMITS,limits);self.assertEqual(LIMITS['wall_seconds'],30)

    def test_diagnostic_bounds_never_change_public_api_limits(self):
        for value in (30,0,121):
            with self.assertRaises(ValueError):diagnostic(self.payload(),value,{})
        data=self.payload();data['limits']['wall_seconds']=120
        self.assertEqual(evaluate_fixed_plan(data['plan'],data['candidate'],data['resource_model'],data['limits'])['status'],'UNVERIFIED')

    def test_summary_fingerprints_detect_changed_events_and_keep_counts(self):
        data=self.payload();r=evaluate_fixed_plan(data['plan'],data['candidate'],data['resource_model'])
        a=summarize(r);r['candidate']['events'][0]['time']=999;b=summarize(r)
        self.assertNotEqual(a['sides']['candidate']['evidence_fingerprints']['events'],b['sides']['candidate']['evidence_fingerprints']['events'])
        self.assertEqual(a['sides']['candidate']['orders'],10)
        self.assertEqual(a['sides']['candidate']['pairs'],10)

    def test_ledger_probe_keeps_result_and_restores_trace(self):
        if sys.gettrace() is not None:self.skipTest('Existing debugger/coverage tracing not replaced')
        data=self.payload();plain=evaluate_fixed_plan(data['plan'],data['candidate'],data['resource_model'])
        with LedgerProbe() as probe:
            traced=evaluate_fixed_plan(data['plan'],data['candidate'],data['resource_model'])
        self.assertIsNone(sys.gettrace());self.assertEqual(traced,plain)
        self.assertEqual([r['operations'] for r in probe.results],[70,70])
        self.assertTrue(all(r['seconds']>0 for r in probe.results))

    def test_probe_restores_trace_on_exception(self):
        if sys.gettrace() is not None:self.skipTest('Existing trace')
        with self.assertRaises(RuntimeError):
            with LedgerProbe():raise RuntimeError('test cleanup')
        self.assertIsNone(sys.gettrace())

    @unittest.skipUnless(os.name=='nt','Windows OS counters')
    def test_kernel_memory_has_correct_units_and_peak(self):
        v=process_memory();self.assertTrue(v['available']);self.assertGreater(v['working_set_bytes'],1024*1024)
        self.assertGreaterEqual(v['peak_working_set_bytes'],v['working_set_bytes'])

    @unittest.skipUnless(os.name=='nt','Windows owned process validation')
    def test_owned_worker_pid_peak_and_normal_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=root/'input.json';data.write_text(json.dumps(self.payload()),encoding='utf8');output=root/'result.json'
            monitor=run_owned_child(['--worker-input',str(data),'--output',str(output),'--mode','normal'],output)
            r=json.loads(output.read_text(encoding='utf8'))
            self.assertEqual(r['pid'],monitor['owned_pid']);self.assertEqual(monitor['exit_code'],0)
            self.assertIsNone(monitor['external_stop_reason']);self.assertEqual(r['result']['status'],'COMPLETE')
            self.assertGreaterEqual(monitor['kernel_peak_working_set_bytes'],r['os_after_execution']['peak_working_set_bytes'])

    def test_owned_child_wall_guard_only_terminates_created_child(self):
        with tempfile.TemporaryDirectory() as directory:
            result=run_owned_child(['--test-pause','5'],Path(directory)/'never.json',wall_seconds=.15)
            self.assertEqual(result['external_stop_reason'],'EXTERNAL_WALL_LIMIT')
            self.assertNotEqual(result['exit_code'],0)

    @unittest.skipUnless(os.name=='nt','Windows memory guard')
    def test_owned_child_memory_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            result=run_owned_child(['--test-pause','5'],Path(directory)/'never.json',memory_mib=1)
            self.assertEqual(result['external_stop_reason'],'EXTERNAL_MEMORY_LIMIT')
            self.assertNotEqual(result['exit_code'],0)


if __name__=='__main__':unittest.main()
