"""Reproducibility at the public benchmark, archive and HTTP boundaries."""
import copy
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from backend.delivery_benchmark import BenchmarkScenario, benchmark_metrics, create_comparison, evaluate_strategy
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import example_document
from backend.delivery_store import DeliveryStore
from backend.delivery_benchmark import METRIC_DEFINITIONS


def scenario(count=3, **changes):
    document = example_document(114.0579, 22.5431, 'benchmark', 42, count).model_dump(mode='json')
    return {'scenario_id': 'fixture-v1', 'document': document, **changes}


def simple_scene(**changes):
    data = scenario(0)
    data['document'].update(stations=[{'id': 'S1', 'name': 'station', 'x': 0, 'y': 0}],
                            drones=[{'id': 'D1', 'station_id': 'S1', 'speed_mps': 10}], obstacles=[],
                            orders=[{'id': 'O1', 'pickup': [1000, 0], 'dropoff': [2000, 0],
                                     'payload_kg': 1, 'deadline_minutes': 60}])
    data.update(changes)
    return data


class BenchmarkTests(unittest.TestCase):
    def test_flight_failure_is_reproducible_and_counts_only_executed_distance(self):
        spec = simple_scene(fault_plan=[{'id': 'flight', 'kind': 'DRONE_FAILURE', 'at': 10, 'drone_id': 'D1'}])
        first = evaluate_strategy(spec, 'nearest', comparison_id='fault')
        again = evaluate_strategy(spec, 'nearest', comparison_id='fault')
        self.assertEqual(first, again)
        metrics = first['metrics']
        self.assertEqual((metrics['delivered_count'], metrics['failed_count'], metrics['fault_event_count']), (0, 1, 1))
        self.assertEqual(metrics['simulation_end_time_seconds'], 40)
        self.assertAlmostEqual(metrics['executed_horizontal_distance_m'], 100, places=5)
        self.assertEqual(first['faults'][0]['status'], 'TRIGGERED')
        self.assertTrue(first['drones'][0]['faulted'])
        self.assertEqual(first['drones'][0]['position']['alt'], 0)
        self.assertEqual(metrics['average_delivery_seconds'], None)

    def test_preflight_failure_never_takes_off_and_unmet_fault_is_reported(self):
        preflight = simple_scene(fault_plan=[{'id': 'blocked', 'kind': 'ROUTE_UNREACHABLE', 'at': 0, 'order_id': 'O1'}])
        result = evaluate_strategy(preflight, 'shortest', comparison_id='preflight')
        self.assertEqual(result['metrics']['failed_count'], 1)
        self.assertEqual(result['metrics']['executed_horizontal_distance_m'], 0)
        self.assertEqual(result['metrics']['departed_count'], 0)
        self.assertFalse(any(e['kind'] == 'DEPARTED' for e in result['events']))
        late_fault = simple_scene(fault_plan=[{'id': 'future', 'kind': 'DRONE_FAILURE', 'at': 5000, 'order_id': 'O1'}])
        result = evaluate_strategy(late_fault, 'shortest', comparison_id='unmet')
        self.assertEqual(result['faults'][0]['status'], 'SKIPPED')
        self.assertEqual(result['metrics']['fault_event_count'], 0)
        self.assertEqual(result['metrics']['delivered_count'], 1)

    def test_late_success_uses_delivered_denominator_and_does_not_count_as_failure(self):
        clock = [0.0]
        run = DeliveryRun(114.0579, 22.5431, clock=lambda: clock[0])
        run.add_order((-3400, 100), (-2400, 500), 1, 147.14)
        run.change_zone('detour', -2800, 300, 150)
        run.control('start', 1)
        clock[0] = 1000
        run.snapshot()
        metrics = benchmark_metrics(run, 1)
        self.assertEqual((metrics['delivered_count'], metrics['late_delivered_count'], metrics['failed_count']), (1, 1, 0))
        self.assertEqual(metrics['on_time_rate_delivered'], 0)
        self.assertGreater(metrics['average_delivery_seconds'], 147.14)
        self.assertEqual(metrics['p95_delivery_seconds'], metrics['average_delivery_seconds'])

    def test_zero_orders_all_rejected_and_unreleased_have_explicit_observation_status(self):
        empty = evaluate_strategy(scenario(0), 'shortest', comparison_id='empty')
        self.assertEqual(empty['completion_status'], 'EMPTY')
        self.assertEqual(empty['metrics']['simulation_end_time_seconds'], 0)
        for key in ('average_delivery_seconds', 'p95_delivery_seconds', 'on_time_rate_all', 'on_time_rate_accepted', 'on_time_rate_delivered', 'average_wait_seconds', 'energy_consumption_wh'):
            self.assertIsNone(empty['metrics'][key])
        rejected = simple_scene()
        rejected['document']['orders'][0]['payload_kg'] = 50
        result = evaluate_strategy(rejected, 'nearest', comparison_id='rejected')
        self.assertEqual(result['completion_status'], 'COMPLETED')
        self.assertEqual((result['metrics']['rejected_count'], result['metrics']['delivered_count']), (1, 0))
        self.assertEqual(result['metrics']['on_time_rate_all'], 0)
        self.assertIsNone(result['metrics']['on_time_rate_accepted'])
        future = simple_scene(max_sim_seconds=10, release_schedule=[{'order_id': 'O1', 'released_at': 20}],
                              fault_plan=[{'id': 'future', 'kind': 'DRONE_FAILURE', 'at': 30, 'order_id': 'O1'}])
        result = evaluate_strategy(future, 'shortest', comparison_id='cutoff')
        self.assertEqual(result['completion_status'], 'TIME_LIMIT')
        self.assertEqual((result['metrics']['unreleased_count'], result['metrics']['pending_count']), (1, 1))
        self.assertIsNone(result['metrics']['simulation_end_time_seconds'])
        self.assertEqual(result['metrics']['observed_sim_seconds'], 10)
        self.assertEqual(result['faults'][0]['status'], 'NOT_REGISTERED')

    def test_horizon_does_not_count_future_delivery_and_includes_boundary_completion(self):
        partial = evaluate_strategy(simple_scene(max_sim_seconds=10), 'distance_eta', comparison_id='limit')
        self.assertEqual(partial['completion_status'], 'TIME_LIMIT')
        self.assertEqual(partial['metrics']['delivered_count'], 0)
        self.assertIsNone(partial['metrics']['average_delivery_seconds'])
        full = evaluate_strategy(simple_scene(max_sim_seconds=460), 'distance_eta', comparison_id='boundary')
        self.assertEqual(full['completion_status'], 'COMPLETED')
        self.assertAlmostEqual(full['metrics']['simulation_end_time_seconds'], 460, places=6)
        self.assertAlmostEqual(full['metrics']['executed_horizontal_distance_m'], 4000, places=5)

    def test_observed_initial_state_and_orders_are_equal_across_strategies_and_isolated(self):
        spec = simple_scene(release_schedule=[{'order_id': 'O1', 'released_at': 25}])
        original = copy.deepcopy(spec)
        results = [evaluate_strategy(spec, m, comparison_id='fair') for m in ('shortest', 'nearest', 'distance_eta')]
        self.assertEqual(len({r['initial_state_fingerprint'] for r in results}), 1)
        for result in results:
            self.assertEqual(result['orders'][0]['created_at'], 25)
            self.assertEqual(result['orders'][0]['id'], 'O1')
            self.assertEqual(result['metrics']['delivered_count'], 1)
        results[0]['orders'][0]['pickup_local'][0] = 9999
        results[0]['drones'][0]['position']['alt'] = -999
        self.assertEqual(results[1]['orders'][0]['pickup_local'][0], 1000)
        self.assertEqual(spec, original)

    def test_service_restart_does_not_rewrite_unchanged_ready_archive(self):
        from backend import delivery_api as api
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'old.sqlite3'
            api.close_storage()
            database = api.initialize_storage(path)
            run = DeliveryRun(114, 22, clock=lambda: 0)
            api.register_run(run, 'old-ready', {})
            before = database.history_detail(run.id)
            api.close_storage()
            try:
                database = api.initialize_storage(path)
                self.assertEqual(database.history_detail(run.id), before)
            finally:
                api.close_storage()

    def test_fault_for_delayed_rejected_order_is_skipped_without_engine_failure(self):
        data = simple_scene(release_schedule=[{'order_id': 'O1', 'released_at': 20}],
                            fault_plan=[{'id': 'late-rejected', 'kind': 'DRONE_FAILURE', 'at': 30, 'order_id': 'O1'}])
        data['document']['orders'][0]['payload_kg'] = 50
        result = evaluate_strategy(data, 'shortest', comparison_id='reject-fault')
        self.assertEqual(result['completion_status'], 'COMPLETED')
        self.assertEqual(result['faults'][0]['status'], 'SKIPPED')
        self.assertEqual(result['metrics']['rejected_count'], 1)

    def test_comparison_persists_three_distinct_archives_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bench.sqlite3'
            store = DeliveryStore(path)
            spec = BenchmarkScenario.model_validate(scenario())
            try:
                result = create_comparison(store, 'first', spec)
                again = create_comparison(store, 'first', spec)
                self.assertEqual(result, again)
                self.assertEqual([r['algorithm'] for r in result['result']], ['shortest', 'nearest', 'distance_eta'])
                self.assertEqual(len({r['associated_run_id'] for r in result['result']}), 3)
                self.assertEqual(len({r['initial_conditions_fingerprint'] for r in result['result']}), 1)
                for child in result['result']:
                    self.assertEqual(store.history_detail(child['associated_run_id'])['method'], child['algorithm'])
                self.assertEqual(store.history_list()['total'], 3)
            finally:
                store.close()
            restored = DeliveryStore(path)
            try:
                self.assertEqual(restored.workbench_get('comparison', result['id']), result)
                self.assertEqual(restored.history_list()['total'], 3)
            finally:
                restored.close()

    def test_repeat_run_is_deterministic_and_does_not_mutate_input(self):
        data = scenario()
        original = copy.deepcopy(data)
        first = evaluate_strategy(BenchmarkScenario.model_validate(data), 'shortest', comparison_id='repeat')
        second = evaluate_strategy(BenchmarkScenario.model_validate(data), 'shortest', comparison_id='repeat')
        self.assertEqual(first, second)
        self.assertEqual(data, original)
        self.assertEqual(first['completion_status'], 'COMPLETED')
        self.assertEqual(first['metrics']['delivered_count'], 3)
        self.assertEqual(first['metrics']['pending_count'], 0)
        self.assertEqual(first['metrics']['on_time_rate_all'], 1)

    def test_policy_tolerance_and_metric_definitions_are_explicit(self):
        result = evaluate_strategy(simple_scene(distance_tolerance=.2), 'distance_eta', comparison_id='tolerance')
        self.assertEqual(result['policy_parameters'], {'distance_tolerance': .2})
        self.assertEqual(result['orders'][0]['policy']['distance_tolerance'], .2)
        self.assertEqual(set(METRIC_DEFINITIONS), set(result['metrics']))
        self.assertEqual(METRIC_DEFINITIONS['executed_horizontal_distance_m']['unit'], 'm')
        self.assertEqual(METRIC_DEFINITIONS['on_time_rate_accepted']['denominator'], 'accepted_count')

    def test_mixed_success_and_failure_share_no_outcomes_or_fault_counts(self):
        data = simple_scene(fault_plan=[{'id': 'failure', 'kind': 'DRONE_FAILURE', 'at': 10, 'order_id': 'O1'}])
        data['document']['stations'].append({'id': 'S2', 'name': 'station2', 'x': -3000, 'y': 0})
        data['document']['drones'].append({'id': 'D2', 'station_id': 'S2', 'speed_mps': 10})
        data['document']['orders'].append({'id': 'O2', 'pickup': [-2900, 0], 'dropoff': [-2500, 0], 'payload_kg': 1, 'deadline_minutes': 60})
        result = evaluate_strategy(data, 'nearest', comparison_id='mixed')
        self.assertEqual((result['metrics']['delivered_count'], result['metrics']['failed_count']), (1, 1))
        self.assertEqual(result['metrics']['on_time_rate_all'], .5)
        self.assertEqual(result['metrics']['on_time_rate_accepted'], .5)
        self.assertEqual(result['metrics']['on_time_rate_delivered'], 1)
        self.assertEqual(result['metrics']['fault_event_count'], 1)

    def test_invalid_protocols_fail_before_any_run(self):
        invalid = [simple_scene(step_seconds=1, max_sim_seconds=86400),
                   simple_scene(fault_plan=[{'id': 'x', 'kind': 'DRONE_FAILURE', 'at': 5, 'drone_id': 'missing'}]),
                   simple_scene(release_schedule=[]), simple_scene(distance_tolerance=float('nan')),
                   simple_scene(release_schedule=[{'order_id': 'O1', 'released_at': 20}],
                                fault_plan=[{'id': 'x', 'kind': 'ROUTE_UNREACHABLE', 'at': 20, 'order_id': 'O1'}])]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValueError):
                BenchmarkScenario.model_validate(data)

    def test_clock_step_does_not_move_exact_fault_or_delivery_checkpoints(self):
        options = dict(fault_plan=[{'id': 'flight', 'kind': 'DRONE_FAILURE', 'at': 13.25, 'drone_id': 'D1'}])
        first = evaluate_strategy(simple_scene(step_seconds=1, **options), 'nearest', comparison_id='step')
        second = evaluate_strategy(simple_scene(step_seconds=60, **options), 'nearest', comparison_id='step')
        self.assertEqual(first['metrics'], second['metrics'])
        self.assertEqual(first['events'], second['events'])
        self.assertEqual(first['faults'], second['faults'])

    def test_phase_condition_can_trigger_for_one_strategy_and_skip_for_another(self):
        data = scenario()
        target = data['document']['orders'][2]['id']
        data['fault_plan'] = [{'id': 'phase', 'kind': 'DRONE_FAILURE', 'at': 10, 'order_id': target}]
        shortest = evaluate_strategy(data, 'shortest', comparison_id='phases')
        nearest = evaluate_strategy(data, 'nearest', comparison_id='phases')
        self.assertEqual(shortest['faults'][0]['status'], 'SKIPPED')
        self.assertEqual(nearest['faults'][0]['status'], 'TRIGGERED')
        self.assertEqual(shortest['initial_conditions_fingerprint'], nearest['initial_conditions_fingerprint'])

    def test_delivery_mean_p95_wait_and_return_time_use_different_observations(self):
        data = simple_scene()
        second = copy.deepcopy(data['document']['orders'][0])
        second['id'] = 'O2'
        data['document']['orders'].append(second)
        metrics = evaluate_strategy(data, 'shortest', comparison_id='worked-example')['metrics']
        # 100 + 30 + 100 + 30 = 260 to first delivery; 200 back.
        # Second delivery is at 460 + 260 = 720, final return at 920.
        self.assertAlmostEqual(metrics['average_delivery_seconds'], 490, places=6)
        self.assertAlmostEqual(metrics['p95_delivery_seconds'], 720, places=6)
        self.assertAlmostEqual(metrics['average_wait_seconds'], 230, places=6)
        self.assertAlmostEqual(metrics['simulation_end_time_seconds'], 920, places=6)

    def test_separate_comparisons_keep_every_raw_run_but_repeat_behavior(self):
        with tempfile.TemporaryDirectory() as directory:
            store = DeliveryStore(Path(directory) / 'repetitions.sqlite3')
            try:
                first = create_comparison(store, 'one', simple_scene())
                second = create_comparison(store, 'two', simple_scene())
                self.assertNotEqual(first['id'], second['id'])
                self.assertEqual([r['result_fingerprint'] for r in first['result']],
                                 [r['result_fingerprint'] for r in second['result']])
                self.assertEqual(len({r['associated_run_id'] for c in (first, second) for r in c['result']}), 6)
                self.assertEqual(store.history_list()['total'], 6)
                self.assertEqual(store.workbench_get('comparison', first['id']), first)
            finally:
                store.close()

    def test_interrupted_comparison_keeps_input_and_completed_children_without_resuming(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'interrupted.sqlite3'
            spec = BenchmarkScenario.model_validate(simple_scene())
            store = DeliveryStore(path)
            item, _ = store.workbench_create('comparison', 'interrupted', spec.model_dump(mode='json'),
                                            {'status': 'RUNNING', 'document': spec.model_dump(mode='json'), 'result': []})
            child = evaluate_strategy(spec, 'shortest', comparison_id=item['id'], store=store)
            store.comparison_update(item['id'], result=[child])
            store.close()
            store = DeliveryStore(path)
            try:
                restored = create_comparison(store, 'interrupted', spec)
                self.assertEqual(restored['status'], 'INTERRUPTED')
                self.assertEqual(restored['result'], [child])
                self.assertEqual(restored['document'], spec.model_dump(mode='json'))
                self.assertEqual(store.history_list()['total'], 1)
            finally:
                store.close()


class BenchmarkApiTests(unittest.TestCase):
    def setUp(self):
        from fastapi import FastAPI
        from backend import delivery_api, delivery_workbench, delivery_benchmark_api
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'api.sqlite3'
        self.api = delivery_api
        self.api.close_storage()
        self.database = self.api.initialize_storage(self.path)
        self.app = FastAPI()
        for router in (delivery_api.router, delivery_workbench.router, delivery_benchmark_api.router):
            self.app.include_router(router)
        document = simple_scene()['document']
        saved = self.request('POST', '/api/delivery/scenarios', {'request_id': 'scene', 'scenario': document})[1]
        self.data = {'request_id': 'comparison', 'scenario': {'scenario_id': saved['id'], 'document': saved['document']}}

    def tearDown(self):
        self.api.close_storage()
        self.directory.cleanup()

    def request(self, method, path, body=None, query=b''):
        async def send_request():
            messages = []
            async def receive():
                return {'type': 'http.request', 'body': json.dumps(body or {}).encode(), 'more_body': False}
            async def send(message):
                messages.append(message)
            await self.app({'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.4'},
                            'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path,
                            'raw_path': path.encode(), 'query_string': query, 'root_path': '',
                            'headers': [(b'content-type', b'application/json')],
                            'server': ('test', 80), 'client': ('127.0.0.1', 1)}, receive, send)
            status = next(m['status'] for m in messages if m['type'] == 'http.response.start')
            return status, json.loads(b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body'))
        return asyncio.run(send_request())

    def compare(self):
        status, item = self.request('POST', '/api/delivery/benchmarks', self.data)
        self.assertEqual(status, 200)
        self.assertEqual(item['status'], 'FINISHED')
        return item

    def test_create_list_read_and_duplicate_request_are_bound_to_one_comparison(self):
        item = self.compare()
        self.assertEqual(self.compare(), item)
        self.assertEqual(self.request('GET', f"/api/delivery/benchmarks/{item['id']}")[1], item)
        self.assertEqual(len(self.request('GET', '/api/delivery/benchmarks')[1]['comparisons']), 1)
        self.data['scenario']['distance_tolerance'] = .3
        self.assertEqual(self.request('POST', '/api/delivery/benchmarks', self.data)[0], 409)

    def test_unknown_or_changed_scenario_and_invalid_comparison_id_are_rejected(self):
        self.data['scenario']['document']['orders'][0]['payload_kg'] = 2
        self.assertEqual(self.request('POST', '/api/delivery/benchmarks', self.data)[0], 409)
        self.data['scenario']['scenario_id'] = 'missing'
        self.assertEqual(self.request('POST', '/api/delivery/benchmarks', self.data)[0], 404)
        self.assertEqual(self.request('GET', '/api/delivery/benchmarks/missing')[0], 404)
        self.assertEqual(self.request('GET', '/api/delivery/benchmarks/bad!')[0], 422)

    def test_queries_and_exports_preserve_live_run_and_existing_history(self):
        live_clock = [0.0]
        run = DeliveryRun(114, 22, order_count=1, clock=lambda: live_clock[0])
        self.api.register_run(run, 'live', {})
        run.control('start', 1)
        self.database.save(run)
        before = run.to_record()
        old_history = self.database.history_detail(run.id)
        live_clock[0] = 100
        item = self.compare()
        for child in item['result']:
            status, exported = self.request('GET', f"/api/delivery/history/{child['associated_run_id']}/export", query=b'format=json')
            self.assertEqual(status, 200)
            self.assertEqual(exported['experiment']['run_id'], child['associated_run_id'])
            self.assertEqual(exported['experiment']['algorithm']['id'], child['algorithm'])
            self.assertEqual(exported['metrics']['delivered'], child['metrics']['delivered_count'])
            self.assertEqual(exported['events'], child['events'])
        self.assertEqual(self.database.history_detail(run.id), old_history)
        self.assertEqual(run.to_record(), before)
        self.assertEqual(set(self.api.runs), {run.id})

    def test_restarted_service_reads_identical_report_and_archives(self):
        item = self.compare()
        self.api.close_storage()
        self.database = self.api.initialize_storage(self.path)
        self.assertEqual(self.request('GET', f"/api/delivery/benchmarks/{item['id']}")[1], item)
        for child in item['result']:
            self.assertEqual(self.database.history_detail(child['associated_run_id'])['end_reason'], 'COMPLETED')
