import copy
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError
from algorithms.city_delivery import Block, VisibilityPlanner
from backend import delivery_api as api
from backend.delivery_scenarios import ScenarioDocument, example_document, fingerprint
from backend.delivery_workbench import (SaveScenario, ExperimentRequest, create_experiment, evaluate_scenario,
                                        read_experiment, save_scenario, shutdown_experiments)


class DeliveryWorkbenchTests(unittest.TestCase):
    def setUp(self):
        shutdown_experiments()
        api.close_storage()
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'delivery.sqlite3'
        api.initialize_storage(self.path)
        self.document = example_document(count=4).model_dump(mode='json')

    def tearDown(self):
        shutdown_experiments()
        api.close_storage()
        self.directory.cleanup()

    def save(self, request_id='scenario', document=None, parent_id=None):
        return save_scenario(SaveScenario(scenario=document or self.document, request_id=request_id, parent_id=parent_id))

    def test_immutable_versions_persist_and_keys_do_not_duplicate(self):
        first = self.save()
        self.assertEqual(self.save()['id'], first['id'])
        changed = copy.deepcopy(self.document)
        changed['stations'][0]['x'] -= 100
        second = self.save('second', changed, first['id'])
        self.assertNotEqual(second['input_fingerprint'], first['input_fingerprint'])
        api.close_storage(); api.initialize_storage(self.path)
        self.assertEqual(api.store.workbench_get('scenario', first['id'])['document'], first['document'])
        self.assertEqual(api.store.workbench_get('scenario', second['id'])['parent_id'], first['id'])
        with self.assertRaises(HTTPException): self.save('scenario', changed)

    def test_bad_references_and_nonfinite_coordinates_are_rejected(self):
        changed = copy.deepcopy(self.document)
        changed['drones'][0]['station_id'] = 'missing'
        with self.assertRaises(ValidationError): ScenarioDocument.model_validate(changed)
        changed = copy.deepcopy(self.document)
        changed['orders'][0]['pickup'][0] = float('nan')
        with self.assertRaises(ValidationError): ScenarioDocument.model_validate(changed)
        changed['orders'][0]['pickup'][0] = 10001
        with self.assertRaises(ValidationError): ScenarioDocument.model_validate(changed)

    def test_rectangle_extents_and_station_buffer_are_checked(self):
        changed = copy.deepcopy(self.document)
        changed['obstacles'][0].update(x=9900, half_x=200)
        with self.assertRaises(ValidationError): ScenarioDocument.model_validate(changed)
        changed = copy.deepcopy(self.document)
        changed['stations'][0].update(x=-500, y=0)
        with self.assertRaises(ValidationError): ScenarioDocument.model_validate(changed)

    def test_asymmetric_rectangle_routes_preserve_buffer(self):
        block = Block(0, 0, 100, 400)
        self.assertEqual(block.footprint(), (-100, -400, 100, 400))
        self.assertEqual(block.bounds(), (-130, -430, 130, 430))
        planner = VisibilityPlanner([block])
        route = planner.path((-1000, 0), (1000, 0))
        self.assertGreater(len(route), 2)
        self.assertTrue(all(planner.visible(start, end) for start, end in zip(route, route[1:])))

    def test_paired_results_are_deterministic_and_share_order_ids(self):
        first = evaluate_scenario(self.document, 'shortest')
        self.assertEqual(first, evaluate_scenario(self.document, 'shortest'))
        second = evaluate_scenario(self.document, 'nearest')
        for result in (first, second):
            self.assertEqual([order['id'] for order in result['orders']], [order['id'] for order in self.document['orders']])
            self.assertEqual(result['metrics']['delivered'] + result['metrics']['rejected'], len(self.document['orders']))
            self.assertEqual(result['plan']['stations'], first['plan']['stations'])
            self.assertEqual(result['plan']['obstacles'], first['plan']['obstacles'])

    def test_custom_fleet_changes_battery_charge_speed_and_capacity(self):
        doc = copy.deepcopy(self.document)
        doc['drones'] = [{**doc['drones'][0], 'battery_percent': 10, 'speed_mps': 7, 'capacity_kg': 1}]
        doc['orders'] = [{'id': '轻件', 'pickup': [-3400, 100], 'dropoff': [-3200, 500], 'payload_kg': .5, 'deadline_minutes': 60},
                         {'id': '重件', 'pickup': [-3400, 100], 'dropoff': [-3200, 500], 'payload_kg': 2, 'deadline_minutes': 60}]
        result = evaluate_scenario(doc, 'shortest')
        job = result['plan']['optimized']['jobs'][0]
        self.assertEqual(job['charge_seconds'], 450)
        self.assertEqual(result['metrics']['accepted'], 1)
        self.assertEqual(result['metrics']['rejected'], 1)
        self.assertIn('载重不足', result['orders'][1]['explanation'])
        self.assertEqual(result['plan']['drones'][0]['speed'], 7)

    def test_infeasible_orders_are_valid_inputs_with_explicit_rejections(self):
        doc = copy.deepcopy(self.document)
        doc['orders'] = [{'id': '障碍内', 'pickup': [-500, 0], 'dropoff': [1000, 500], 'payload_kg': 1, 'deadline_minutes': 60},
                         {'id': '超时', 'pickup': [4000, 3000], 'dropoff': [-4000, -3000], 'payload_kg': 1, 'deadline_minutes': 1}]
        ScenarioDocument.model_validate(doc)
        for method in ('shortest', 'nearest'):
            result = evaluate_scenario(doc, method)
            self.assertEqual(result['metrics']['delivered'], 0)
            self.assertEqual(result['metrics']['rejected'], 2)
            self.assertIsNone(result['metrics']['p95_delivery_seconds'])
            self.assertIsNone(result['metrics']['on_time_rate_accepted'])
            self.assertTrue(all(order['explanation'].startswith('未派出') for order in result['orders']))

    def test_experiment_idempotency_history_and_persistence(self):
        scenario = self.save()
        request = ExperimentRequest(scenario_id=scenario['id'], request_id='compare')
        first = create_experiment(request)
        self.assertEqual(create_experiment(request)['id'], first['id'])
        shutdown_experiments()
        result = read_experiment(first['id'])
        self.assertEqual(result['status'], 'SUCCEEDED')
        self.assertEqual(result['input_fingerprint'], scenario['input_fingerprint'])
        self.assertEqual(len(result['result']['strategies']), 2)
        api.close_storage(); api.initialize_storage(self.path)
        self.assertEqual(read_experiment(first['id']), result)
        self.assertEqual(create_experiment(request)['id'], first['id'])
        shutdown_experiments()

    def test_pending_experiment_is_interrupted_after_restart(self):
        item, _ = api.store.workbench_create('experiment', 'unfinished', {}, {'status': 'RUNNING', 'result': None})
        api.close_storage(); api.initialize_storage(self.path)
        restored = read_experiment(item['id'])
        self.assertEqual(restored['status'], 'INTERRUPTED')
        self.assertIn('重新发起', restored['error'])

    def test_live_run_uses_frozen_scenario_and_custom_export_round_trips(self):
        self.document['obstacles'][0]['half_y'] = 500
        scenario = self.save()
        snapshot = api.create_run(api.RunRequest(scenario_id=scenario['id'], request_id='live'))
        original_jobs = copy.deepcopy(snapshot['plan']['optimized']['jobs'])
        self.document['drones'][0]['speed_mps'] = 3
        self.save('changed')
        self.assertEqual(api.run_snapshot(snapshot['id'])['plan']['optimized']['jobs'], original_jobs)
        exported = api.export_run(snapshot['id'])
        self.assertEqual(exported['schema_version'], 2)
        imported = api.import_scene(api.ImportRequest(request_id='custom-import', scene=exported))
        self.assertEqual(imported['plan']['optimized']['jobs'], original_jobs)
        api.close_storage(); api.initialize_storage(self.path)
        self.assertEqual(api.run_snapshot(snapshot['id'])['plan']['optimized']['jobs'], original_jobs)

    def test_zero_orders_and_input_fingerprint_defaults(self):
        doc = example_document(count=0)
        self.assertEqual(fingerprint(doc), fingerprint(ScenarioDocument.model_validate(doc.model_dump(mode='json'))))
        result = evaluate_scenario(doc.model_dump(mode='json'), 'shortest')
        self.assertEqual(result['metrics']['order_count'], 0)
        self.assertIsNone(result['metrics']['on_time_rate_all'])

    def test_pre_upgrade_creation_and_import_request_keys_remain_compatible(self):
        request = api.RunRequest(order_count=0, request_id='legacy-key')
        content = request.model_dump()
        content.pop('scenario_id')
        from backend.delivery_runtime import DeliveryRun
        run = DeliveryRun(114.0579, 22.5431)
        api.store.save(run, 'create:legacy-key', content)
        self.assertEqual(api.create_run(request)['id'], run.id)
        run.add_order((-3400, 100), (-3200, 500), 1, 3600)
        scene = run.export()
        legacy_content = api.SceneImport.model_validate(scene).model_dump(mode='json')
        for action in legacy_content['actions']:
            action.pop('order_id', None)
        api.store.save(run, 'scene:legacy-import', legacy_content)
        self.assertEqual(api.import_scene(api.ImportRequest(request_id='legacy-import', scene=scene))['id'], run.id)


if __name__ == '__main__': unittest.main()
