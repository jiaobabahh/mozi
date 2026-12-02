import copy
import math
import unittest
from algorithms.trajectory_conflicts import digest
from backend.combined_deconfliction import study,MODES,CATALOG
from experiments.combined_fixtures import fixture,seal,load_sources,TRUTH
from experiments.fixed_plan_pair_audit import audit_pairs


class CombinedTests(unittest.TestCase):
    def run_case(self,name='both_effective'):
        p,r,q,s,l=fixture(name);return study(p,r,q,s,l)

    def classes(self,name):return [self.run_case(name)['groups'][k]['classification'] for k in MODES]

    def test_archived_controls_are_actual_pinned_two_seconds_point_eight(self):
        sources=load_sources()
        for key,entry in CATALOG.items():self.assertEqual(digest(sources[key]['artifact']),entry['content'])
        r=self.run_case();stagger=r['groups']['STAGGER_ONLY'];speed=r['groups']['SPEED_ONLY']
        self.assertEqual(stagger['candidate']['start_offsets_by_task']['TA1'],2)
        self.assertEqual(speed['candidate']['speed_by_task']['TA1']['scale'],.8)
        self.assertFalse(stagger['source_provenance'][0]['legacy_pass_transferred'])

    def test_stagger_only_beats_speed_in_short_fast_case(self):
        self.assertEqual(self.classes('stagger_wins'),['REJECTED','PASS','REJECTED','PASS'])
        r=self.run_case('stagger_wins');m=r['groups']['SPEED_ONLY']['metrics']['known_minima']['horizontal_m']['value']
        self.assertAlmostEqual(m,TRUTH['expected_trajectory_clearance']['stagger_wins']['speed_min'],delta=.002)

    def test_speed_only_beats_wait_in_long_slow_case(self):
        self.assertEqual(self.classes('speed_wins'),['REJECTED','REJECTED','PASS','PASS'])

    def test_both_work_but_combined_costs_more_delivery_time(self):
        r=self.run_case();self.assertEqual([r['groups'][k]['classification'] for k in MODES],['REJECTED','PASS','PASS','PASS'])
        delays=[r['groups'][k]['metrics']['task_timing'][0]['delivery_delta_seconds'] for k in MODES]
        self.assertEqual(delays,[0,2,5,7])
        self.assertEqual([r['groups'][k]['metrics']['declared_wait_seconds'] for k in MODES],[0,2,0,2])
        self.assertEqual([r['groups'][k]['metrics']['actual_flight_seconds_to_stop'] for k in MODES],[80,80,90,90])

    def test_combo_can_clear_when_neither_single_can(self):
        self.assertEqual(self.classes('combo_only'),['REJECTED','REJECTED','REJECTED','PASS'])
        m=self.run_case('combo_only')['groups']['COMBINED']['metrics']['known_minima']['horizontal_m']['value']
        self.assertAlmostEqual(m,16/math.sqrt(1.64),delta=.002)

    def test_combined_still_conflicts(self):
        r=self.run_case('still_conflict');c=r['groups']['COMBINED']
        self.assertEqual(c['classification'],'REJECTED');self.assertGreater(c['metrics']['remaining_events'],0)

    def test_third_party_new_event_rejected(self):
        c=self.run_case('third_party')['groups']['COMBINED']
        self.assertEqual(c['classification'],'REJECTED');self.assertIn(['A','C'],c['comparison']['new_event_pairs'])

    def test_combined_deadline_failure_preserves_delivery_fact(self):
        r=self.run_case('deadline')
        self.assertEqual([r['groups'][k]['classification'] for k in MODES],['REJECTED','PASS','PASS','REJECTED'])
        c=r['groups']['COMBINED'];self.assertEqual(c['execution_status'],'FAILED')
        order=next(x for x in c['execution']['order_results'] if x['order_id']=='OA1')
        self.assertEqual((order['state'],order['delivered_at'],order['late_delivered']),('DELIVERED',98,True))
        self.assertEqual(c['metrics']['on_time_orders'],1)

    def test_combined_resource_collisions_not_silently_queued(self):
        for name in ('landing_conflict','pad_conflict'):
            r=self.run_case(name);self.assertEqual([r['groups'][k]['classification'] for k in MODES],['PASS','PASS','PASS','REJECTED'])
            c=r['groups']['COMBINED'];self.assertEqual(c['execution_status'],'FAILED')
            denied=[x for x in c['execution']['resource_ledger'] if x['status']=='DENIED']
            self.assertTrue(denied);self.assertTrue(all(x['time']==123 for x in denied))
            self.assertFalse(c['metrics']['resource_ledger_complete']);self.assertIsNone(c['metrics']['remaining_events'])

    def test_wait_capacity_not_unlimited(self):
        self.assertEqual(self.classes('wait_capacity'),['REJECTED']*4)

    def test_strict_successor_not_repaired(self):
        r=self.run_case('chain_combo_fail');self.assertEqual([r['groups'][k]['classification'] for k in MODES],['PASS','PASS','PASS','REJECTED'])
        c=r['groups']['COMBINED'];self.assertEqual(c['execution']['coverage_status'],'NOT_EXECUTED')
        self.assertEqual(c['reasons'][0]['code'],'DEPENDENCY_NOT_READY')

    def test_valid_chain_retains_energy_and_task_start(self):
        r=self.run_case('chain_ok');self.assertEqual([r['groups'][k]['classification'] for k in MODES],['PASS']*4)
        c=r['groups']['COMBINED'];self.assertEqual(c['execution']['milestones']['TA2']['task_start'],130)
        self.assertAlmostEqual(c['execution']['energy_balance']['A']['final_percent'],48.8)
        self.assertEqual(c['candidate']['start_offsets_by_task']['TA2'],0)  # read wait_first, not an invented propagated delay

    def test_locked_charge_cannot_move(self):
        r=self.run_case('charge_locked');self.assertEqual([r['groups'][k]['classification'] for k in MODES],['PASS','REJECTED','REJECTED','REJECTED'])
        original=fixture('charge_locked')[0]['tasks'];charge=next(t['charge'] for t in original if t['id']=='TA2')
        self.assertEqual(r['groups']['COMBINED']['candidate']['charge_windows_by_task']['TA2'],charge)

    def test_gap_speed_and_binding_unknown_are_not_zero_risk(self):
        for name in ('gap','speed_evidence','bad_fingerprint'):
            r=self.run_case(name);self.assertEqual(r['status'],'UNVERIFIED')
            self.assertTrue(all(v['classification']=='UNVERIFIED' and v['metrics'] is None for v in r['groups'].values()))
            self.assertTrue(all(v['reasons'] for v in r['groups'].values()))

    def test_duplicate_and_preapplied_controls_refused(self):
        r=self.run_case('duplicate');self.assertEqual(r['groups']['COMBINED']['reasons'][0]['code'],'DUPLICATE_CONTROL')
        p,res,q,s,l=fixture();q['already_applied_components']=['STAGGER'];seal(q)
        r=study(p,res,q,s,l);self.assertEqual(r['groups']['COMBINED']['classification'],'UNVERIFIED')
        self.assertEqual(r['groups']['SPEED_ONLY']['classification'],'PASS')

    def test_order_contract_and_independent_wrong_absolute_example(self):
        self.assertEqual(41+2+20/.8,68)
        self.assertEqual((41+20/.8)+2,68)  # valid relative transforms commute
        self.assertNotEqual((41+2+20)/.8,68)  # illegal absolute-time scaling would give78.75
        r=self.run_case('wrong_order');self.assertEqual(r['groups']['COMBINED']['reasons'][0]['code'],'ORDER_UNSUPPORTED')

    def test_unknown_growth_is_not_silently_rounded(self):
        r=self.run_case('unknown_growth');base=r['groups']['BASELINE']['metrics'];c=r['groups']['COMBINED']
        self.assertEqual(base['unknown_pair_seconds'],0);self.assertGreater(c['metrics']['unknown_pair_seconds'],0)
        self.assertEqual(c['classification'],'UNVERIFIED');self.assertEqual(c['execution_status'],'UNVERIFIED')

    def test_no_intervention_needed_but_combination_can_create_conflict(self):
        r=self.run_case('already_safe');self.assertEqual([r['groups'][k]['classification'] for k in MODES],['PASS','PASS','PASS','REJECTED'])
        self.assertEqual(r['groups']['BASELINE']['metrics']['remaining_events'],0)
        self.assertGreater(r['groups']['COMBINED']['comparison']['new_event_count'],0)

    def test_every_plan_shares_parent_and_inventory_no_service_scaling(self):
        p,r,q,s,l=fixture();value=study(p,r,q,s,l)
        for v in value['groups'].values():
            c=v['candidate'];self.assertEqual(c['parent_plan_fingerprint'],q['parent_plan_fingerprint'])
            self.assertEqual(c['resource_model_fingerprint'],q['resource_fingerprint'])
            self.assertTrue(all(x['seconds']==30 for x in v['execution']['service_checks']))
            motion=v['execution']['execution_model']['task_motion_evidence']['TA1']['node_mapping']
            source=next(t for t in p['tasks'] if t['id']=='TA1')['motion_knots']
            self.assertEqual([x['position'] for x in motion],[x['position'] for x in source])

    def test_corrupted_prior_candidate_is_not_accepted_as_real_source(self):
        p,r,q,s,l=fixture();s['wait_both']['artifact']['candidate']['wait_seconds_by_task']['TA1']=9
        v=study(p,r,q,s,l)
        self.assertEqual(v['groups']['STAGGER_ONLY']['reasons'][0]['code'],'SOURCE_ARTIFACT_MISMATCH')
        self.assertEqual(v['groups']['SPEED_ONLY']['classification'],'PASS')

    def test_wrong_owner_mapping_refused(self):
        p,r,q,s,l=fixture();q['task_map']={'TA1':'TB1','TB1':'TA1'};seal(q)
        v=study(p,r,q,s,l)
        self.assertEqual(v['groups']['COMBINED']['reasons'][0]['code'],'CONTROL_OWNERSHIP')

    def test_metrics_not_full_cost_on_partial_execution(self):
        c=self.run_case('landing_conflict')['groups']['COMBINED']
        self.assertIsNone(c['metrics']['resource_pool_delta_unit_seconds'])
        self.assertIsNone(c['metrics']['modeled_drain_change_percentage_points'])
        self.assertFalse(c['metrics']['full_cost_comparison_available'])

    def test_budgets_abort_without_relaxation(self):
        r=self.run_case('event_budget');self.assertEqual([r['groups'][k]['classification'] for k in MODES],['ABORTED']*4)
        p,res,q,s,l=fixture();l['wall_seconds']=120
        self.assertEqual(study(p,res,q,s,l)['reasons'][0]['code'],'INVALID_LIMITS')

    def test_determinism_readonly_and_source_reordering(self):
        p,res,q,s,l=fixture();original=copy.deepcopy((p,res,q,s,l));m={};a=study(p,res,q,s,l,measurements=m)
        self.assertEqual(a,study(p,res,q,s,l));self.assertEqual((p,res,q,s,l),original)
        p['tasks'].reverse();p['drones'].reverse();q['task_map']=dict(reversed(list(q['task_map'].items())))
        self.assertEqual(a,study(p,res,q,s,l));self.assertGreater(m['COMBINED']['candidate']['detector_seconds'],0)

    def test_five_fleet_all_pairs(self):
        r=self.run_case('five');self.assertEqual(r['groups']['COMBINED']['metrics']['pairs_detected'],10)

    def test_twenty_all_four_groups_full_chains_and_190_pairs(self):
        p,r,q,s,l=fixture('twenty');value=study(p,r,q,s,l)
        self.assertEqual([value['groups'][k]['classification'] for k in MODES],['REJECTED','PASS','PASS','PASS'])
        for group in value['groups'].values():
            a=group['execution'];self.assertEqual(len(a['order_results']),40)
            self.assertEqual(group['metrics']['completed_tasks'],40);self.assertEqual(group['metrics']['uncompleted_tasks'],0)
            self.assertEqual(len(a['executed_reservations']),140);self.assertEqual(len(a['resource_ledger']),440)
            audit=audit_pairs(a,p['detector_config'],end=280);self.assertEqual(audit['status'],'PASS');self.assertEqual(audit['pair_count'],190)


if __name__=='__main__':unittest.main()
