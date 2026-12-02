import copy
from pathlib import Path
import tempfile
import unittest

from fastapi import HTTPException
from pydantic import ValidationError
from backend import delivery_api as api
from backend.delivery_evaluation import evaluate_scenario
from backend.delivery_policy import select_candidate
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import example_document
from backend.delivery_workbench import (ExperimentRequest, SaveScenario, create_experiment, read_experiment,
                                        save_scenario, shutdown_experiments)
from experiments.graduation_analysis import aggregate
from experiments.graduation_scenarios import BASE, CONFIGS, copy_dataset, freeze_dataset, load_dataset, read_json
from experiments.graduation_verify import verify_batch
from experiments.run_graduation import run_batch


def tradeoff_document():
    doc = example_document(count=0).model_dump(mode='json')
    doc['stations'] = [dict(id='S1', name='西站', x=-1000, y=0), dict(id='S2', name='东站', x=1050, y=0)]
    doc['drones'] = [dict(id='D1', station_id='S1', speed_mps=7, capacity_kg=3, battery_percent=100),
                     dict(id='D2', station_id='S2', speed_mps=14, capacity_kg=3, battery_percent=100)]
    doc['obstacles'] = []
    doc['orders'] = [dict(id='O1', pickup=[-500, 0], dropoff=[500, 0], payload_kg=1, deadline_minutes=60)]
    return doc


