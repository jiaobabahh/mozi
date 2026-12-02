"""Pre-registered hold-out assertions and independently computed evidence."""
import copy
import gc
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from algorithms.trajectory_conflicts import digest, to_enu, Config
from backend.unified_deconfliction import study, METHODS
from experiments.robustness_fixtures import NAMES, declaration
from experiments.run_robustness_study import ROOT, read, verify_frozen, semantic_input, active_input
from experiments.fixed_plan_pair_audit import audit_pairs


class RobustnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs={};cls.results={}
        verify_frozen(ROOT)
        with tempfile.TemporaryDirectory(prefix='mozi-task38-tests-') as temp:
            output=Path(temp)/'assertion-views'
            subprocess.run([sys.executable,'-m','experiments.robustness_test_worker','--root',str(ROOT),'--output',str(output)],
                check=True,timeout=240,capture_output=True,text=True,encoding='utf8',
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            for name in NAMES:
                data=read(active_input(ROOT,name));data['raw_input_fingerprint']=digest(data['original'])
                if name!='time_combo_two':
                    # Full evidence is executed in the child and saved by the
                    # separate study. Keep only the inputs parent assertions use.
                    data['original']['source_bundle']={'test_view_only':True}
                    data['sources']={'test_view_only':True}
                cls.inputs[name]=data;cls.results[name]=read(output/(name+'.json'))
                gc.collect()

    def g(self,name,method):return self.results[name]['groups'][method]

    def test_01_predeclared_inputs_unchanged_and_distinct(self):
        manifest=verify_frozen(ROOT);self.assertEqual(manifest['input_count'],19)
        self.assertEqual(digest(read(ROOT/'validation-design.json')),digest(declaration()))
        self.assertEqual(len({semantic_input(v) for v in self.inputs.values()}),19)
        self.assertTrue(all(v['different_from_all24_prior_inputs'] for v in manifest['files']))

    def test_02_models_and_controls_same_across_inputs(self):
        self.assertEqual(len({digest(v['request']['energy_model']) for v in self.inputs.values()}),1)
        for data in self.inputs.values():
            self.assertEqual(data['request']['source_ids'],{'STAGGER':'wait_first','SPEED':'speed'})
            self.assertEqual(data['original']['plan']['detector_config']['horizontal_m'],10)
            self.assertEqual(data['original']['plan']['detector_config']['vertical_m'],5)

    def test_03_predeclared_state_assertions(self):
        for name,data in self.inputs.items():
            spec=data['human_expectation'];wanted={k:spec['expect_all'] for k in METHODS} if 'expect_all' in spec else spec['expect']
            for method,expect in wanted.items():
                with self.subTest(case=name,method=method):self.assertEqual(self.g(name,method)['classification'],expect)

    def test_04_original_safe_does_not_need_intervention(self):
        self.assertEqual(self.g('safe_two','BASELINE')['metrics']['conflicts'],0)
        self.assertEqual(self.g('safe_two','BASELINE')['classification'],'FEASIBLE')

    def test_05_wait_geometric_truth(self):
        g=self.g('only_stagger_two','STAGGER_ONLY');self.assertEqual(g['classification'],'FEASIBLE')
        self.assertAlmostEqual(g['metrics']['known_minima']['horizontal_m']['value'],24/math.sqrt(2),places=3)

    def test_06_slow_geometric_truth(self):
        g=self.g('only_speed_two','SPEED_ONLY');self.assertEqual(g['classification'],'FEASIBLE')
        # 5s center-time gap, speeds3.6/4.5, orthogonal straight tracks.
        expected=5*3.6*4.5/math.hypot(3.6,4.5)
        self.assertAlmostEqual(g['metrics']['known_minima']['horizontal_m']['value'],expected,places=3)

    def test_07_vertical_only_is_a_real_single_rule_difference(self):
        for method in ('STAGGER_ONLY','SPEED_ONLY'):self.assertEqual(self.g('only_vertical_two',method)['classification'],'INFEASIBLE')
        self.assertEqual(self.g('only_vertical_two','VERTICAL_ONLY')['classification'],'FEASIBLE')

    def test_08_joint_time_controls_needed_under_declared_battery(self):
        for method in ('STAGGER_ONLY','SPEED_ONLY','VERTICAL_ONLY'):self.assertEqual(self.g('time_combo_two',method)['classification'],'INFEASIBLE')
        self.assertEqual(self.g('time_combo_two','STAGGER_SPEED')['classification'],'FEASIBLE')

    def test_09_third_drone_new_contact_has_independent_position_witness(self):
        g=self.g('third_intercept_three','COMBINED_ALL');e=g['execution'];cfg=Config(**self.inputs['third_intercept_three']['original']['plan']['detector_config'])
        self.assertGreater(g['comparison']['new_event_count'],0)
        # Native detector pairs are tuples; JSON evidence serializes them as lists.
        self.assertTrue(any(tuple(ev['pair'])==('A','C') and ev['start']<=55<=ev['end'] for ev in e['conflict_analysis']['events']))
        for did in ('A','C'):
            rows=e['trajectories'][did];left=max((r for r in rows if r['time']<=55),key=lambda r:r['time'])
            right=min((r for r in rows if r['time']>=55),key=lambda r:r['time'])
            a,b=to_enu(left['position'],cfg),to_enu(right['position'],cfg)
            ratio=0 if left['time']==right['time'] else (55-left['time'])/(right['time']-left['time'])
            x=a[0]+ratio*(b[0]-a[0]);self.assertLess(abs(x+10.8),.002)

    def test_10_deadline_failure_keeps_delivery_fact(self):
        g=self.g('deadline_two','STAGGER_SPEED');a=next(o for o in g['execution']['order_results'] if o['order_id']=='O-A')
        self.assertEqual(a['state'],'DELIVERED');self.assertTrue(a['late_delivered'])
        self.assertAlmostEqual(a['delivered_at'],98);self.assertEqual(g['execution_status'],'EXECUTION_COMPLETE')
        self.assertEqual(g['classification'],'INFEASIBLE')

    def test_11_vertical_energy_fails_before_claiming_feasibility(self):
        base=self.g('vertical_reserve_five','SPEED_ONLY');v=self.g('vertical_reserve_five','VERTICAL_ONLY')
        self.assertEqual(base['classification'],'FEASIBLE');self.assertEqual(v['classification'],'INFEASIBLE')
        check=next(c for c in v['execution']['energy_checks'] if c['task_id']=='T-A' and c['checkpoint']=='TAKEOFF')
        self.assertLess(check['predicted_return_percent'],25)

    def test_12_takeoff_pool_capacity_is_not_charging_capacity(self):
        g=self.g('takeoff_three','BASELINE');denied=[r for r in g['execution']['resource_ledger'] if r['status']!='SUCCESS']
        self.assertTrue(any(r['pool_id']=='T' and r['time']==40 for r in denied))

    def test_13_landing_pool_at_actual_arrival(self):
        g=self.g('landing_four','BASELINE');denied=[r for r in g['execution']['resource_ledger'] if r['status']!='SUCCESS']
        self.assertTrue(any(r['pool_id']=='L' and r['time']==111 for r in denied))

    def test_14_waiting_rejection_is_not_zero_conflicts(self):
        for g in self.results['waiting_five']['groups'].values():
            self.assertEqual(g['classification'],'INFEASIBLE');self.assertIsNone(g['metrics']['conflicts'])
            self.assertNotEqual(g['metrics']['coverage'],'FULL')

    def test_15_explicit_charge_contends_without_rebooking(self):
        for g in self.results['charging_four']['groups'].values():
            self.assertEqual(g['classification'],'INFEASIBLE')
            self.assertTrue(any(r['pool_id']=='C' and r['time']==0 and r['status']!='SUCCESS' for r in g['execution']['resource_ledger']))

    def test_16_vertical_arrival_creates_shared_pad_failure(self):
        self.assertEqual(self.g('pad_three','BASELINE')['classification'],'FEASIBLE')
        v=self.g('pad_three','VERTICAL_ONLY');self.assertEqual(v['classification'],'INFEASIBLE')
        self.assertTrue(any(r['pool_id']=='PAD' and r['time']==115 and r['status']!='SUCCESS' for r in v['execution']['resource_ledger']))

    def test_17_gap_never_imputed(self):
        for g in self.results['gap_three']['groups'].values():
            self.assertEqual(g['classification'],'UNVERIFIED');self.assertIsNone(g['metrics'])
            self.assertIn('SOURCE_CONTINUITY_UNVERIFIED',{r['code'] for r in g['reasons']})

    def test_18_missing_capacity_not_default_infinite(self):
        for g in self.results['missing_capacity_three']['groups'].values():self.assertEqual(g['classification'],'UNVERIFIED')

    def test_19_tight_chain_stays_fixed(self):
        for method in ('SPEED_ONLY','COMBINED_ALL'):
            g=self.g('chain_tight_three',method);self.assertEqual(g['classification'],'INFEASIBLE')
            self.assertIn('DEPENDENCY_NOT_READY',{r['code'] for r in g['reasons']})
        self.assertEqual(self.inputs['chain_tight_three']['original']['plan']['task_order']['A'],['T-A','T-A2'])

    def test_20_roomy_chain_hand_timetable(self):
        g=self.g('chain_roomy_five','SPEED_ONLY');ms=g['execution']['milestones']['T-A2']
        for k,v in {'task_start':143,'first_airborne_motion':174,'delivered_at':229,'station_arrival':254,'turnaround_complete':256}.items():self.assertAlmostEqual(ms[k],v)
        self.assertEqual(g['metrics']['completed_tasks'],6)

    def test_21_battery_not_reinitialized_at_successor(self):
        value=self.g('chain_roomy_five','SPEED_ONLY')['execution'];state=value['synthetic_energy_accounting']['A']
        self.assertAlmostEqual(state['initial_percent'],50);self.assertAlmostEqual(state['charged_pp'],0)
        self.assertAlmostEqual(state['final_percent'],50-state['total_pp'],places=7)
        self.assertAlmostEqual(state['horizontal_m'],1056,delta=.03)

    def test_22_remote20_speed_only_conditional_success(self):
        g=self.g('remote_twenty','SPEED_ONLY');self.assertEqual(g['classification'],'FEASIBLE')
        self.assertEqual(g['metrics']['completed_tasks'],40);self.assertEqual(g['metrics']['pairs'],190)
        self.assertEqual(g['metrics']['conflicts'],0)

    def test_23_dense20_invalidates_universal_speed_claim(self):
        for g in self.results['dense_twenty']['groups'].values():
            self.assertEqual(g['classification'],'INFEASIBLE');self.assertEqual(g['execution_status'],'EXECUTION_COMPLETE')
            self.assertEqual(g['metrics']['completed_tasks'],40);self.assertEqual(g['metrics']['pairs'],190)
            cf=g['execution']['conflict_analysis'];cd=[e for e in cf['events'] if tuple(e['pair'])==('C','D')]
            self.assertEqual(len(cd),4)
            self.assertTrue(all(any(e['start']<=t<=e['end'] for e in cd) for t in (51,101,191,241)))

    def test_24_dense_original_pair_event_truth(self):
        self.assertEqual(self.g('dense_twenty','BASELINE')['metrics']['conflicts'],190*4)
        # Nineteen unmodified aircraft have171 unordered pairs,4 contacts each.
        self.assertGreaterEqual(self.g('dense_twenty','SPEED_ONLY')['metrics']['conflicts'],171*4)

    def test_25_full_resource_reference_all_complete_groups(self):
        for value in self.results.values():
            for g in value['groups'].values():
                if g['metrics'] and g['metrics']['coverage']=='FULL':self.assertTrue(g['metrics']['resource_ledger_complete'])

    def test_26_repeat_business_results_and_input_readonly(self):
        data=self.inputs['time_combo_two'];before=digest(data)
        result=study(data['original'],data['request'],data['sources'])
        self.assertEqual(before,digest(data));self.assertEqual(digest(result),self.results['time_combo_two']['raw_result_fingerprint'])

    def test_27_source_nodes_kept_across_controls(self):
        a=self.g('chain_roomy_five','VERTICAL_ONLY')['execution']['motion_evidence']['T-A']['nodes']
        b=self.g('chain_roomy_five','COMBINED_ALL')['execution']['motion_evidence']['T-A']['nodes']
        self.assertEqual([(n['id'],n['position']) for n in a],[(n['id'],n['position']) for n in b])

    def test_28_all_methods_bound_same_models(self):
        for result in self.results.values():
            valid=[g for g in result['groups'].values() if 'input_fingerprint' in g]
            if valid:
                self.assertEqual(len({g['input_fingerprint'] for g in valid}),1)
                self.assertEqual(len({g['energy_model_fingerprint'] for g in valid}),1)

    def test_29_service_durations_unmodified(self):
        for g in self.results['chain_roomy_five']['groups'].values():
            for ms in g['execution']['milestones'].values():
                self.assertAlmostEqual(ms['pickup_complete']-ms['task_start'],30)
                self.assertAlmostEqual(ms['delivered_at']-ms['dropoff_arrival'],30)

    def test_30_default_budgets_and_legacy_meaning_untouched(self):
        self.assertNotIn('COMBINED',METHODS)
        for data in self.inputs.values():
            self.assertEqual(data['original']['limits']['wall_seconds'],30)
            self.assertEqual(data['original']['limits']['max_events'],10000)

    def test_31_full_candidate_is_unverified_when_baseline_failed(self):
        g=self.g('landing_four','VERTICAL_ONLY')
        self.assertEqual(g['execution_status'],'EXECUTION_COMPLETE')
        self.assertTrue(g['execution']['declared_model_constraints_satisfied'])
        self.assertEqual(g['classification'],'UNVERIFIED');self.assertIsNone(g['comparison'])
        self.assertNotEqual(self.g('landing_four','BASELINE')['metrics']['coverage'],'FULL')

    def test_32_original_failed_encoding_is_retained(self):
        old=read(ROOT/'frozen-inputs/remote_twenty.json');actual=study(old['original'],old['request'],old['sources'])
        self.assertEqual(actual['status'],'UNVERIFIED')
        self.assertEqual(actual['reasons'][0]['code'],'STATIONARY_MOTION')
        self.assertNotEqual(digest(old['original']),self.inputs['remote_twenty']['raw_input_fingerprint'])

    def test_33_encoding_revision_did_not_tune_physical_parameters(self):
        proofs=read(ROOT/'encoding-amendment-proof.json')
        self.assertEqual(len(proofs),2)
        for p in proofs:
            self.assertTrue(p['all_physical_parameters_and_human_truth_unchanged'])
            self.assertLess(p['max_node_roundoff_correction_m'],1e-6)


if __name__=='__main__':unittest.main()
