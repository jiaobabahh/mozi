"""End-to-end sync against isolated SQLite stores and the actual rolling engine."""
import json
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi import HTTPException

from backend import delivery_api as api, platform_bridge as bridge
from backend.delivery_rolling import advance
from backend.fulfillment import store
from backend.tests import test_platform_continuous as fixtures


class SyncTests(unittest.TestCase):
    setUp = fixtures.ContinuousTests.setUp
    orders = fixtures.ContinuousTests.orders
    selection = fixtures.ContinuousTests.selection
    request = fixtures.ContinuousTests.request
    queued = fixtures.ContinuousTests.queued
    tickets = fixtures.ContinuousTests.tickets
    start = fixtures.ContinuousTests.start

    def prepare(self, coordinated=True):
        selection = self.queued(100)
        self.keys = [i.id for i in selection.items]
        selection.items = selection.items[:1]
        selection.coordinated = coordinated
        with store.transaction() as db:
            db.execute("UPDATE stations SET capacity=10")
        self.run, preview = self.start(selection)
        self.initial = self.request(selection,preview)
        self.run.control('pause')

    def sync(self, key='batch', token=None):
        return bridge.sync_orders(self.run.id, bridge.SyncRequest(request_id=key),
                                  token if token is not None else self.dispatch)

    def test_pause_retry_restart_finish_and_history(self):
        self.prepare()
        before = self.tickets()
        first = dict(added=3,skipped=0)
        self.assertEqual(self.sync(),first)
        self.assertEqual(self.sync(),first)
        self.assertEqual(self.run.state,'PAUSED')
        self.assertEqual(len(self.run.orders),1)
        self.assertEqual(self.run.pending_order_count,3)
        self.assertEqual(self.run.elapsed,0)
        rid = self.run.id
        api.close_storage()
        api.initialize_storage(self.path)
        self.run = api.get_run(rid)
        self.assertEqual(self.sync(),first)
        self.assertEqual(self.sync('again')['added'],0)
        self.assertEqual(bridge.save(self.initial,self.dispatch)['id'],rid)
        linked = bridge.link(rid,self.observer)['linked']
        self.assertEqual(linked['planned'],1)
        self.assertEqual({i['id'] for i in linked['sources']},set(self.keys))
        self.assertEqual(sum(i.get('synced',False) for i in linked['sources']),3)
        self.assertTrue(all(not i['changed'] for i in linked['sources']))
        self.run.clock = lambda: 0
        self.run.control('resume')
        advance(self.run,20000)
        api.store.save(self.run)
        self.assertEqual(self.run.metrics()['on_time'],4)
        self.assertLess(len(self.run.jobs),4)
        self.assertEqual(self.tickets(),before)
        with self.assertRaises(HTTPException) as error:
            self.sync('stopped')
        self.assertEqual(error.exception.status_code,409)
        self.assertEqual(self.sync(),first)

    def test_two_requests_racing_register_each_parcel_once(self):
        self.prepare()
        self.run.control('resume')
        advance(self.run,10)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.sync, ['first','second']))
        self.assertEqual(sorted(r['added'] for r in results),[0,3])
        self.assertEqual(len(self.run.orders),4)
        self.assertEqual([i['release_at'] for i in self.run.rolling['inputs']],[0,10,10,10])
        self.assertEqual(len(self.run.jobs),1)

    def test_skip_hold_preparation_expired_and_take_current_priority(self):
        self.prepare()
        with store.transaction() as db:
            db.execute('UPDATE orders SET manual_hold=1 WHERE id=?',(self.keys[1],))
            db.execute("UPDATE orders SET stage='preparing' WHERE id=?",(self.keys[2],))
            db.execute("UPDATE orders SET priority=2 WHERE id=?",(self.keys[3],))
            db.execute('INSERT INTO order_routes(order_id,goal,closed,due,anchor) VALUES(?,?,?,?,?)',
                       (self.keys[3],'distance','direct',store.now()+700,store.now()))
        self.assertEqual(self.sync(),dict(added=1,skipped=1))
        rule = self.run.continuous['tasks']['同步-002']
        self.assertEqual((rule['priority'],rule['goal'],rule['closed']),(2,'distance','direct'))
        self.assertTrue(0<rule['deadline']<=700)
        with store.transaction() as db:
            db.execute('UPDATE orders SET manual_hold=0,created=created-20000 WHERE id=?',(self.keys[1],))
        self.assertEqual(self.sync('expired'),dict(added=0,skipped=1))

    def test_capacity_is_not_released_by_an_unconfirmed_handoff(self):
        self.prepare()
        with store.transaction() as db:
            db.execute('UPDATE stations SET capacity=1')
        self.assertEqual(self.sync()['added'],2)  # the other station has two waiting candidates
        self.run.control('resume')
        advance(self.run,20000)
        self.assertEqual(self.run.metrics()['delivered'],2)
        self.assertTrue(any('取餐位' in o.get('explanation','') for o in self.run.orders))

    def test_write_failure_rolls_back_tasks_ledger_and_input(self):
        self.prepare()
        previous = self.run.to_record()
        with (patch.object(api.store,'save',side_effect=sqlite3.OperationalError('test')),
              self.assertLogs('backend.delivery_api',level='ERROR'), self.assertRaises(HTTPException) as error):
            self.sync()
        self.assertEqual(error.exception.status_code,503)
        self.assertEqual(previous['rolling'],self.run.rolling)
        self.assertEqual(previous['events'],self.run.events)
        self.assertEqual(self.sync()['added'],3)

    def test_no_business_names_or_sync_keys_in_portable_exports(self):
        self.prepare()
        self.sync()
        exported = self.run.export_current()
        self.assertNotIn('sync',exported['checkpoint']['rolling'])
        for artifact in (exported,self.run.snapshot(),api.store.history_detail(self.run.id)):
            raw = json.dumps(artifact,ensure_ascii=False)
            for name in (*self.keys,'禾田厨房','海棠站','D-01','merchant_ref',bridge._order_ref(self.keys[-1])):
                self.assertNotIn(name,raw)

    def test_only_dispatch_and_only_coordinated_business_runs(self):
        self.prepare(False)
        for auth in ('',self.observer,self.auth['禾田店员']):
            with self.assertRaises(HTTPException) as error:
                self.sync(token=auth)
            self.assertIn(error.exception.status_code,(401,403))
        with self.assertRaises(HTTPException) as error:
            self.sync()
        self.assertEqual(error.exception.status_code,409)
        self.assertEqual(len(self.run.rolling['inputs']),1)
