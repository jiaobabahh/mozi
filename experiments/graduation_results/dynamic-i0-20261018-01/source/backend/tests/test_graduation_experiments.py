import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from algorithms.city_delivery import Block
from backend.delivery_evaluation import evaluate_scenario
from backend.delivery_scenarios import example_document
from experiments.graduation_analysis import (aggregate, bootstrap_mean_interval, compare_pair,
                                             describe, percentile95, run_metrics)
from experiments.graduation_scenarios import (BASE, CONFIGS, canonical_hash, file_hash, freeze_dataset,
                                             load_dataset, make_input, make_pool, read_json, write_json)
from experiments.graduation_verify import validate_evaluation, verify_batch
from experiments.run_graduation import run_batch


class GraduationExperimentsTests(unittest.TestCase):
    def test_nested_inputs_change_only_the_declared_factor(self):
        pool = make_pool(42)
        self.assertEqual(pool, make_pool(42))
        self.assertNotEqual(pool, make_pool(43))
        self.assertEqual(len(pool['orders']), 60)
        self.assertEqual(len(pool['obstacles']), 8)
        blocks = [Block(b['x'], b['y'], b['half_x'], b['half_y']) for b in pool['obstacles']]
        for order in pool['orders']:
            for point in (order['pickup'], order['dropoff']):
                self.assertFalse(any(block.contains(point) for block in blocks))
        self.assertEqual(len(CONFIGS), 11)
        base = make_input(pool, CONFIGS[0])['document']
        for config in CONFIGS:
            doc = make_input(pool, config)['document']
            self.assertEqual(doc['stations'], base['stations'])
            self.assertEqual(len(doc['orders']), config['orders'])
            self.assertEqual(doc['orders'], [{**order, 'deadline_minutes': config['deadline_minutes']}
                                             for order in pool['orders'][:config['orders']]])
            self.assertEqual(doc['obstacles'], pool['obstacles'][:config['obstacles']])
            self.assertEqual(len(doc['drones']), config['drones'])
            for drone in doc['drones']:
                self.assertEqual(drone['battery_percent'], config['battery_percent'])

    def test_frozen_dataset_has_full_coverage_and_load_never_regenerates_pools(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'inputs'
            freeze_dataset(root, [42, 43])
            with patch('experiments.graduation_scenarios.make_pool', side_effect=AssertionError('Regenerated')):
                index, records = load_dataset(root)
            self.assertEqual(len(index['inputs']), 22)
            self.assertEqual(len(records), 22)
            with self.assertRaises(FileExistsError):
                freeze_dataset(root, [42])

    def test_dataset_rejects_tampering_even_when_index_byte_hash_is_replaced(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'inputs'
            index = freeze_dataset(root, [42], [CONFIGS[0]])
            path = root / index['inputs'][0]['path']
            item = read_json(path)
            item['document']['orders'][0]['payload_kg'] = 99
            write_json(path, item, replace=True)
            index['inputs'][0]['sha256'] = file_hash(path)
            write_json(root / 'dataset.json', index, replace=True)
            with self.assertRaisesRegex(ValueError, 'integrity'):
                load_dataset(root)

    def test_missing_duplicate_and_traversal_inputs_are_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'inputs'
            index = freeze_dataset(root, [42], [CONFIGS[0]])
            for entries, expected in (([], 'Incomplete'),
                                      (index['inputs'] * 2, 'Duplicate'),
                                      ([{**index['inputs'][0], 'path': '../outside.json'}], 'Unsafe')):
                changed = {**index, 'inputs': entries}
                write_json(root / 'dataset.json', changed, replace=True)
                with self.assertRaisesRegex(ValueError, expected):
                    load_dataset(root)

    def test_statistics_keep_missing_times_and_correct_nearest_rank(self):
        self.assertEqual(percentile95(list(range(1, 21))), 19)
        self.assertIsNone(percentile95([]))
        self.assertEqual(describe([None, 2, 4]), {'n': 2, 'missing': 1, 'mean': 3, 'sd': 2 ** .5})
        self.assertEqual(describe([None])['mean'], None)
        self.assertEqual(bootstrap_mean_interval([2, 2, 2]), (2, 2))
        self.assertEqual(bootstrap_mean_interval([1, 3, -1]), bootstrap_mean_interval([1, 3, -1]))

    def run_record(self, document, method):
        return {'status': 'SUCCEEDED', 'config_id': 'test', 'seed': document['seed'],
                'strategy': method, 'input_fingerprint': canonical_hash(document),
                'evaluation': evaluate_scenario(document, method)}

    def test_all_rejected_results_preserve_service_and_missing_time_denominators(self):
        doc = example_document(count=2).model_dump(mode='json')
        for order in doc['orders']:
            order['payload_kg'] = 99
        left, right = [self.run_record(doc, m) for m in ('shortest', 'nearest')]
        validate_evaluation(doc, left['evaluation'])
        metrics = run_metrics(left['evaluation'])
        self.assertEqual(metrics['rejected'], 2)
        self.assertEqual(metrics['planned_distance_m'], 0)
        self.assertIsNone(metrics['p95_wait_seconds'])
        stats = aggregate([left, right])
        paired = {r['metric']: r for r in stats['paired_summary']}
        self.assertEqual(paired['rejected']['n'], 1)
        self.assertEqual(paired['average_wait_seconds']['n'], 0)
        self.assertEqual(paired['average_wait_seconds']['missing'], 1)
        self.assertIsNone(stats['pairs'][0]['common_delivery_delta_seconds'])

    def test_pair_binding_and_common_service_subset_are_checked(self):
        doc = example_document(count=6).model_dump(mode='json')
        left, right = [self.run_record(doc, m) for m in ('shortest', 'nearest')]
        pair = compare_pair(left, right)
        self.assertEqual(pair['common_delivered'], 6)
        self.assertEqual(pair['left_only_delivered'], 0)
        mismatched = {**right, 'input_fingerprint': 'other'}
        with self.assertRaisesRegex(ValueError, 'Pair input'):
            compare_pair(left, mismatched)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            aggregate([left, left, right])

    def test_incomplete_pair_and_actual_run_failure_remain_explicit(self):
        doc = example_document(count=1).model_dump(mode='json')
        good = self.run_record(doc, 'shortest')
        failed = {**good, 'strategy': 'nearest', 'status': 'FAILED', 'error': 'test error'}
        stats = aggregate([good, failed])
        self.assertEqual(len(stats['failures']), 1)
        self.assertEqual(len(stats['incomplete_pairs']), 1)
        self.assertEqual(stats['pairs'], [])

    def test_route_resource_and_statistics_validation_detects_corruption(self):
        doc = example_document(count=3).model_dump(mode='json')
        evaluation = evaluate_scenario(doc, 'shortest')
        self.assertEqual(validate_evaluation(doc, evaluation)['jobs'], 3)
        for mutate in (
            lambda r: r['metrics'].update(on_time_rate_all=.123),
            lambda r: r['metrics'].update(average_wait_seconds=999),
            lambda r: r['plan']['optimized']['jobs'][0].update(battery_after=0),
            lambda r: r['plan']['optimized']['jobs'][0]['timeline'][0].update(lon=100),
        ):
            bad = copy.deepcopy(evaluation)
            mutate(bad)
            with self.assertRaises(ValueError):
                validate_evaluation(doc, bad)
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            evaluate_scenario(doc, 'typo')

    def test_time_recalculation_tolerates_only_roundoff_from_summation_order(self):
        pool = make_pool(46)
        config = {'id': 'battery-30', **BASE, 'battery_percent': 30}
        doc = make_input(pool, config)['document']
        evaluation = evaluate_scenario(doc, 'nearest')
        self.assertGreater(validate_evaluation(doc, evaluation)['jobs'], 0)
        evaluation['metrics']['average_delivery_seconds'] += .01
        with self.assertRaisesRegex(ValueError, 'time statistics'):
            validate_evaluation(doc, evaluation)

    def test_archive_reopens_recomputes_and_reuses_exact_frozen_inputs(self):
        config = {'id': 'smoke', **BASE, 'orders': 2}
        with tempfile.TemporaryDirectory() as temp:
            first, second = Path(temp) / 'first', Path(temp) / 'second'
            manifest = run_batch(first, seeds=[42], configs=[config], repeat=True)
            self.assertEqual(manifest['status'], 'SUCCEEDED')
            verified = verify_batch(first, rerun=True)
            self.assertEqual(verified['run_count'], 2)
            self.assertTrue(verified['evaluations_recomputed'])
            run_batch(second, inputs=first / 'inputs')
            self.assertEqual(read_json(first / 'inputs/dataset.json'), read_json(second / 'inputs/dataset.json'))
            self.assertEqual(read_json(first / 'analysis.json'), read_json(second / 'analysis.json'))
            with self.assertRaises(FileExistsError):
                run_batch(first, seeds=[42])
            run_path = first / manifest['runs'][0]['path']
            run_path.write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'bytes changed'):
                verify_batch(first)

    def test_exceptions_are_archived_as_failed_runs_not_rejections(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'failed'
            with patch('experiments.run_graduation.evaluate_scenario', side_effect=RuntimeError('planner crashed')):
                manifest = run_batch(root, seeds=[42], configs=[{'id': 'smoke', **BASE, 'orders': 1}])
            self.assertEqual(manifest['status'], 'FAILED')
            self.assertEqual(manifest['failed_runs'], 2)
            self.assertEqual(manifest['succeeded_runs'], 0)
            analysis = read_json(root / 'analysis.json')
            self.assertEqual(len(analysis['failures']), 2)
            self.assertEqual(analysis['runs'], [])
            with self.assertRaisesRegex(ValueError, 'successful'):
                verify_batch(root)


if __name__ == '__main__':
    unittest.main()
