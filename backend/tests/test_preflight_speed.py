import copy
import math
import unittest
from algorithms.preflight_speed import study, bindings, canonical, known_minima
from algorithms.trajectory_conflicts import digest, Config, Sample, detect
from experiments.speed_adjustment_fixtures import fixture, candidates, bind, TRUTH
from experiments.conflict_quality import geographic


class SpeedAdjustmentTests(unittest.TestCase):
    def run_case(self, name='crossing', **kwargs):
        p, c, cfg = fixture(name)
        return study(p, cfg, c, **kwargs)

    def test_original_crossing_and_analytic_minima(self):
        r = self.run_case(); a = r['baseline']['analysis']
        self.assertEqual(len(a['events']), 2)
        self.assertEqual([round(e['minimum']['time'], 4) for e in a['events']], [51, 101])
        self.assertAlmostEqual(r['baseline']['known_minima']['distance_3d_m']['value'], 0, places=5)

    def test_slowing_clears_and_least_cost_selects_point_eight(self):
        r = self.run_case(); c = next(c for c in r['candidates'] if c['id'] == r['selected_candidate_id'])
        self.assertEqual(r['status'], 'TRAJECTORY_ACCEPTABLE'); self.assertEqual(c['scales_by_drone']['A'], .8)
        self.assertEqual(c['analysis']['events'], []); self.assertEqual(c['analysis']['unknown'], [])
        self.assertAlmostEqual(c['known_minima']['horizontal_m']['value'], TRUTH['outbound_min_at_f08'], places=5)
        self.assertEqual(c['comparison']['eliminated_event_count'], 2)

    def test_already_staggered_requires_no_intervention(self):
        r = self.run_case('already_staggered')
        self.assertEqual(r['status'], 'NO_ADJUSTMENT_NEEDED'); self.assertIsNone(r['selected_candidate_id'])

    def test_third_party_new_event_is_not_selected(self):
        r = self.run_case('third_party'); c = r['candidates'][0]
        self.assertEqual(r['status'], 'NO_ACCEPTABLE_CANDIDATE')
        self.assertIn(['A','C'], c['comparison']['new_event_pairs'])
        event = next(e for e in c['analysis']['events'] if tuple(e['pair']) == ('A','C'))
        self.assertAlmostEqual(event['min_horizontal_m'], 8, places=5)
        self.assertLessEqual(event['start'], 53.5); self.assertGreaterEqual(event['end'], 53.5)

    def test_point_nine_still_conflicts(self):
        r = self.run_case('remaining'); c = r['candidates'][0]
        self.assertEqual(c['status'], 'TRAJECTORY_REJECTED')
        self.assertGreater(len(c['analysis']['events']), 0)
        self.assertAlmostEqual(c['known_minima']['horizontal_m']['value'], TRUTH['outbound_min_at_f09'], places=5)

    def test_deadline_missed_even_when_conflicts_clear(self):
        c = self.run_case('deadline')['candidates'][0]; a = c['costs'][0]
        self.assertEqual(c['analysis']['events'], []); self.assertTrue(a['original_on_time']); self.assertFalse(a['candidate_on_time'])
        self.assertEqual(c['status'], 'TRAJECTORY_REJECTED'); self.assertAlmostEqual(a['delivery_delay_seconds'], 5)

    def test_successor_not_silently_shifted(self):
        c = self.run_case('dependency')['candidates'][0]
        dep = c['costs'][0]['dependent_tasks'][0]
        self.assertEqual(dep['fixed_start_at'], 120); self.assertEqual(dep['status'], 'FAIL')
        self.assertEqual(c['status'], 'TRAJECTORY_REJECTED')

    def test_unknown_successor_stays_unverified(self):
        c = self.run_case('missing_dependency')['candidates'][0]
        self.assertEqual(c['status'], 'UNVERIFIED'); self.assertIsNone(c['costs'][0]['dependent_tasks'][0]['fixed_start_at'])

    def test_hand_milestones_and_services_not_scaled(self):
        p, c, cfg = fixture('crossing'); c = [v for v in c if v['scales_by_drone']['A'] == .8]
        r = study(p, cfg, c)['candidates'][0]; line = r['timelines']['A']
        for key, value in TRUTH['f08_milestones'].items():
            self.assertAlmostEqual(line['milestones'][key]['candidate_time'], value, places=7)
        for edge in line['edge_evidence']:
            self.assertAlmostEqual(edge['candidate_seconds'], edge['original_seconds']/(.8 if edge['kind'] == 'FLIGHT' else 1))
        self.assertEqual(line['milestones']['pickup_complete']['candidate_time']-line['milestones']['pickup_start']['candidate_time'], 30)
        self.assertEqual(line['milestones']['delivered_at']['candidate_time']-line['milestones']['dropoff_arrival']['candidate_time'], 30)

    def test_landing_window_changes_but_capacity_not_assumed(self):
        c = next(v for v in self.run_case()['candidates'] if v.get('scales_by_drone',{}).get('A') == .8)
        land = c['costs'][0]['resource_window_changes'][1]
        self.assertEqual(land['original'], [111,112]); self.assertEqual(land['candidate'], [121,122])
        self.assertEqual(land['capacity_check'], 'UNVERIFIED')

    def test_illegal_factors_and_binding_refused(self):
        p, c, cfg = fixture()
        for v in (0, -.2, .6, 1.1, True, float('nan')):
            bad = copy.deepcopy(c[:1]); bad[0]['scales_by_drone']['A'] = v
            r = study(p, cfg, bad)
            self.assertIsNone(r['selected_candidate_id'])
            self.assertNotEqual(r['status'], 'TRAJECTORY_ACCEPTABLE')
            if r['candidates']:
                self.assertNotEqual(r['candidates'][0]['status'], 'TRAJECTORY_ACCEPTABLE')
        c[0]['parent_plan_fingerprint'] = 'wrong'
        self.assertEqual(study(p,cfg,c[:1])['candidates'][0]['reasons'][0]['code'], 'CANDIDATE_BINDING')

    def test_input_fingerprint_is_not_repaired(self):
        p,c,cfg=fixture();p['missions'][0]['nodes'][0]['position'][0] += .0001
        r=study(p,cfg,c);self.assertEqual(r['reasons'][0]['code'],'BINDING_MISMATCH')

    def test_gap_break_fault_do_not_retime(self):
        for name in ('gap','break','fault'):
            r=self.run_case(name);self.assertIsNone(r['selected_candidate_id'])
            self.assertTrue(all(c['status']=='UNVERIFIED' and 'timelines' not in c for c in r['candidates']))
            self.assertTrue(r['baseline']['analysis']['unknown'])

    def test_derived_gap_cannot_hide_as_improvement(self):
        r=self.run_case('expanded_gap');c=r['candidates'][0]
        self.assertEqual(r['baseline']['analysis']['unknown'],[])
        self.assertGreater(c['comparison']['unknown_pair_seconds_change'],0)
        self.assertNotEqual(c['status'],'TRAJECTORY_ACCEPTABLE')

    def test_all_source_coordinates_retained_exactly(self):
        p,c,cfg=fixture();before=copy.deepcopy((p,c));r=study(p,cfg,c)
        for candidate in r['candidates']:
            for m in p['missions']:
                mapping=candidate['timelines'][m['drone_id']]['node_mapping']
                self.assertEqual([(n['id'],n['position']) for n in m['nodes']],[(n['node_id'],n['position']) for n in mapping])
        self.assertEqual((p,c),before)

    def test_identity_factor_exact_times_and_distance_energy(self):
        r=self.run_case();c=next(c for c in r['candidates'] if c['scales_by_drone']['A']==1)
        self.assertEqual(c['analysis'],r['baseline']['analysis'])
        for x in c['costs']:
            self.assertAlmostEqual(x['path_distance_enu_m'],400,places=5)
            self.assertAlmostEqual(x['model_distance_drain_percentage_points'],.6,places=7)
            self.assertEqual(x['model_energy_change_percentage_points'],0);self.assertIsNone(x['wh'])

    def test_duplicate_reverse_time_and_zero_flight_rejected(self):
        for kind in ('duplicate','reverse','zero'):
            p,c,cfg=fixture();nodes=p['missions'][0]['nodes']
            if kind=='zero':next(n for n in nodes if n['time']==43)['position']=copy.deepcopy(next(n for n in nodes if n['time']==41)['position'])
            else:nodes[1]['time']=0 if kind=='duplicate' else -1
            bind(p);c=candidates(p)
            self.assertNotEqual(study(p,cfg,c)['status'],'TRAJECTORY_ACCEPTABLE')

    def test_horizon_preserves_no_clipping(self):
        r=self.run_case('window');c=r['candidates'][0]
        self.assertEqual(c['status'],'TRAJECTORY_REJECTED');self.assertEqual(c['reasons'][0]['code'],'OUTSIDE_WINDOW')

    def test_budget_and_candidate_limit(self):
        p,c,cfg=fixture();r=study(p,cfg,c,wall_seconds=1e-10)
        self.assertIsNone(r['selected_candidate_id']);self.assertEqual(r['reasons'][0]['code'],'WALL_BUDGET')
        with self.assertRaises(ValueError):study(p,cfg,c*5)
        with self.assertRaises(ValueError):study(p,cfg,c,wall_seconds=120)

    def test_determinism_and_semantic_reordering(self):
        p,c,cfg=fixture();a=study(p,cfg,c);self.assertEqual(a,study(p,cfg,c))
        p['missions'].reverse();c.reverse();self.assertEqual(a,study(p,cfg,c))

    def test_twenty_all_pairs_and_known_time_covered(self):
        r=self.run_case('twenty');a=r['baseline']['analysis']
        self.assertEqual(a['stats']['candidate_pairs'],190)
        self.assertEqual(a['stats']['known_pair_seconds'],190*150)
        self.assertEqual(a['stats']['unknown_pair_seconds'],0)
        self.assertIsNotNone(r['selected_candidate_id'])

    def test_partial_minima_never_imply_known_coverage(self):
        tracks={'A':[Sample(0,1,geographic(0,0,100),'P','S'),Sample(10,2,geographic(100,0,100),'P','S')],
                'B':[Sample(0,1,geographic(50,0,100),'P','S'),Sample(10,2,geographic(50,0,100),'P','S')]}
        cfg=Config(0,0,10,5,20,200)
        mins=known_minima(tracks,cfg,0,10,float('inf'))
        self.assertAlmostEqual(mins['horizontal_m']['value'],0,places=5)
        self.assertAlmostEqual(mins['horizontal_m']['time'],5,places=5)

    def test_never_claims_complete_execution(self):
        r=self.run_case();self.assertEqual(r['execution_verification'],'UNVERIFIED')
        self.assertFalse(r['full_delivery_resimulation']);self.assertNotIn('COMPLETE',str(r['status']))

    def test_decimal_factor_does_not_create_near_duplicate_checkpoints(self):
        r=self.run_case();c=next(c for c in r['candidates'] if c.get('scales_by_drone',{}).get('A')==.7)
        self.assertEqual(c['analysis']['unknown'],[])
        self.assertEqual(c['status'],'TRAJECTORY_ACCEPTABLE')
        point=next(n for n in c['timelines']['A']['node_mapping'] if n['original_time']==55)
        self.assertEqual(point['candidate_time'],61.)  # 41+14/0.7 exactly61; no accumulated drift.

    def test_unknown_fields_and_real_history_not_silently_adapted(self):
        for field in ('tasks','source_kind'):
            p,c,cfg=fixture()
            if field=='tasks':p[field]=[{'unmodeled':'second task'}]
            else:p[field]='REAL_HISTORY'
            r=study(p,cfg,c);self.assertEqual(r['status'],'UNVERIFIED');self.assertIsNone(r['baseline'])

    def test_independent_pair_decomposition_all_twenty(self):
        from experiments.run_speed_adjustment import pair_audit
        p,c,cfg=fixture('twenty');r=study(p,cfg,c)
        chosen=next(v for v in r['candidates'] if v['id']==r['selected_candidate_id'])
        a=pair_audit(chosen['tracks'],chosen['analysis'],cfg,start=0,end=150)
        self.assertEqual(a['status'],'PASS');self.assertEqual(len(a['pairs']),190)
        self.assertEqual(len({tuple(v['pair']) for v in a['pairs']}),190)


if __name__=='__main__':unittest.main()
