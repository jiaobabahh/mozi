"""A reviewed dispatch leg must survive every SkyMind playback path unchanged."""
import json
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

from backend.delivery_benchmark import BenchmarkScenario
from backend.delivery_evaluation import evaluate_scenario, evaluate_recovery_scenario
from backend.delivery_inputs import ImportRequest, import_run
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument, example_document, fingerprint
from backend.delivery_store import DeliveryStore
from backend.delivery_workbench import SaveScenario, save_scenario
from backend.tests.test_delivery_runtime import Clock


def snapshot():
    return dict(
        name='调度快照', city_name='深圳', center=dict(lon=114, lat=22), obstacles=[],
        stations=[dict(id='S1', name='站点-1', x=200, y=100)],
        drones=[dict(id='D1', station_id='S1', battery_percent=34, capacity_kg=1)],
        orders=[
            dict(id='O1', pickup=(-800, 0), dropoff=(200, 100), payload_kg=0.5,
                 dispatch=dict(reason='', drone_id='D1', pickup_at=0, depart_at=0,
                               remaining_seconds=-15, battery_after=23, distance_m=200,
                               path=[(100, 0), (100, 100), (200, 100)], times=[0, 20, 80])),
            dict(id='O2', pickup=(0, 0), dropoff=(200, 100), dispatch=dict(reason='站点已满')),
        ],
    )


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()

    def create(self, document=None):
        return DeliveryRun(114, 22, scenario=document or snapshot(), method='distance_eta', clock=self.clock)

    def test_current_location_and_remaining_leg_instead_of_pickup_and_return(self):
        run = self.create()
        first = run.snapshot()
        self.assertTrue(first['dispatch_snapshot'])
        self.assertEqual(first['stations'], [])
        self.assertEqual(first['orders'][0]['deadline_at'], -15)
        self.assertEqual(first['orders'][0]['state'], '配送中')
        self.assertEqual(first['orders'][1]['explanation'], '站点已满')
        self.assertEqual(first['metrics']['overdue'], 1)
        self.assertEqual(first['drones'][0]['position'], run.frame.to_geo((100, 0)))
        self.assertEqual(first['drones'][0]['battery'], 34)
        job = first['plan']['optimized']['jobs'][0]
        self.assertEqual(job['delivered_at'], job['return_at'])
        self.assertEqual(job['charge_seconds'], 0)
        self.assertEqual(job['distance_m'], 200)
        run.control('start', 1)
        self.clock.advance(20)
        mid = run.snapshot()['drones'][0]
        self.assertEqual(mid['position'], run.frame.to_geo((100, 100)))
        self.assertAlmostEqual(mid['battery'], 28.5)
        run.control('pause')
        self.clock.advance(600)
        self.assertEqual(run.snapshot()['drones'][0], mid)
        run.control('resume')
        self.clock.advance(100)
        last = run.snapshot()
        self.assertEqual(last['time'], 80)
        self.assertEqual(last['end_reason'], 'COMPLETED')
        self.assertEqual(last['metrics']['late_delivered'], 1)
        self.assertEqual(last['drones'][0]['battery'], 23)
        self.assertEqual(last['drones'][0]['position'], run.frame.to_geo((200, 100)))
        self.assertFalse({'PICKUP', 'DEPARTED', 'RETURNED'} & {e['kind'] for e in last['events']})

    def test_pending_pickup_waits_in_place(self):
        doc = snapshot()
        doc['orders'][0]['dispatch'].update(
            pickup_at=45, depart_at=165, remaining_seconds=300,
            distance_m=1905, path=[(100, 0), (-800, 0), (-800, 0), (200, 100), (200, 100)],
            times=[0, 45, 165, 235, 280])
        run = self.create(doc)
        run.control('start', 1)
        self.clock.advance(45)
        first = run.snapshot()['drones'][0]
        self.assertEqual(first['phase'], '取货中')
        self.clock.advance(100)
        self.assertEqual(first, run.snapshot()['drones'][0])
        self.clock.advance(90)
        self.assertEqual(run.snapshot()['drones'][0]['phase'], '交付中')

    def test_read_only_plan(self):
        run = self.create()
        before = run.to_record()
        for operation in [lambda: run.add_order((1, 2), (3, 4), 0.5, 120),
                          lambda: run.change_zone('Z'), lambda: run.schedule_fault('F', 'DRONE_FAILURE', 1, drone_id='D1')]:
            with self.assertRaisesRegex(ValueError, '调度快照'):
                operation()
        self.assertEqual(before, run.to_record())

    def test_preassigned_legs_cannot_be_relabelled_as_research(self):
        with self.assertRaises(HTTPException) as error:
            save_scenario(SaveScenario(scenario=snapshot(), request_id='snapshot'))
        self.assertEqual(error.exception.status_code, 422)
        for method in (evaluate_scenario, evaluate_recovery_scenario):
            with self.assertRaisesRegex(ValueError, '调度快照'):
                method(snapshot(), 'nearest')
        with self.assertRaisesRegex(ValueError, '调度快照'):
            BenchmarkScenario(document=snapshot(), scenario_id='snapshot')

    def test_persistence_recording_and_portable_replay(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        store = DeliveryStore(Path(folder) / 'sky.db')
        self.addCleanup(store.close)
        run = self.create()
        run.control('start', 1)
        self.clock.advance(40)
        expected = run.snapshot()
        store.save(run)
        self.assertTrue(store.history_list()['runs'][0]['dispatch_snapshot'])
        self.assertTrue(store.list_runs()[0]['dispatch_snapshot'])
        self.assertTrue(store.history_detail(run.id)['dispatch_snapshot'])
        frames = store.history_frames(run.id)['frames']
        self.assertEqual(frames[0]['drones'][0]['position'], run.frame.to_geo((100, 0)))
        self.assertEqual(frames[-1]['drones'], expected['drones'])
        restored = DeliveryRun.from_record(store.get(run.id), clock=self.clock, recover=True)
        export = json.loads(json.dumps(run.export()))
        imported = import_run(ImportRequest(request_id='R', scene=export))
        for replay in (restored, imported):
            actual = replay.snapshot()
            self.assertEqual(actual['state'], 'PAUSED')
            for field in ('time', 'dispatch_snapshot', 'orders', 'drones', 'plan', 'metrics'):
                self.assertEqual(actual[field], expected[field])
        export['actions'].append(dict(kind='zone', id='Z', x=0, y=0, half=100, time=1))
        with self.assertRaisesRegex(ValueError, '调度快照'):
            import_run(ImportRequest(request_id='R', scene=export))

    def test_no_device_does_not_create_fake_drones(self):
        doc = snapshot()
        doc['orders'].pop(0)
        doc['drones'] = []
        run = DeliveryRun.from_record(self.create(doc).to_record())
        run.control('start')
        self.assertEqual(run.snapshot()['end_reason'], 'COMPLETED')
        self.assertEqual(run.snapshot()['drones'], [])
        self.assertEqual(run.metrics()['rejected'], 1)
        doc['orders'][0].pop('dispatch')
        with self.assertRaises(ValueError):
            self.create(doc)

    def test_invalid_dispatch_inputs_fail_closed(self):
        for changes in [dict(times=[0, 3, 1]), dict(times=[0, 0, 1]), dict(times=[0, 2]),
                        dict(path=[(10001, 0), (100, 100), (200, 100)]),
                        dict(path=[(0, 0), (100, 100), (200, 0)]), dict(battery_after=35),
                        dict(drone_id='missing'), dict(remaining_seconds=float('nan')),
                        dict(distance_m=1), dict(pickup_at=10, depart_at=20)]:
            doc = snapshot()
            doc['orders'][0]['dispatch'].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.create(doc)
        doc = snapshot()
        doc['orders'][1].pop('dispatch')
        with self.assertRaisesRegex(ValueError, '混用'):
            self.create(doc)
        doc['orders'][1]['dispatch'] = doc['orders'][0]['dispatch']
        with self.assertRaisesRegex(ValueError, '占用'):
            self.create(doc)

    def test_sandbox_document_keeps_legacy_fingerprint(self):
        original = example_document().model_dump(mode='json')
        self.assertNotIn('dispatch', original['orders'][0])
        self.assertEqual(fingerprint(ScenarioDocument.model_validate(original)), fingerprint(original))
        self.assertNotIn('dispatch_snapshot', self.create(original).snapshot())
