"""Independent arithmetic and negative controls; no expected values from replay."""
import copy
import math
import unittest

from algorithms.trajectory_conflicts import digest
from backend import unified_deconfliction as u
from experiments.unified_fixtures import fixture, DECLARATION, VALIDATION
from experiments.fixed_plan_pair_audit import audit_pairs


class UnifiedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs={};cls.results={}
        for name in ('stagger_wins','speed_wins','vertical_wins','pair_combo','already_safe',
                     'chain','chain_early','deadline','third_new','waiting_capacity','low_energy',
                     'gap','unknown_motion','event_budget','twenty_forty'):
            x,q,s=fixture(name);cls.inputs[name]=(x,q,s);cls.results[name]=u.study(x,q,s)

    def group(self,name,method):return self.results[name]['groups'][method]
    def reseal(self,q):q['payload_fingerprint']=u.fingerprint(q);return q
    def changed_request(self,mutate):
        x,q,s=copy.deepcopy(self.inputs['stagger_wins']);mutate(q);self.reseal(q);return u.study(x,q,s)

    def test_eight_explicit_modes_without_legacy_combined_rename(self):
        self.assertEqual(len(u.METHODS),8);self.assertNotIn('COMBINED',u.METHODS)
        self.assertEqual(list(self.results['chain']['groups']),list(u.METHODS))

    def test_shared_frozen_input_and_model_all_groups(self):
        r=self.results['chain'];self.assertEqual(len({g['input_fingerprint'] for g in r['groups'].values()}),1)
        self.assertEqual(len({g['energy_model_fingerprint'] for g in r['groups'].values()}),1)

    def test_stagger_beats_speed_on_short_fast_crossing(self):
        self.assertEqual(self.group('stagger_wins','STAGGER_ONLY')['classification'],'FEASIBLE')
        self.assertEqual(self.group('stagger_wins','SPEED_ONLY')['classification'],'INFEASIBLE')
        self.assertAlmostEqual(self.group('stagger_wins','STAGGER_ONLY')['metrics']['known_minima']['horizontal_m']['value'],math.sqrt(200),places=3)

    def test_speed_beats_stagger_on_slow_long_crossing(self):
        self.assertEqual(self.group('speed_wins','STAGGER_ONLY')['classification'],'INFEASIBLE')
        self.assertEqual(self.group('speed_wins','SPEED_ONLY')['classification'],'FEASIBLE')

    def test_vertical_clears_case_both_other_single_rules_fail(self):
        self.assertEqual(self.group('vertical_wins','VERTICAL_ONLY')['classification'],'FEASIBLE')
        for key in ('STAGGER_ONLY','SPEED_ONLY'):self.assertEqual(self.group('vertical_wins',key)['classification'],'INFEASIBLE')

    def test_two_rule_complementarity(self):
        for key in ('STAGGER_ONLY','SPEED_ONLY'):self.assertEqual(self.group('pair_combo',key)['classification'],'INFEASIBLE')
        self.assertEqual(self.group('pair_combo','STAGGER_SPEED')['classification'],'FEASIBLE')

    def test_service_not_scaled_and_wait_applied_once(self):
        m=self.group('chain','COMBINED_ALL')['execution']['milestones']['T-A']
        self.assertEqual(m['task_start'],12);self.assertEqual(m['pickup_complete']-m['task_start'],30)
        self.assertAlmostEqual(m['delivered_at']-m['dropoff_arrival'],30)
        self.assertAlmostEqual(m['first_airborne_motion'],43)
        q=(110-(math.hypot(6378137+100,100)-6378137))/10
        self.assertAlmostEqual(m['delivered_at'],91+2+5+2*q,places=7)
        self.assertAlmostEqual(m['station_arrival'],111+2+10+4*q,places=7)

    def test_same_horizontal_route_and_all_nodes_retained(self):
        row=self.results['chain']['groups'];a=row['VERTICAL_ONLY']['execution']['motion_evidence']['T-A']['nodes']
        for key in ('STAGGER_VERTICAL','SPEED_VERTICAL','COMBINED_ALL'):
            b=row[key]['execution']['motion_evidence']['T-A']['nodes']
            self.assertEqual([(n['id'],n['position']) for n in a],[(n['id'],n['position']) for n in b])
            self.assertEqual(row[key]['execution']['node_check']['observed'],row[key]['execution']['node_check']['expected'])

    def test_vertical_speeds_not_rescaled(self):
        for name in ('VERTICAL_ONLY','SPEED_VERTICAL','COMBINED_ALL'):
            edges=self.group('chain',name)['execution']['motion_evidence']['T-A']['phase_segments']
            for e in edges:
                if e['kind'] in ('CLIMB','DESCENT'):
                    self.assertAlmostEqual(abs(e['end_position'][2]-e['start_position'][2])/(e['end']-e['start']),10,places=6)

    def test_energy_same_scope_and_not_double_distance(self):
        a=self.group('chain','BASELINE')['execution']['synthetic_energy_accounting']['A']
        b=self.group('chain','SPEED_ONLY')['execution']['synthetic_energy_accounting']['A']
        self.assertAlmostEqual(a['total_pp'],b['total_pp'],places=9)
        c=self.group('chain','COMBINED_ALL')['execution']['synthetic_energy_accounting']['A']
        up=2*(110-(math.hypot(6378137+100,100)-6378137))
        self.assertAlmostEqual(c['total_pp']-a['total_pp'],up*(.02+.01),places=7)
        self.assertIsNone(self.group('chain','COMBINED_ALL')['metrics']['wh'])

    def test_deadline_fact_remains_delivered(self):
        g=self.group('deadline','STAGGER_SPEED');self.assertEqual(g['classification'],'INFEASIBLE')
        a=next(o for o in g['execution']['order_results'] if o['order_id']=='O-A')
        self.assertEqual(a['state'],'DELIVERED');self.assertTrue(a['late_delivered']);self.assertAlmostEqual(a['delivered_at'],98)
        self.assertEqual(g['execution_status'],'EXECUTION_COMPLETE')

    def test_resource_failure_not_zero_work_feasibility(self):
        for g in self.results['waiting_capacity']['groups'].values():
            self.assertEqual(g['classification'],'INFEASIBLE');self.assertNotEqual(g['execution']['coverage_status'],'FULL')
            self.assertIsNone(g['metrics']['conflicts']);self.assertFalse(g['metrics']['resource_ledger_complete'])

    def test_low_energy_not_rescued_by_zero_vertical_cost(self):
        for g in self.results['low_energy']['groups'].values():self.assertEqual(g['classification'],'INFEASIBLE')

    def test_fixed_successor_not_silently_delayed(self):
        a=self.group('chain_early','STAGGER_SPEED');self.assertEqual(a['classification'],'INFEASIBLE')
        self.assertIn('DEPENDENCY_NOT_READY',{x['code'] for x in a['reasons']})
        for name in u.METHODS:
            row=self.group('chain',name)['execution']['milestones']['T-A2'];self.assertEqual(row['task_start'],130)

    def test_unknown_not_safe(self):
        for g in self.results['unknown_motion']['groups'].values():self.assertNotEqual(g['classification'],'FEASIBLE')

    def test_gap_not_repaired(self):
        for g in self.results['gap']['groups'].values():self.assertEqual(g['classification'],'UNVERIFIED')

    def test_budget_preserved(self):
        for g in self.results['event_budget']['groups'].values():
            self.assertEqual(g['classification'],'ABORTED');self.assertLessEqual(g['execution'].get('processed_events',0),5)

    def test_third_party_rechecked(self):
        g=self.group('third_new','VERTICAL_ONLY');self.assertEqual(g['classification'],'INFEASIBLE')
        self.assertGreater(g['comparison']['new_event_count'],0)
        self.assertEqual(g['metrics']['pairs'],3)

    def test_complete_does_not_mean_feasible(self):
        g=self.group('vertical_wins','BASELINE');self.assertEqual(g['execution_status'],'EXECUTION_COMPLETE')
        self.assertEqual(g['classification'],'INFEASIBLE')

    def test_actual_inventory_reference_all_full_groups(self):
        for g in self.results['chain']['groups'].values():
            self.assertTrue(g['metrics']['resource_ledger_complete'])
            self.assertEqual(g['execution']['executed_resource_reference']['status'],'PASS')

    def test_twenty_forty_covers_every_chain_and_pair(self):
        for key,g in self.results['twenty_forty']['groups'].items():
            self.assertEqual(g['metrics']['completed_tasks'],40,(key,g['reasons']))
            self.assertEqual(g['metrics']['pairs'],190);self.assertTrue(g['metrics']['resource_ledger_complete'])
        # Secondary A2/B2 is not authorized for vertical adjustment: its contacts remain.
        self.assertEqual(self.group('twenty_forty','VERTICAL_ONLY')['classification'],'INFEASIBLE')

    def test_independent_pair_enumeration(self):
        g=self.group('chain','COMBINED_ALL')['execution'];p=self.inputs['chain'][0]['plan']
        self.assertEqual(audit_pairs(g,p['detector_config'],end=p['window']['end'])['status'],'PASS')

    def test_duplicate_application_rejected(self):
        r=self.changed_request(lambda q:q.update(already_applied_components=['STAGGER']))
        self.assertEqual(r['status'],'UNVERIFIED');self.assertEqual(r['reasons'][0]['code'],'DUPLICATE_CONTROL')

    def test_unsupported_order_not_silently_swapped(self):
        r=self.changed_request(lambda q:q.update(composition_order=list(reversed(u.ORDER))))
        self.assertEqual(r['status'],'UNSUPPORTED')

    def test_parent_fingerprint_mismatch(self):
        r=self.changed_request(lambda q:q.update(parent_input_fingerprint='wrong'))
        self.assertEqual(r['status'],'UNVERIFIED');self.assertEqual(r['reasons'][0]['code'],'INPUT_BINDING_MISMATCH')

    def test_missing_model_parameter_never_defaulted(self):
        r=self.changed_request(lambda q:q['energy_model'].pop('climb_pp_per_m'))
        self.assertEqual(r['status'],'UNVERIFIED')

    def test_source_pin_not_forged(self):
        x,q,s=copy.deepcopy(self.inputs['chain']);s['speed']['file_sha256']='wrong'
        r=u.study(x,q,s);self.assertEqual(r['status'],'UNVERIFIED')
        self.assertEqual(r['reasons'][0]['code'],'SOURCE_ARTIFACT_MISMATCH')

    def test_missing_task_chain_map_not_truncated(self):
        r=self.changed_request(lambda q:q['task_map'].pop('T-A'))
        self.assertEqual(r['status'],'UNVERIFIED')

    def test_repeat_and_input_readonly(self):
        x,q,s=self.inputs['chain'];before=digest([x,q,s]);r=u.study(x,q,s)
        self.assertEqual(before,digest([x,q,s]));self.assertEqual(digest(r),digest(self.results['chain']))

    def test_input_list_order_is_semantically_stable(self):
        x,q,s=copy.deepcopy(self.inputs['chain'])
        for key in ('drones','tasks','orders'):x['plan'][key].reverse()
        self.assertEqual(digest(u.study(x,q,s)),digest(self.results['chain']))

    def test_heldout_parameters_predeclared_without_tuning(self):
        self.assertEqual(len(VALIDATION),3);self.assertTrue(DECLARATION['no_tuning_after_validation'])
        self.assertEqual(DECLARATION['energy_parameters']['climb_pp_per_m'],.02)

    def test_originally_safe_baseline_not_forced_to_intervene(self):
        self.assertEqual(self.group('already_safe','BASELINE')['classification'],'FEASIBLE')

    def test_only_stagger_single_rule_with_manual_reserve(self):
        x,q,s=fixture('only_stagger_reserve');r=u.study(x,q,s)
        # Horizontal80m*1.5pp/km=0.12pp; reserve25, initial25.3.
        # Vertical~40m adds~0.6pp and cannot fit, without changing any group input.
        self.assertEqual(r['groups']['STAGGER_ONLY']['classification'],'FEASIBLE')
        for k in ('SPEED_ONLY','VERTICAL_ONLY'):self.assertEqual(r['groups'][k]['classification'],'INFEASIBLE')

    def test_only_speed_single_rule_with_manual_reserve(self):
        x,q,s=fixture('only_speed_reserve_corrected');r=u.study(x,q,s)
        # Horizontal400m consumes~0.6pp;25.7-0.6>25 but subtracting0.6 more fails.
        self.assertEqual(r['groups']['SPEED_ONLY']['classification'],'FEASIBLE')
        for k in ('STAGGER_ONLY','VERTICAL_ONLY'):self.assertEqual(r['groups'][k]['classification'],'INFEASIBLE')


if __name__=='__main__':unittest.main()
