"""Regression checks for the shared order policy, snapshots and transaction semantics."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import get_args
from unittest.mock import patch

from fastapi import HTTPException

from backend.fulfillment import app, store
from backend.fulfillment.lifecycle import FRESH, PICKUP_TIMEOUT, TRANSITIONS, actions
from backend.fulfillment.workflow import ROLES, STAGES


class OrderPolicyTests(unittest.TestCase):
    def test_all_public_actions_have_a_rule_and_reachable_stage(self):
        self.assertEqual(tuple(TRANSITIONS), get_args(app.Change.model_fields['action'].annotation))
        for action, rule in TRANSITIONS.items():
            with self.subTest(action=action):
                self.assertIn(rule.role, ROLES)
                self.assertTrue(rule.sources)
                self.assertTrue(set(rule.sources) <= STAGES.keys())
                if rule.target is not None:
                    self.assertIn(rule.target, STAGES)
                for stage in rule.sources:
                    order = dict(
                        stage=stage,
                        manual_hold=(action == 'resume'),
                        changed=1,
                        enabled=False,
                        pickup_reported=(action == 'undo_collect'),
                    )
                    self.assertIn(action, actions({'role': rule.role}, order, 5000))
                    self.assertEqual([], actions({'role': 'observer'}, order, 5000))

    def test_time_sensitive_permissions_at_the_exact_cutoff(self):
        actor = {'role': 'dispatch'}
        pickup = dict(stage='ready', changed=100, pickup_reported=True)
        self.assertEqual([], actions(actor, pickup, 99 + PICKUP_TIMEOUT))
        self.assertEqual(['resolve_pickup'], actions(actor, pickup, 100 + PICKUP_TIMEOUT))
        self.assertEqual(['undo_collect'], actions({'role': 'customer'}, pickup, 100 + PICKUP_TIMEOUT))
        assigned = dict(stage='assigned', manual_hold=False, enabled=True, heartbeat=100)
        self.assertEqual(['assign', 'priority', 'takeover'], actions(actor, assigned, 100 + FRESH))
        self.assertEqual(
            ['assign', 'priority', 'takeover', 'record_load'], actions(actor, assigned, 101 + FRESH)
        )


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ, MOZI_FULFILLMENT_DB=str(Path(folder) / 'test.sqlite3'), MOZI_DISPATCH_MAP=''
            )
        )
        self.auth = {k: 'Bearer ' + v for k, v in store.seed().items()}

    def test_query_connection_refuses_accidental_writes(self):
        with store.transaction(write=False) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('UPDATE stations SET capacity=99')
        with store.transaction() as db:
            self.assertEqual(2, db.execute("SELECT capacity FROM stations WHERE id='海棠站'").fetchone()[0])
            db.execute('UPDATE stations SET capacity=1')

    def test_business_denial_translates_to_http_after_rollback(self):
        # Syncing overdue reservations is itself a write. A stale user action must roll that back too.
        customer = self.auth[store.LOCAL_CUSTOMER]
        oid = app.purchase(
            app.Purchase(
                product='rice', station='海棠站', request_key='scheduled', scheduled=store.now() + 120
            ),
            customer,
        )['id']
        with store.transaction() as db:
            db.execute('UPDATE orders SET scheduled=1')
        with self.assertRaises(HTTPException) as denied:
            app.change(oid, app.Change(action='cancel', version=1), customer)
        self.assertEqual(
            (409, '订单已更新，请刷新'), (denied.exception.status_code, denied.exception.detail)
        )
        with store.transaction(write=False) as db:
            self.assertEqual(
                ('reserved', 1), tuple(db.execute('SELECT stage,version FROM orders').fetchone())
            )
            self.assertEqual(
                1, db.execute('SELECT count(*) FROM events WHERE order_id=?', (oid,)).fetchone()[0]
            )

    def _seed_trips(self, start, stop):
        stamp = store.now()
        with store.transaction() as db:
            for i in range(start, stop):
                device, oid = f'test-{i}', f'job-{i}'
                db.execute("INSERT INTO devices VALUES(?,'东区配送',1,?,?)", (device, stamp, stamp))
                db.execute(
                    """INSERT INTO orders(id,customer,request_key,product,store,amount,station,stage,
                              device,created,changed) VALUES(?,?,?,'rice','禾田厨房',2200,'海棠站','transit',?,?,?)""",
                    (oid, store.LOCAL_CUSTOMER, oid, device, stamp, stamp),
                )
                db.execute(
                    """INSERT INTO position_reports(order_id,device,latitude,longitude,at)
                              VALUES(?,?,22.534,114.054,?)""",
                    (oid, device, stamp),
                )

    def _snapshot(self, portal, name):
        statements = []
        connect = sqlite3.connect

        def traced(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db

        with patch('sqlite3.connect', side_effect=traced):
            view = app.workspace(portal, self.auth[name])
        return view['orders'], len(statements)

    def test_forecast_reads_are_batched_and_scoped(self):
        self._seed_trips(0, 1)
        _, single = self._snapshot('dispatch', '调度员')
        self._seed_trips(1, 16)
        dispatch, many = self._snapshot('dispatch', '调度员')
        self.assertEqual(16, len(dispatch))
        self.assertTrue(all('flight' in row and row['eta']['at'] for row in dispatch))
        customer, _ = self._snapshot('customer', store.LOCAL_CUSTOMER)
        self.assertEqual(10, len(customer))
        for row in customer:
            self.assertTrue(row['eta']['at'])
            self.assertFalse({'flight', 'device', 'plan', 'battery', 'latitude', 'longitude'} & row.keys())
        self.assertEqual(single, many)


if __name__ == '__main__':
    unittest.main()
