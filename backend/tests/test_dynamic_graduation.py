import copy
from pathlib import Path
import tempfile
import unittest

from backend.delivery_evaluation import evaluate_scenario, validate_release_schedule
from backend.delivery_scenarios import example_document
from experiments.graduation_analysis import compare_pair, run_metrics
from experiments.graduation_arrivals import make_release_schedules, validate_release_schedules
from experiments.graduation_scenarios import BASE, file_hash, read_json, write_json
from experiments.graduation_verify import validate_evaluation, verify_batch
from experiments.run_graduation import run_batch


def arrivals(doc, interval=120):
    return [{'order_id': order['id'], 'released_at': float(i * interval)} for i, order in enumerate(doc['orders'])]


class DynamicGraduationTests(unittest.TestCase):
    def test_zero_interval_recovers_static_allocations_routes_and_metrics_for_all_methods(self):
        doc = example_document(count=12).model_dump(mode='json')
        for method in ('shortest', 'nearest', 'distance_eta'):
            static = evaluate_scenario(doc, method)
            dynamic = evaluate_scenario(doc, method, release_schedule=arrivals(doc, 0))
            self.assertEqual(static['plan'], dynamic['plan'])
            self.assertEqual(static['orders'], dynamic['orders'])
            self.assertEqual(static['metrics'], dynamic['metrics'])
            validate_evaluation(doc, dynamic, release_schedule=arrivals(doc, 0))

    def test_release_and_deadline_times_are_per_order_including_rejected_orders(self):
        doc = example_document(count=3).model_dump(mode='json')
        doc['orders'][1]['payload_kg'] = 99
        schedule = arrivals(doc, 120)
        result = evaluate_scenario(doc, 'distance_eta', release_schedule=schedule)
        self.assertFalse(result['orders'][1]['accepted'])
        self.assertEqual([r['created_at'] for r in result['orders']], [0, 120, 240])
        for order, original in zip(result['orders'], doc['orders']):
            self.assertEqual(order['deadline_at'], order['created_at'] + original['deadline_minutes'] * 60)
        validate_evaluation(doc, result, release_schedule=schedule)

    def test_wait_and_delivery_metrics_subtract_release_instead_of_using_absolute_times(self):
        doc = example_document(count=2).model_dump(mode='json')
        schedule = arrivals(doc, 10000)
        result = evaluate_scenario(doc, 'shortest', release_schedule=schedule)
        jobs = result['plan']['optimized']['jobs']
        self.assertEqual(len(jobs), 2)
        self.assertEqual(result['metrics']['average_wait_seconds'], 0)
        self.assertEqual(run_metrics(result)['p95_wait_seconds'], 0)
        expected = sum(j['delivered_at'] - j['created_at'] for j in jobs) / 2
        self.assertAlmostEqual(result['metrics']['average_delivery_seconds'], expected)
        bad = copy.deepcopy(result)
        bad['metrics']['average_wait_seconds'] = sum(j['start'] for j in jobs) / 2
        with self.assertRaisesRegex(ValueError, 'time statistics'):
            validate_evaluation(doc, bad, release_schedule=schedule)

    def test_future_order_contents_do_not_change_an_earlier_assignment(self):
        doc = example_document(count=3).model_dump(mode='json')
        changed = copy.deepcopy(doc)
        changed['orders'][2].update(pickup=[-4000, 1000], dropoff=[4000, 1500], payload_kg=99)
        first = evaluate_scenario(doc, 'distance_eta', release_schedule=arrivals(doc))
        second = evaluate_scenario(changed, 'distance_eta', release_schedule=arrivals(changed))
        self.assertEqual(first['orders'][:2], second['orders'][:2])
        self.assertEqual(first['plan']['optimized']['jobs'][:2], second['plan']['optimized']['jobs'][:2])

    def test_invalid_missing_duplicate_reordered_and_nonfinite_schedule_is_rejected(self):
        doc = example_document(count=2).model_dump(mode='json')
        good = arrivals(doc)
        invalid = [good[:1], list(reversed(good)), [good[0], good[0]],
                   [good[0], {**good[1], 'released_at': -1}],
                   [good[0], {**good[1], 'released_at': float('nan')}],
                   [good[0], {**good[1], 'released_at': True}],
                   [{**good[0], 'extra': 1}, good[1]]]
        for schedule in invalid:
            with self.subTest(schedule=schedule), self.assertRaises(ValueError):
                validate_release_schedule(doc, schedule)
        with self.assertRaises(ValueError):
            make_release_schedules([], float('inf'))

    def test_empty_and_all_rejected_scheduled_runs_have_correct_missing_values(self):
        for count in (0, 2):
            doc = example_document(count=count).model_dump(mode='json')
            for order in doc['orders']:
                order['payload_kg'] = 99
            schedule = arrivals(doc)
            result = evaluate_scenario(doc, 'distance_eta', release_schedule=schedule)
            checked = validate_evaluation(doc, result, release_schedule=schedule)
            self.assertEqual(checked['jobs'], 0)
            self.assertEqual(result['metrics']['rejected'], count)
            self.assertIsNone(result['metrics']['average_wait_seconds'])
            self.assertIsNone(result['metrics']['on_time_rate_accepted'])

    def test_zero_tolerance_and_nonzero_release_preserve_shortest_jobs(self):
        doc = example_document(count=12).model_dump(mode='json')
        schedule = arrivals(doc, 60)
        a = evaluate_scenario(doc, 'shortest', release_schedule=schedule)
        c = evaluate_scenario(doc, 'distance_eta', 0, release_schedule=schedule)
        self.assertEqual(a['plan']['optimized']['jobs'], c['plan']['optimized']['jobs'])
        self.assertEqual(a['metrics'], c['metrics'])

    def test_same_scene_different_release_schedules_cannot_be_paired(self):
        doc = example_document(count=1).model_dump(mode='json')
        evaluation = evaluate_scenario(doc, 'shortest')
        row = dict(config_id='M0', seed=42, input_fingerprint='same', status='SUCCEEDED', evaluation=evaluation)
        left = {**row, 'strategy': 'shortest', 'release_fingerprint': 'schedule-1'}
        right = {**row, 'strategy': 'nearest', 'release_fingerprint': 'schedule-2'}
        with self.assertRaisesRegex(ValueError, 'release schedule'):
            compare_pair(left, right)

    def test_dynamic_batch_reopens_and_recomputes_frozen_inputs_and_arrivals(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'batch'
            manifest = run_batch(root, seeds=[42], configs=[{'id': 'smoke', **BASE, 'orders': 3}],
                                 strategies=('shortest', 'nearest', 'distance_eta'), release_interval_seconds=60, repeat=True)
            self.assertEqual(manifest['format'], 'graduation-batch-v2')
            self.assertEqual(manifest['succeeded_runs'], 3)
            self.assertEqual(verify_batch(root, rerun=True)['run_count'], 3)
            data = read_json(root / 'arrivals.json')
            record = read_json(root / 'inputs/scenarios/smoke-42.json')
            validate_release_schedules(data, [record], 60)
            data['schedules'][0]['arrivals'][1]['released_at'] = 59
            write_json(root / 'arrivals.json', data, replace=True)
            # Even replacing the outer file ledger cannot hide an interval/content mismatch.
            for item in manifest['files']:
                if item['path'] == 'arrivals.json':
                    item['sha256'] = file_hash(root / 'arrivals.json')
            write_json(root / 'manifest.json', manifest, replace=True)
            with self.assertRaisesRegex(ValueError, 'Release schedules'):
                verify_batch(root)


if __name__ == '__main__':
    unittest.main()
