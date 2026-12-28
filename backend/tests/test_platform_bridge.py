"""Boundary checks between live fulfillment and disposable SkyMind scenarios."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from backend import delivery_api
from backend import platform_bridge as bridge
from backend.fulfillment import app, store


class PlatformTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, MOZI_FULFILLMENT_DB=str(folder / 'orders.db'), MOZI_DISPATCH_MAP='')
        )
        self.auth = {name: 'Bearer ' + key for name, key in store.seed().items()}
        self.dispatch = self.auth['调度员']
        self.observer = self.auth['运维观察员']
        delivery_api.close_storage()
        self.addCleanup(delivery_api.close_storage)
        self.path = folder / 'sandbox.db'
        delivery_api.initialize_storage(self.path)

    def order(self):
        return app.purchase(
            app.Purchase(product='rice', station='海棠站', request_key='private-client-ref'),
            self.auth[store.LOCAL_CUSTOMER],
        )['id']

    def selection(self):
        key = self.order()
        return bridge.Selection(source='orders', mode='sandbox', items=[{'id': key, 'version': 1}])

    def tickets(self):
        with store.transaction(write=False) as db:
            return list(db.iterdump())

    def test_navigation_uses_an_authorized_count_without_fetching_order_details(self):
        self.order()
        count = bridge.snapshot(self.dispatch)['incidents']
        before = self.tickets()
        with patch.object(bridge, '_read_orders', side_effect=AssertionError('unexpected order read')):
            for token in (self.dispatch, self.observer):
                info = bridge.identity(token)
                self.assertEqual(set(info), {'name', 'role', 'incidents'})
                self.assertEqual(info['incidents'], count)
        self.assertEqual(self.tickets(), before)
        for token in ('', self.auth['禾田店员'], self.auth[store.LOCAL_CUSTOMER]):
            with self.assertRaises(HTTPException):
                bridge.identity(token)

    def test_example_works_without_business_rows_and_never_creates_an_order(self):
        live = bridge.snapshot(self.observer)
        self.assertEqual(live['orders'], [])
        opt = bridge.Selection(source='sample')
        before = self.tickets()
        report = bridge.preview(opt, self.observer)
        self.assertEqual(report['map_tiles'], 'osm')
        self.assertEqual(len(report['plans']), 3)
        self.assertEqual(len(report['plans'][0]['jobs']), 3)
        self.assertFalse(delivery_api.list_runs()['runs'])
        self.assertEqual(self.tickets(), before)

    def test_preview_and_link_respect_disabled_and_custom_dispatch_tiles(self):
        selection = bridge.Selection(source='sample')
        run_id = bridge.save(self.save_request(selection), self.dispatch)['id']
        custom = {'url': 'https://maps.example.test/{z}/{x}/{y}.png', 'credit': 'Test'}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'map.json'
            with patch.dict(os.environ, MOZI_DISPATCH_MAP=str(path)):
                for config, expected in [('off', None), (custom, custom), ('invalid', None)]:
                    path.write_text(json.dumps({'tiles': config}), encoding='utf-8')
                    report = bridge.preview(selection, self.observer)
                    self.assertEqual(report['map_tiles'], expected)
                    self.assertEqual(bridge.link(run_id, self.observer)['map_tiles'], expected)

    def test_foreign_role_and_observer_cannot_save(self):
        opt = bridge.Selection(source='sample')
        for token in ('', self.auth['禾田店员'], self.auth[store.LOCAL_CUSTOMER]):
            with self.assertRaises(HTTPException) as denied:
                bridge.snapshot(token)
            self.assertIn(denied.exception.status_code, (401, 403))
            with self.assertRaises(HTTPException):
                bridge.preview(opt, token)
        with self.assertRaises(HTTPException) as forbidden:
            bridge.save(self.save_request(opt), self.observer)
        self.assertEqual(forbidden.exception.status_code, 403)
        self.assertFalse(delivery_api.list_runs()['runs'])

    def save_request(self, opt):
        tag = bridge.preview(opt, self.dispatch)['revision']
        return bridge.Start(
            **opt.model_dump(), revision=tag, request_id='save-once', strategy='distance_eta'
        )

    def test_business_route_geometry_matches_the_plan_without_exposing_credentials(self):
        opt = self.selection()
        data = bridge.snapshot(self.dispatch)
        row = data['orders'][0]
        self.assertEqual(row['id'], opt.items[0].id)
        self.assertNotIn('customer', row)
        self.assertNotIn('code', row)
        self.assertNotIn('request_key', row)
        report = bridge.preview(opt, self.dispatch)
        job = report['plans'][0]['jobs'][0]
        self.assertAlmostEqual(job['pickup']['lon'], 114.0524, places=5)
        self.assertAlmostEqual(job['dropoff']['lon'], 114.0847, places=5)
        self.assertEqual(job['payload_kg'], 0.5)
        request = self.save_request(opt)
        before = self.tickets()
        with ThreadPoolExecutor(max_workers=4) as pool:
            runs = list(pool.map(lambda _: bridge.save(request, self.dispatch), range(4)))
        self.assertEqual(len({r['id'] for r in runs}), 1)
        run_id = runs[0]['id']
        self.assertEqual(len(delivery_api.list_runs()['runs']), 1)
        frame = delivery_api.run_snapshot(run_id)
        self.assertEqual(frame['state'], 'READY')
        self.assertEqual(frame['plan']['optimized'], report['plans'][2])
        record = json.dumps(delivery_api.store.get(run_id), ensure_ascii=False)
        for hidden in [row['id'], 'private-client-ref', store.LOCAL_CUSTOMER, '禾田厨房', '海棠站']:
            self.assertNotIn(hidden, record)
        self.assertEqual(bridge.snapshot(self.dispatch)['history'][0]['sources'][0]['id'], row['id'])
        self.assertEqual(self.tickets(), before)

    def test_stale_preview_rejected_and_missing_geography_never_uses_default_points(self):
        opt = self.selection()
        request = self.save_request(opt)
        with patch.dict(os.environ, MOZI_DISPATCH_MAP='no-such-config'):
            with self.assertRaises(HTTPException) as missing:
                bridge.preview(opt, self.dispatch)
            self.assertEqual(missing.exception.status_code, 422)
        with store.transaction() as db:
            db.execute("UPDATE orders SET version=version+1, stage='preparing'")
        with self.assertRaises(HTTPException) as stale:
            bridge.save(request, self.dispatch)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertFalse(delivery_api.list_runs()['runs'])

    def test_retry_after_restart_uses_original_run_even_if_order_has_changed(self):
        opt = self.selection()
        request = self.save_request(opt)
        original = bridge.save(request, self.dispatch)
        delivery_api.close_storage()
        delivery_api.initialize_storage(self.path)
        with store.transaction() as db:
            db.execute("UPDATE orders SET version=version+1, stage='cancelled'")
        self.assertEqual(bridge.save(request, self.dispatch)['id'], original['id'])
        self.assertTrue(bridge.snapshot(self.dispatch)['history'][0]['sources'][0]['changed'])
        with self.assertRaises(HTTPException) as conflict:
            bridge.save(request.model_copy(update={'strategy': 'nearest'}), self.dispatch)
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(len(delivery_api.list_runs()['runs']), 1)

    def test_supplied_mixture_duplicates_invalid_values_and_oversized_batch_are_rejected(self):
        item = {'id': 'one', 'version': 1}
        for example in (
            {'source': 'sample', 'items': [item]},
            {'source': 'orders', 'items': []},
            {'source': 'orders', 'items': [item, item]},
            {'source': 'orders', 'items': [dict(item, id=str(n)) for n in range(9)]},
            {'source': 'sample', 'fleet_size': 0},
            {'source': 'sample', 'speed_mps': True},
            {'source': 'sample', 'deadline_minutes': 181},
            {'source': 'sample', 'position': [0, 1]},
        ):
            with self.subTest(example=example), self.assertRaises(ValueError):
                bridge.Selection(**example)
        self.assertEqual(bridge.snapshot(self.dispatch)['history'], [])

    def test_queue_readiness_comes_from_the_business_planner_and_never_reserves_a_device(self):
        self.order()
        with store.transaction() as db:
            db.execute("UPDATE orders SET stage='queued',version=version+1")
        before = self.tickets()
        result = bridge.snapshot(self.observer)
        self.assertEqual(result['queued'], 1)
        self.assertEqual(result['available'], 0)
        self.assertIn('离线', result['orders'][0]['readiness'])
        self.assertEqual(before, self.tickets())
        with store.transaction() as db:
            db.execute('UPDATE orders SET manual_hold=1')
        self.assertIn('人工接管', bridge.snapshot(self.observer)['orders'][0]['readiness'])

    def test_current_weight_and_coordinates_must_match_the_reviewed_scenario(self):
        request = self.save_request(self.selection())
        with store.transaction() as db:
            db.execute("UPDATE parcel_weights SET grams=900 WHERE product='rice'")
        with self.assertRaises(HTTPException) as changed:
            bridge.save(request, self.dispatch)
        self.assertEqual(changed.exception.status_code, 409)
        self.assertEqual(bridge.snapshot(self.dispatch)['history'], [])

    def test_matching_uses_order_identity_even_for_orders_created_in_the_same_second(self):
        first = self.order()
        second = app.purchase(
            app.Purchase(product='rice', station='南门站', request_key='second-client-ref'),
            self.auth[store.LOCAL_CUSTOMER],
        )['id']
        with store.transaction() as db:
            db.execute('UPDATE orders SET created=100')
        order_ids = [second, first]
        selection = bridge.Selection(
            source='orders', mode='sandbox', items=[{'id': key, 'version': 1} for key in order_ids]
        )
        run = bridge.save(self.save_request(selection), self.dispatch)['id']
        info = bridge.link(run, self.observer)
        self.assertEqual(info['role'], 'observer')
        self.assertEqual([s['id'] for s in info['linked']['sources']], order_ids)
        self.assertEqual(info['linked']['sources'][0]['station'], '南门站')
        report = bridge.preview(selection, self.observer)
        for entry in info['linked']['sources']:
            task = next(r['task'] for r in report['routes'] if r['id']==entry['id'])
            self.assertEqual(entry['task'],task)
        for token in ('', self.auth['禾田店员']):
            with self.assertRaises(HTTPException):
                bridge.link(run, token)
        self.assertIsNone(bridge.link('unknown', self.dispatch)['linked'])
        receipt = json.dumps(bridge._receipts()[0][1], ensure_ascii=False)
        for private in [first, second, '南门站', '海棠站', '禾田厨房', store.LOCAL_CUSTOMER]:
            self.assertNotIn(private, receipt)

    def test_same_geometry_does_not_authorize_a_different_order_or_new_version(self):
        request = self.save_request(self.selection())
        other = app.purchase(
            app.Purchase(product='rice', station='海棠站', request_key='another-customer-key'),
            self.auth[store.LOCAL_CUSTOMER],
        )['id']
        with self.assertRaises(HTTPException) as wrong:
            bridge.save(
                request.model_copy(update={'items': [bridge.Item(id=other, version=1)]}), self.dispatch
            )
        self.assertEqual(wrong.exception.status_code, 409)
        with store.transaction() as db:
            db.execute('UPDATE orders SET version=2')
        with self.assertRaises(HTTPException) as fresh:
            bridge.save(
                request.model_copy(update={'items': [bridge.Item(id=request.items[0].id, version=2)]}),
                self.dispatch,
            )
        self.assertEqual(fresh.exception.status_code, 409)
        self.assertEqual(bridge.snapshot(self.observer)['history'], [])

    def test_catalog_route_round_trip_preserves_weight_without_creating_an_order(self):
        catalog = bridge.snapshot(self.dispatch)['waypoints']
        start, end = catalog['stores'][0], catalog['stations'][0]
        route = {'pickup': start['ref'], 'dropoff': end['ref'], 'grams': 650}
        selection = bridge.Selection(source='route', route=route)
        before = self.tickets()
        preview = bridge.preview(selection, self.observer)
        self.assertEqual(preview['routes'][0]['store'], start['name'])
        self.assertAlmostEqual(preview['plans'][0]['jobs'][0]['payload_kg'], 0.65)
        run = bridge.save(self.save_request(selection), self.dispatch)['id']
        linked = bridge.link(run, self.dispatch)['linked']
        self.assertEqual(linked['labels'][0]['station'], end['name'])
        self.assertEqual(linked['sources'], [])
        self.assertEqual(linked['route'], route)
        self.assertEqual(self.tickets(), before)
        for point in (start, end):
            self.assertNotIn(point['name'], json.dumps(bridge._receipts(), ensure_ascii=False))

    def test_manual_route_rejects_unknown_references_and_mixed_sources(self):
        catalog = bridge.snapshot(self.dispatch)['waypoints']
        route = {
            'pickup': catalog['stores'][0]['ref'],
            'dropoff': catalog['stations'][0]['ref'],
            'grams': 3500,
        }
        for source in ('orders', 'sample'):
            with self.assertRaises(ValueError):
                bridge.Selection(source=source, route=route)
        with self.assertRaises(ValueError):
            bridge.Selection(source='route')
        with self.assertRaises(HTTPException) as missing:
            bridge.preview(
                bridge.Selection(source='route', route={**route, 'pickup': '0' * 64}), self.observer
            )
        self.assertEqual(missing.exception.status_code, 409)
        report = bridge.preview(bridge.Selection(source='route', route=route), self.observer)
        self.assertTrue(all(len(p['rejected']) == 1 and not p['jobs'] for p in report['plans']))
        self.assertEqual(bridge.snapshot(self.dispatch)['history'], [])

    def test_linked_run_remains_addressable_beyond_recent_history(self):
        request = self.save_request(bridge.Selection(source='sample'))
        runs = [
            bridge.save(request.model_copy(update={'request_id': f'run_{i}'}), self.dispatch)['id']
            for i in range(13)
        ]
        snapshot = bridge.snapshot(self.dispatch)
        self.assertEqual(len(snapshot['history']), 12)
        earlier = next(r for r in runs if r not in {entry['id'] for entry in snapshot['history']})
        self.assertEqual(bridge.link(earlier, self.dispatch)['linked']['id'], earlier)
        self.assertEqual(bridge.link(earlier, self.dispatch)['linked']['labels'][0]['store'], '禾田厨房')
        self.assertEqual(bridge.link(earlier, self.dispatch)['linked']['sources'], [])