class DeliveryPolicyTests(unittest.TestCase):
    def test_tolerance_excludes_shortlist_outsiders_and_preserves_input(self):
        candidates = [(100, 60, 'D1', {}), (104, 30, 'D2', {}), (106, 1, 'D3', {})]
        before = copy.deepcopy(candidates)
        self.assertEqual(select_candidate(candidates, 'distance_eta', .05)[2], 'D2')
        self.assertEqual(select_candidate(candidates, 'distance_eta', .03)[2], 'D1')
        self.assertEqual(select_candidate(candidates, 'shortest')[2], 'D1')
        self.assertEqual(candidates, before)

    def test_zero_tolerance_exactly_recovers_shortest_ties_and_zero_distance(self):
        candidates = [(0, 60, 'D2', {}), (0, 60, 'D1', {}), (.001, 1, 'D0', {})]
        for tolerance in (0, .05, 1):
            self.assertEqual(select_candidate(candidates, 'distance_eta', tolerance)[2], 'D1')
        self.assertEqual(select_candidate(candidates, 'distance_eta', 0), select_candidate(candidates, 'shortest'))
        equal_eta = [(104, 30, 'D0', {}), (100, 30, 'D2', {}), (100, 30, 'D1', {})]
        self.assertEqual(select_candidate(equal_eta, 'distance_eta')[2], 'D1')
        self.assertIsNone(select_candidate([], 'distance_eta'))

    def test_invalid_method_or_nonfinite_tolerance_is_rejected(self):
        for tolerance in (-.1, 1.1, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                DeliveryRun(114, 22, method='distance_eta', distance_tolerance=tolerance)
        with self.assertRaises(ValueError):
            select_candidate([], 'misspelled')
        with self.assertRaises(ValidationError):
            ExperimentRequest(scenario_id='x', request_id='y', distance_tolerance=float('nan'))

    def test_runtime_tradeoff_is_explained_and_does_not_change_constraints(self):
        doc = tradeoff_document()
        shortest = evaluate_scenario(doc, 'shortest')
        balanced = evaluate_scenario(doc, 'distance_eta', .05)
        narrow = evaluate_scenario(doc, 'distance_eta', .03)
        self.assertEqual(shortest['orders'][0]['drone_id'], 'D1')
        self.assertEqual(balanced['orders'][0]['drone_id'], 'D2')
        self.assertEqual(narrow['orders'][0]['drone_id'], 'D1')
        self.assertLess(balanced['metrics']['average_delivery_seconds'], shortest['metrics']['average_delivery_seconds'])
        self.assertGreater(balanced['metrics']['planned_distance_m'], shortest['metrics']['planned_distance_m'])
        self.assertEqual(balanced['orders'][0]['policy']['minimum_distance_m'], 3000)
        self.assertIn('105.0%', balanced['orders'][0]['explanation'])
        self.assertFalse(narrow['orders'][0]['candidates'][1]['within_distance_limit'])
        doc['orders'][0]['payload_kg'] = 99
        self.assertFalse(evaluate_scenario(doc, 'distance_eta')['orders'][0]['accepted'])

    def test_checkpoint_restores_tolerance_and_legacy_remains_compatible(self):
        doc = tradeoff_document()
        run = DeliveryRun(114, 22, method='distance_eta', scenario=doc, distance_tolerance=.03, clock=lambda: 0)
        restored = DeliveryRun.from_record(run.to_record(), clock=lambda: 0)
        self.assertEqual(restored.distance_tolerance, .03)
        restored.add_order([-500, 0], [500, 0], 1, 3600)
        self.assertEqual(restored.orders[-1]['policy']['distance_tolerance'], .03)
        old = DeliveryRun(114, 22, order_count=1, clock=lambda: 0)
        self.assertNotIn('distance_tolerance', old.to_record())
        self.assertEqual(DeliveryRun.from_record(old.to_record(), clock=lambda: 0).jobs, old.jobs)
        self.assertEqual(old.export()['schema_version'], 1)

    def test_frozen_subset_and_three_way_intersection_have_the_same_orders(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            freeze_dataset(root / 'all', [42], [CONFIGS[0], CONFIGS[1]])
            copy_dataset(root / 'all', root / 'subset', ['M0'])
            _, subset = load_dataset(root / 'subset')
            self.assertEqual(len(subset), 1)
            original = read_json(root / 'all/scenarios/M0-42.json')
            self.assertEqual(subset[0], original)
        doc = tradeoff_document()
        runs = [dict(status='SUCCEEDED', config_id='M0', seed=42, strategy=method, input_fingerprint='same',
                     evaluation=evaluate_scenario(doc, method)) for method in ('shortest', 'nearest', 'distance_eta')]
        result = aggregate(runs, ('shortest', 'nearest', 'distance_eta'))
        self.assertEqual(len(result['pairs']), 3)
        self.assertEqual(result['common_service'][0]['common_order_ids'], 'O1')
        self.assertEqual(result['common_service'][0]['common_count'], 1)

    def test_new_archive_binds_tolerance_and_checks_zero_tolerance_behavior(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'three'
            manifest = run_batch(output, seeds=[42], configs=[{'id': 'smoke', **BASE, 'orders': 2}],
                                 strategies=('shortest', 'nearest', 'distance_eta'), distance_tolerance=0, repeat=True)
            self.assertEqual(manifest['succeeded_runs'], 3)
            self.assertEqual(verify_batch(output, rerun=True)['run_count'], 3)
            self.assertEqual(len(read_json(output / 'analysis.json')['common_service']), 1)


class DeliveryPolicyStorageTests(unittest.TestCase):
    def setUp(self):
        shutdown_experiments()
        api.close_storage()
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'test.sqlite3'
        api.initialize_storage(self.path)

    def tearDown(self):
        shutdown_experiments()
        api.close_storage()
        self.temp.cleanup()

    def test_api_export_import_and_restart_preserve_custom_policy_and_jobs(self):
        doc = tradeoff_document()
        saved = save_scenario(SaveScenario(scenario=doc, request_id='scene'))
        request = api.RunRequest(scenario_id=saved['id'], request_id='live', strategy='distance_eta', distance_tolerance=.03)
        before = api.create_run(request)
        run = api.get_run(before['id'])
        exported = run.export()
        self.assertEqual(exported['schema_version'], 3)
        imported = api.import_scene(api.ImportRequest(request_id='import', scene=exported))
        self.assertEqual(imported['plan']['optimized']['jobs'], before['plan']['optimized']['jobs'])
        api.close_storage(); api.initialize_storage(self.path)
        restored = api.get_run(before['id'])
        self.assertEqual(restored.distance_tolerance, .03)
        self.assertEqual(restored.jobs, before['plan']['optimized']['jobs'])
        self.assertEqual(api.create_run(request)['id'], before['id'])
        with self.assertRaises(HTTPException):
            api.create_run(request.model_copy(update={'distance_tolerance': .10}))

    def test_new_experiment_is_opt_in_and_old_request_keys_stay_compatible(self):
        saved = save_scenario(SaveScenario(scenario=tradeoff_document(), request_id='scene'))
        old = create_experiment(ExperimentRequest(scenario_id=saved['id'], request_id='old'))
        shutdown_experiments()
        self.assertEqual(len(read_experiment(old['id'])['result']['strategies']), 2)
        self.assertEqual(create_experiment(ExperimentRequest(scenario_id=saved['id'], request_id='old'))['id'], old['id'])
        new = create_experiment(ExperimentRequest(scenario_id=saved['id'], request_id='new',
                                                include_distance_eta=True, distance_tolerance=.03))
        shutdown_experiments()
        result = read_experiment(new['id'])['result']
        self.assertEqual(len(result['strategies']), 3)
        self.assertEqual(result['strategies'][-1]['distance_tolerance'], .03)
        self.assertEqual(result['algorithm_version'], 'delivery-scenario-runtime-v2')
        with self.assertRaises(HTTPException):
            create_experiment(ExperimentRequest(scenario_id=saved['id'], request_id='new', include_distance_eta=True, distance_tolerance=.1))


if __name__ == '__main__':
    unittest.main()
