"""Research statistics over real frozen benchmark results, never live services."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from backend.delivery_benchmark import BenchmarkScenario, create_comparison, digest, evaluate_strategy
from backend.delivery_scenarios import example_document
from backend.delivery_store import DeliveryStore
from experiments.algorithm_research import (
    BEHAVIOR_KEYS, analyze, decision_evidence, delivered_jobs, describe,
    effective_fingerprint, outcome_metrics, pair_results, validate_comparison,
)
from experiments.run_algorithm_research import generate_outputs, run_research, trial_specs
from experiments.verify_algorithm_research import database_snapshot, verify_archive

ROOT = Path(__file__).resolve().parents[2]


def entry(report, role='main', family='small', repetition=0):
    return {'report': report, 'role': role, 'family': family, 'repetition': repetition}


def reseal(report):
    """Unit fixtures only: represent altered but internally hashed evidence."""
    report['scenario_fingerprint'] = digest(report['document'])
    report['seed'] = report['document']['document']['seed']
    for r in report['result']:
        r['seed'] = report['seed']
        r['scenario_fingerprint'] = report['scenario_fingerprint']
        r['result_fingerprint'] = digest({k: r[k] for k in BEHAVIOR_KEYS})
    return report


class AlgorithmResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.store = DeliveryStore(Path(cls.directory.name) / 'fixtures.sqlite3')
        cls.document = json.loads((ROOT / 'docs/distance_eta_tradeoff.json').read_text(encoding='utf8'))
        cls.spec = BenchmarkScenario(scenario_id='target', document=cls.document)
        cls.report = create_comparison(cls.store, 'target', cls.spec)
        cls.repeat = create_comparison(cls.store, 'target-repeat', cls.spec)
        cls.narrow = create_comparison(cls.store, 'target-narrow', cls.spec.model_copy(update={'distance_tolerance': .03}))
        fault_doc = example_document(114, 22, 'fault-fixture', 43, 0).model_dump(mode='json')
        fault_doc.update(stations=[{'id': 'S1', 'name': 'station', 'x': 0, 'y': 0}],
                         drones=[{'id': 'D1', 'station_id': 'S1', 'speed_mps': 10},
                                 {'id': 'D2', 'station_id': 'S1', 'speed_mps': 10}], obstacles=[],
                         orders=[{'id': 'O1', 'pickup': [1000, 0], 'dropoff': [2000, 0], 'payload_kg': 1, 'deadline_minutes': 60},
                                 {'id': 'O2', 'pickup': [1000, 0], 'dropoff': [2000, 0], 'payload_kg': 1, 'deadline_minutes': 60}])
        cls.fault_spec = BenchmarkScenario(scenario_id='fault-fixture', document=fault_doc,
            fault_plan=[{'id': 'failure', 'kind': 'DRONE_FAILURE', 'at': 10, 'drone_id': 'D1'}])
        cls.fault = create_comparison(cls.store, 'fault', cls.fault_spec)
        cls.control = create_comparison(cls.store, 'control', cls.fault_spec.model_copy(update={'fault_plan': []}))

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        cls.directory.cleanup()

    def test_real_frozen_comparison_has_consistent_paired_conditions(self):
        self.assertEqual(validate_comparison(self.report), [])
        before = copy.deepcopy(self.report)
        result = analyze([entry(self.report)])
        self.assertEqual(len(result['pairs']), 3)
        self.assertEqual(len(result['rows']), 3)
        self.assertEqual(self.report, before)
        a, b, _ = self.report['result']
        changed = copy.deepcopy(b)
        changed['initial_state_fingerprint'] = 'other'
        with self.assertRaisesRegex(ValueError, 'different conditions'):
            pair_results(a, changed)

    def test_tampered_input_and_result_are_rejected(self):
        changed = copy.deepcopy(self.report)
        changed['document']['document']['orders'][0]['payload_kg'] = 2
        self.assertIn('protocol_fingerprint', validate_comparison(changed))
        changed = copy.deepcopy(self.report)
        changed['result'][0]['metrics']['delivered_count'] = 999
        self.assertIn('result_fingerprint', validate_comparison(changed))
        self.assertEqual(len(analyze([entry(changed)])['invalid']), 1)

    def test_seed_metadata_alone_is_not_a_new_effective_input(self):
        original = self.report['document']
        changed = copy.deepcopy(original)
        changed['scenario_id'] = 'new-version'
        changed['document'].update(seed=44, name='renamed', city_name='renamed')
        self.assertEqual(effective_fingerprint(original), effective_fingerprint(changed))
        changed['document']['orders'][0]['pickup'][0] += 1
        self.assertNotEqual(effective_fingerprint(original), effective_fingerprint(changed))

    def test_real_generator_changes_orders_for_different_seeds(self):
        specs = list(trial_specs([42, 43]))
        for family in ('small', 'medium', 'complex'):
            inputs = [x for x in specs if x['role'] == 'main' and x['family'] == family and not x['repetition']]
            first, second = [BenchmarkScenario(scenario_id='shared', document=x['document'], **x['options']).model_dump(mode='json') for x in inputs]
            self.assertNotEqual(effective_fingerprint(first), effective_fingerprint(second))
            self.assertNotEqual(first['document']['orders'], second['document']['orders'])
            self.assertEqual(first['release_schedule'], second['release_schedule'])
            self.assertEqual(first['document']['obstacles'], second['document']['obstacles'])

    def test_duplicate_physical_input_different_seed_is_excluded(self):
        modified = copy.deepcopy(self.report)
        modified['document']['document']['seed'] = 43
        modified = reseal(modified)
        result = analyze([entry(self.report), entry(modified)])
        self.assertEqual(len(result['duplicate_inputs']), 1)
        self.assertEqual(len(result['rows']), 3)

    def test_deterministic_repetition_does_not_increase_sample_size(self):
        result = analyze([entry(self.report), entry(self.repeat, repetition=1)])
        self.assertTrue(result['repeat_checks'][0]['equal'])
        self.assertEqual(len(result['rows']), 3)
        self.assertTrue(all(s['n'] == 1 and s['sd'] is None for s in result['summary']))
        self.assertNotEqual(self.report['id'], self.repeat['id'])

    def test_changed_repetition_cannot_be_published(self):
        changed = copy.deepcopy(self.repeat)
        changed['result'][0]['metrics']['executed_horizontal_distance_m'] += 1
        with self.assertRaisesRegex(ValueError, 'Deterministic repetition'):
            analyze([entry(self.report), entry(reseal(changed), repetition=1)])

    def test_descriptive_statistics_sample_sd_and_missing(self):
        self.assertEqual(describe([1, None, 2, 3]), {'n': 3, 'missing': 1, 'mean': 2, 'sd': 1, 'min': 1, 'max': 3})
        self.assertEqual(describe([None])['n'], 0)
        self.assertIsNone(describe([None])['mean'])
        self.assertEqual(describe([0])['mean'], 0)
        self.assertIsNone(describe([0])['sd'])
        with self.assertRaises(ValueError):
            describe([float('nan')])

    def test_zero_denominator_and_incomplete_are_not_observed_zero(self):
        spec = self.spec.model_copy(deep=True)
        spec.document.orders = []
        spec.release_schedule = []
        empty = evaluate_strategy(spec, 'shortest', comparison_id='empty')
        m = outcome_metrics(empty)
        self.assertIsNone(m['delivery_rate_all'])
        self.assertIsNone(m['on_time_rate_accepted'])
        self.assertIsNone(m['average_delivery_seconds'])
        self.assertEqual(m['simulation_end_time_seconds'], 0)
        cutoff = evaluate_strategy(self.spec.model_copy(update={'max_sim_seconds': 1}), 'shortest', comparison_id='cutoff')
        self.assertEqual(cutoff['completion_status'], 'TIME_LIMIT')
        self.assertIsNone(outcome_metrics(cutoff)['simulation_end_time_seconds'])

    def test_failed_accepted_jobs_never_become_delivered_samples(self):
        r = self.fault['result'][0]
        self.assertEqual(r['metrics']['accepted_count'], 2)
        self.assertEqual(r['metrics']['failed_count'], 1)
        self.assertEqual(r['metrics']['delivered_count'], 1)
        self.assertEqual(set(delivered_jobs(r)), {'O2'})
        m = outcome_metrics(r)
        self.assertEqual(m['delivery_rate_all'], .5)
        self.assertEqual(m['on_time_rate_accepted'], .5)
        paired = pair_results(self.fault['result'][0], self.fault['result'][1])
        self.assertEqual(paired['common_delivered_ids'], ['O2'])

    def test_matched_fault_control_uses_same_physical_protocol(self):
        result = analyze([entry(self.fault, family='complex'), entry(self.control, role='control', family='complex')])
        self.assertEqual(result['unmatched_fault_controls'], [])
        self.assertEqual(len(result['fault_pairs']), 3)
        for p in result['fault_pairs']:
            self.assertEqual(p['deltas']['delivery_rate_all'], -.5)
            self.assertEqual(p['deltas']['failed_count'], 1)
        changed = copy.deepcopy(self.control)
        changed['document']['document']['orders'][0]['pickup'][0] += 10
        result = analyze([entry(self.fault, family='complex'), entry(reseal(changed), role='control', family='complex')])
        self.assertEqual(result['unmatched_fault_controls'], [self.fault['id']])

    def test_legal_tradeoff_preserves_actual_candidates_routes_and_threshold(self):
        evidence = decision_evidence(self.report)
        self.assertEqual(evidence['changed_order_count'], 1)
        self.assertEqual(len(evidence['shortest_history_tolerance_opportunities']), 1)
        sides = evidence['changed_orders'][0]
        self.assertEqual(sides['shortest']['order']['drone_id'], 'D1')
        self.assertEqual(sides['distance_eta']['order']['drone_id'], 'D2')
        self.assertEqual(len(sides['distance_eta']['order']['candidates']), 2)
        self.assertNotEqual(sides['shortest']['job']['timeline'], sides['distance_eta']['job']['timeline'])
        self.assertEqual(decision_evidence(self.narrow)['changed_order_count'], 0)
        by_method = {r['algorithm']: r for r in self.report['result']}
        p = pair_results(by_method['distance_eta'], by_method['shortest'])
        self.assertAlmostEqual(p['deltas']['executed_horizontal_distance_m'], 100, places=5)
        self.assertAlmostEqual(p['deltas']['average_delivery_seconds'], -32.1428571428571)

    def test_incomplete_and_mixed_versions_are_not_pooled(self):
        changed = copy.deepcopy(self.report)
        changed['result'][0]['completion_status'] = 'TIME_LIMIT'
        self.assertEqual(len(analyze([entry(reseal(changed))])['incomplete']), 1)
        changed = copy.deepcopy(self.repeat)
        changed['runtime_version']['engine'] = 'another'
        for r in changed['result']:
            r['runtime_version'] = copy.deepcopy(changed['runtime_version'])
        result = analyze([entry(self.report), entry(changed, repetition=1)])
        self.assertIn('mixed_software_versions', result['invalid'][0]['issues'])

    def test_declared_budget_contains_exact_expected_unique_and_repeat_trials(self):
        specs = list(trial_specs(list(range(42, 52))))
        self.assertEqual(len(specs), 47)
        self.assertEqual(sum(x['role'] == 'main' and not x['repetition'] for x in specs), 30)
        self.assertEqual(sum(bool(x['repetition']) for x in specs), 5)
        self.assertEqual(sum(x['role'] == 'control' and not x['repetition'] for x in specs), 10)

    def test_scale_groups_and_algorithm_associations_never_mix(self):
        result = analyze([entry(self.report), entry(self.fault, family='complex')])
        summary = {(s['family'], s['algorithm'], s['metric']): s for s in result['summary']}
        self.assertEqual(summary['small', 'shortest', 'delivered_count']['mean'], 1)
        self.assertEqual(summary['complex', 'shortest', 'accepted_count']['mean'], 2)
        self.assertEqual(summary['complex', 'shortest', 'delivery_rate_all']['mean'], .5)
        self.assertTrue(all(s['n'] == 1 for s in result['summary']))
        self.assertEqual(len({r['associated_run_id'] for r in result['rows']}), 6)
        for p in result['pairs']:
            source = self.report if p['family'] == 'small' else self.fault
            self.assertEqual(p['comparison_id'], source['id'])

    def test_existing_output_and_database_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'research.sqlite3'
            sentinel = b'Existing archive must not change'
            path.write_bytes(sentinel)
            with self.assertRaises(FileExistsError):
                run_research(directory, [42])
            self.assertEqual(path.read_bytes(), sentinel)
        with self.assertRaises(ValueError):
            run_research('unused', [42, 42])

    def test_render_is_deterministic_reuses_typescript_audit_and_is_readonly(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            database = output / 'research.sqlite3'
            database.write_bytes(b'render-only must not open database')
            entries = [entry(self.report, role='target', family='tradeoff-eps0.05'),
                       entry(self.repeat, role='target', family='tradeoff-eps0.05', repetition=1)]
            manifest = {'research_version': 'test-v1', 'runtime_version': self.report['runtime_version'],
                'seeds': [42], 'expected_comparisons': 2, 'expected_raw_runs': 6, 'status': 'FINISHED',
                'max_wall_seconds': 600, 'max_storage_mb': 384, 'wall_seconds': 1}
            (output / 'manifest.json').write_text(json.dumps(manifest), encoding='utf8')
            (output / 'raw-results.json').write_text(json.dumps({'entries': entries}), encoding='utf8')
            first = generate_outputs(output)
            text = (output / 'report.md').read_bytes()
            second = generate_outputs(output)
            self.assertEqual(first, second)
            self.assertEqual(text, (output / 'report.md').read_bytes())
            self.assertEqual(database.read_bytes(), b'render-only must not open database')
            observations = json.loads((output / 'observations.json').read_text(encoding='utf8'))
            self.assertTrue(all(not o['issues'] for o in observations))
            self.assertTrue(all(o['observation']['kind'] == 'different' for o in observations))
            self.assertIn(self.report['id'], text.decode('utf8'))

    def test_actual_persisted_archive_reopens_readonly_with_matching_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            store = DeliveryStore(output / 'research.sqlite3')
            try:
                report = create_comparison(store, 'persisted', self.spec)
            finally:
                store.close()
            (output / 'raw-results.json').write_text(json.dumps({'entries': [entry(report)]}), encoding='utf8')
            (output / 'manifest.json').write_text(json.dumps({'source_files': {}}), encoding='utf8')
            before = database_snapshot(output / 'research.sqlite3')
            result = verify_archive(output)
            self.assertEqual(result['comparisons_equal_after_reopen'], 1)
            self.assertEqual(result['independent_run_archives'], 3)
            self.assertGreater(result['verified_history_frames'], 3)
            self.assertEqual(database_snapshot(output / 'research.sqlite3'), before)


if __name__ == '__main__':
    unittest.main()
