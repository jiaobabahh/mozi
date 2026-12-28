"""The platform projects live state without acquiring any business resources."""

import json
import sqlite3
import unittest
from itertools import product
from unittest.mock import patch

from backend.fulfillment.dispatching import Planner, begin_leg
from backend.fulfillment.forecast import forecast, manual_leg
from backend.fulfillment.lifecycle import FRESH
from backend.fulfillment.store import SCHEMA


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', MOZI_DISPATCH_MAP=''))
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA + """
            INSERT INTO products VALUES('rice','鸡肉饭','禾田厨房',2200);
            INSERT INTO parcel_weights VALUES('rice',500);
            INSERT INTO stations VALUES ('海棠站',1);
            INSERT INTO charge_sites VALUES ('海棠站',2);
            INSERT INTO devices VALUES ('D1','东',1,1000,1000),('D2','西',1,1000,1000);
            INSERT INTO device_status VALUES ('D1',22.5475,114.0500,1000,90,1200,0,1000),
                                             ('D2',22.5475,114.0524,1000,75,750,0,1000);
            INSERT INTO orders(id,customer,request_key,product,store,amount,station,stage,created,changed)
                VALUES ('A','secret user','secret key','rice','禾田厨房',2200,'海棠站','queued',840,950);
        """)

    def snapshot(self, **overrides):
        row = self.db.execute("SELECT o.*,w.grams FROM orders o JOIN parcel_weights w "
                              "ON o.product=w.product WHERE o.id='A'").fetchone()
        self.db.execute('PRAGMA query_only=ON')
        try:
            return forecast(self.db, [dict(row, **overrides)], 1000, 20)
        finally:
            self.db.execute('PRAGMA query_only=OFF')

    def task(self):
        return self.snapshot()['tasks'][0]

    def test_candidate_uses_same_dispatch_energy_timing_and_closed_corridor(self):
        self.db.execute("INSERT INTO order_routes(order_id,closed) VALUES('A','express')")
        data = self.snapshot()
        self.assertNotIn('secret', json.dumps(data))
        task = data['tasks'][0]
        self.assertEqual((task['due'], task['remaining_seconds']), (2040, 1040))
        row = self.db.execute('SELECT * FROM orders').fetchone()
        choices = Planner(self.db, 1000).compare(row)['devices']
        for c in task['candidates']:
            choice = next(d for d in choices if d['id'] == c['device'])
            self.assertTrue(c['eligible'])
            self.assertEqual(c['action'], 'assign')
            self.assertEqual(c['lane'], 'direct')
            self.assertEqual(c['seconds'], choice['seconds'])
            self.assertEqual(c['battery_after'], choice['energy']['arrival_pct'])
            self.assertEqual(c['times'][-1], c['seconds'])
            self.assertEqual(c['times'][0], 0)
            self.assertEqual(len(c['times']), len(c['path']))
            self.assertEqual(c['times'], sorted(c['times']))
            self.assertEqual(c['depart_at'] - c['pickup_at'], 120)

    def test_all_dialog_preference_combinations_agree_with_the_dispatch_planner(self):
        order = self.db.execute('SELECT * FROM orders').fetchone()
        options = product(('time', 'distance', 'energy'), ('', 'direct', 'express', 'eco'), (23, 50, 86))
        for goal, closed, battery in options:
            with self.subTest(goal=goal, closed=closed, battery=battery):
                self.db.execute("INSERT OR REPLACE INTO order_routes(order_id,goal,closed) VALUES('A',?,?)",
                                (goal, closed))
                self.db.execute('UPDATE device_status SET battery=?', (battery,))
                choices = Planner(self.db, 1000).compare(order)['devices']
                for candidate in self.task()['candidates']:
                    choice = next(d for d in choices if d['id'] == candidate['device'])
                    self.assertEqual(candidate['eligible'], choice['selectable'])
                    self.assertEqual(candidate['battery_after'], choice['energy']['arrival_pct'])
                    self.assertEqual(candidate['seconds'], choice['seconds'])
                    self.assertNotEqual(candidate['lane'], closed)

    def test_keep_reservation_and_due_when_reassigning_an_offline_device(self):
        self.db.execute("UPDATE orders SET stage='assigned',device='D1'")
        self.db.execute("UPDATE devices SET enabled=0 WHERE id='D1'")
        begin_leg(self.db, 'A', 980, 1050)
        task = self.task()
        self.assertEqual(task['remaining_seconds'], 50)
        old, new = task['candidates']
        self.assertFalse(old['eligible'])
        self.assertEqual(new['action'], 'reassign')
        self.assertTrue(new['eligible'])
        self.assertGreater(new['seconds'], task['remaining_seconds'])
        self.assertIn('离线', old['reason'])

    def test_loaded_task_never_restarts_at_store_or_uses_previous_leg(self):
        self.db.execute("UPDATE orders SET stage='transit',device='D1'")
        report = "INSERT INTO position_reports(order_id,device,latitude,longitude,at) VALUES('A','D1',22.55,?,1000)"
        self.db.execute(report, (114.05,))
        begin_leg(self.db, 'A', 1000, 975)
        self.assertIn('位置', self.task()['reason'])
        self.db.execute(report, (114.077,))
        task = self.task()
        self.assertEqual(task['remaining_seconds'], -25)
        self.assertEqual(len(task['candidates']), 1)
        c = task['candidates'][0]
        self.assertTrue(c['eligible'])
        self.assertEqual(c['action'], 'continue')
        self.assertEqual(c['path'][0], {'latitude': 22.55, 'longitude': 114.077})
        self.assertEqual(c['pickup_at'], 0)
        self.assertEqual(c['depart_at'], 0)
        self.assertLess(c['distance_m'], 1000)
        self.assertFalse(any(alt['eligible'] for alt in task['alternatives']))
        self.db.execute('UPDATE position_reports SET at=?', (1000 - FRESH - 1,))
        self.assertIn('位置', self.task()['reason'])

    def test_reservations_charging_and_payload_limits(self):
        self.db.execute("INSERT INTO charge_requests VALUES(1,'D1','海棠站',900,950)")
        self.db.execute("UPDATE device_status SET max_payload_g=100 WHERE device='D2'")
        data = self.snapshot()
        self.assertEqual(data['stations'][0]['charging_used'], 1)
        self.assertEqual(data['stations'][0]['charging_slots'], 2)
        task = data['tasks'][0]
        self.assertFalse(any(c['eligible'] for c in task['candidates']))
        self.assertIn('充电', task['candidates'][0]['reason'])
        self.assertIn('载荷', task['candidates'][1]['reason'])
        self.db.execute("UPDATE stations SET capacity=0")
        self.assertIn('满', self.task()['reason'])

    def test_preparation_hold_and_cancellation_follow_lifecycle(self):
        self.db.execute("UPDATE orders SET stage='pending',scheduled=900")
        task = self.task()
        self.assertFalse(task['candidates'])
        self.assertEqual(task['remaining_seconds'], 1100)
        self.assertTrue(next(x for x in task['alternatives'] if x['action'] == 'cancel')['eligible'])
        self.db.execute("UPDATE orders SET stage='queued',manual_hold=1")
        self.assertIn('人工', self.task()['reason'])
        self.assertFalse(next(x for x in self.task()['alternatives'] if x['action'] == 'cancel')['eligible'])

    def test_stale_power_and_insufficient_arrival_reserve(self):
        self.db.execute("UPDATE device_status SET telemetry_at=100 WHERE device='D1'")
        self.db.execute("UPDATE device_status SET battery=22 WHERE device='D2'")
        a, b = self.task()['candidates']
        self.assertFalse(a['eligible'])
        self.assertIn('过期', a['reason'])
        self.assertFalse(b['eligible'])
        self.assertLess(b['battery_after'], 10)
        self.assertIn('余电', b['reason'])

    def test_co_delivery_does_not_split_and_ignore_other_payload(self):
        self.db.execute("UPDATE orders SET stage='assigned',device='D1'")
        self.db.execute("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,
                         stage,device,created,changed)
                         VALUES('B','other customer','other key','rice','禾田厨房',2200,'海棠站',
                                'assigned','D1',950,980)""")
        self.assertIn('合送', self.task()['reason'])
        self.assertFalse(self.task()['candidates'])
        self.assertNotIn('other', json.dumps(self.snapshot()))

    def test_tentative_route_does_not_change_the_order_or_its_due_time(self):
        self.db.execute("INSERT INTO order_routes(order_id,goal,due) VALUES('A','energy',1111)")
        proposal = {'goal': 'time', 'closed': 'express'}
        task = self.snapshot(proposal=proposal)['tasks'][0]
        self.assertEqual(task['proposal'], proposal)
        self.assertEqual(task['due'], 1111)
        self.assertEqual(task['saved_goal'], 'energy')
        self.assertEqual(task['candidates'][0]['lane'], 'direct')
        self.assertEqual(self.task()['candidates'][0]['lane'], 'eco')

    def test_self_selected_route_preserves_energy_and_checks_payload(self):
        row = dict(pickup=dict(latitude=22.5475, longitude=114.0524),
                   dropoff=dict(latitude=22.5501, longitude=114.0847), grams=500)
        flight = manual_leg(row, 'time', 'express', 50)
        self.assertTrue(flight['eligible'])
        self.assertEqual(flight['lane'], 'direct')
        self.assertLess(flight['battery_after'], 50)
        self.assertEqual(flight['path'][0], row['pickup'])
        self.assertEqual(flight['depart_at'], 0)
        self.assertFalse(manual_leg(row, 'time', '', 23)['eligible'])
        self.assertFalse(manual_leg(dict(row, grams=3500), 'time', '', 100)['eligible'])
        self.assertFalse(manual_leg(dict(row, dropoff=None), 'time', '', 100)['eligible'])

    def test_wait_is_only_a_charge_estimate_no_automatic_release(self):
        self.db.execute("INSERT INTO charge_requests VALUES(1,'D2','海棠站',990,995)")
        self.db.execute("UPDATE devices SET enabled=0 WHERE id='D1'")
        task = self.task()
        wait = task['alternatives'][0]
        self.assertEqual((wait['device'], wait['seconds']), ('D2', 300))
        self.assertIn('充电', wait['reason'])
        self.assertFalse(any(c['eligible'] for c in task['candidates']))

    def test_connection_alone_never_makes_a_missing_position_available(self):
        self.db.execute("DELETE FROM device_status WHERE device='D1'")
        self.db.execute("UPDATE device_status SET fix_at=100 WHERE device='D2'")
        a, b = self.task()['candidates']
        self.assertFalse(a['eligible'])
        self.assertFalse(b['eligible'])
        self.assertIn('完整', a['reason'])
        self.assertIn('位置', b['reason'])

    def test_busy_device_cannot_be_borrowed_from_an_unselected_order(self):
        self.db.execute("INSERT INTO stations VALUES('南门站',1)")
        self.db.execute("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,
                            stage,device,created,changed)
                            VALUES('B','other customer','other key','rice','禾田厨房',2200,'南门站',
                                   'transit','D1',950,980)""")
        data = self.snapshot()
        a, b = data['tasks'][0]['candidates']
        self.assertTrue(data['devices'][0]['busy'])
        self.assertFalse(a['eligible'])
        self.assertIn('其他任务', a['reason'])
        self.assertTrue(b['eligible'])
