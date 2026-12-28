"""True business resources, deterministic simulation and replay on isolated stores."""
import json
import unittest
from itertools import permutations, product
from unittest.mock import patch

from fastapi import HTTPException
from backend.tests import test_platform_bridge as fixtures
from backend import platform_bridge as bridge, delivery_api
from backend.fulfillment import app, store


class DecisionTests(unittest.TestCase):
    setUp = fixtures.PlatformTests.setUp
    tickets = fixtures.PlatformTests.tickets
    order = fixtures.PlatformTests.order

    def orders(self, count=2):
        keys = []
        for n, (meal, station) in enumerate(product(['rice','noodle'], ['海棠站','南门站'])):
            if n == count:
                break
            keys.append(app.purchase(
                app.Purchase(product=meal, station=station, request_key='decision-key-'+str(n)),
                self.auth[store.LOCAL_CUSTOMER])['id'])
        return keys

    def selection(self, keys, **kw):
        return bridge.Selection(source='orders', items=[{'id':i, 'version':1} for i in keys], **kw)

    def test_click_order_never_changes_the_simulated_fleet_or_results(self):
        keys = self.orders(4)
        for subset, fleet, minutes in [(keys[:2],1,19),(keys,2,20)]:
            expected = None
            for ids in permutations(subset):
                s = self.selection(ids, mode='sandbox', fleet_size=fleet, deadline_minutes=minutes)
                result = bridge.preview(s,self.dispatch)
                self.assertEqual(len(result['plans'][2]['jobs']),len(subset))
                if expected is not None:
                    self.assertEqual(expected,result['plans'])
                expected=result['plans']

    def test_no_fictitious_capacity_in_default_order_preview(self):
        s=self.selection([self.order()])
        before=self.tickets()
        result=bridge.preview(s,self.dispatch)
        self.assertEqual(result['mode'],'snapshot')
        self.assertTrue(all(not p['jobs'] for p in result['plans']))
        self.assertTrue(result['decision']['tasks'][0]['reason'])
        self.assertEqual(self.tickets(),before)

    def live(self, transit=False):
        key=self.order()
        now=store.now()
        with store.transaction() as db:
            db.execute('UPDATE devices SET enabled=1, heartbeat=? WHERE id=?',(now,'D-01'))
            db.execute('INSERT OR REPLACE INTO device_status VALUES(?,?,?,?,?,?,?,?)',
                       ('D-01',22.54,114.062,now,67,1000,0,now))
            db.execute('UPDATE orders SET stage=?,device=? WHERE id=?',
                       ('transit' if transit else 'queued','D-01' if transit else None,key))
            db.execute('INSERT INTO order_routes(order_id,goal,closed,due,anchor) VALUES(?,?,?,?,?)',
                       (key,'time','express',now+800,now))
            if transit:
                db.execute('INSERT INTO position_reports(order_id,device,latitude,longitude,at) VALUES(?,?,?,?,?)',
                           (key,'D-01',22.545,114.074,now))
        return self.selection([key])

    def request(self, s, preview):
        return bridge.Start(**s.model_dump(),strategy='distance_eta',revision=preview['revision'],
                            as_of=preview['as_of'],request_id='current-conditions-1')

    def test_current_leg_uses_telemetry_and_survives_save_without_business_write(self):
        s=self.live(True)
        before=self.tickets()
        preview=bridge.preview(s,self.observer)
        task=preview['decision']['tasks'][0]
        self.assertEqual(task['closed'],'express')
        job=preview['plans'][2]['jobs'][0]
        self.assertEqual(job['depart_at'],0)
        self.assertEqual(job['battery_before'],67)
        self.assertLess(job['battery_after'],67)
        self.assertAlmostEqual(job['timeline'][0]['lon'],114.074,places=5)
        self.assertAlmostEqual(job['timeline'][-1]['lon'],job['dropoff']['lon'],places=5)
        self.assertEqual(job['return_at'],job['delivered_at'])
        self.assertLessEqual(task['remaining_seconds'],800)
        req=self.request(s,preview)
        with self.assertRaises(HTTPException):
            bridge.save(req,self.observer)
        rid=bridge.save(req,self.dispatch)['id']
        self.assertEqual(bridge.save(req,self.dispatch)['id'],rid)
        frame=delivery_api.run_snapshot(rid)
        self.assertTrue(frame['dispatch_snapshot'])
        self.assertEqual(frame['plan']['optimized'],preview['plans'][2])
        source=bridge.link(rid,self.observer)['linked']['sources'][0]
        self.assertEqual(source['assigned_device'],'D-01')
        self.assertEqual(source['action'],'continue')
        raw=json.dumps([delivery_api.store.get(rid),bridge._receipts()],ensure_ascii=False)
        for private in [s.items[0].id,'D-01','海棠站','禾田厨房','private-client-ref']:
            self.assertNotIn(private,raw)
        self.assertEqual(before,self.tickets())

    def test_new_observation_invalidates_review_even_without_order_change(self):
        s=self.live()
        result=bridge.preview(s,self.dispatch)
        self.assertEqual(len(result['plans'][2]['jobs']),1)
        req=self.request(s,result)
        with store.transaction() as db:
            db.execute("UPDATE device_status SET battery=18 WHERE device='D-01'")
        with self.assertRaises(HTTPException) as conflict:
            bridge.save(req,self.dispatch)
        self.assertEqual(conflict.exception.status_code,409)
        self.assertFalse(bridge.preview(s,self.dispatch)['plans'][2]['jobs'])
        self.assertFalse(bridge._receipts())

    def test_recheck_time_and_expired_preview(self):
        s=self.live(True)
        result=bridge.preview(s,self.dispatch)
        req=self.request(s,result)
        with patch.object(bridge,'now',return_value=result['as_of']+65):
            with self.assertRaises(HTTPException) as conflict:
                bridge.save(req,self.dispatch)
        self.assertEqual(conflict.exception.status_code,409)

    def two_devices(self):
        stamp=store.now()
        with store.transaction() as db:
            db.execute('UPDATE devices SET enabled=1,heartbeat=?',(stamp,))
            for device,lon in [('D-01',114.0524),('D-02',114.060)]:
                db.execute('INSERT OR REPLACE INTO device_status VALUES(?,?,?,?,?,?,?,?)',
                           (device,22.5475,lon,stamp,89,1200,0,stamp))

    def test_one_slot_and_one_current_leg_never_oversubscribed(self):
        keys=self.orders()
        self.two_devices()
        with store.transaction() as db:
            db.execute("UPDATE orders SET stage='queued', station='南门站'")
            db.execute('UPDATE orders SET priority=2 WHERE id=?',(keys[1],))
        before=self.tickets()
        previews=[bridge.preview(self.selection(ids),self.dispatch) for ids in [keys,keys[::-1]]]
        a,b=previews
        self.assertEqual(a['plans'],b['plans'])
        self.assertEqual(a['routes'][0]['id'],keys[1])
        for plan in a['plans']:
            self.assertEqual([j['id'] for j in plan['jobs']],['任务-01'])
            self.assertEqual(len(plan['rejected']),1)
        self.assertEqual(before,self.tickets())
        request=self.request(self.selection(keys),a)
        with store.transaction() as db:
            db.execute("UPDATE stations SET capacity=2 WHERE id='南门站'")
        with self.assertRaises(HTTPException) as conflict:
            bridge.save(request,self.dispatch)
        self.assertEqual(conflict.exception.status_code,409)
        for plan in bridge.preview(self.selection(keys),self.dispatch)['plans']:
            self.assertEqual(len({j['drone_id'] for j in plan['jobs']}),2)
        with store.transaction() as db:
            db.execute("UPDATE devices SET enabled=0 WHERE id='D-02'")
        for plan in bridge.preview(self.selection(keys),self.dispatch)['plans']:
            self.assertEqual(len(plan['jobs']),1)

    def test_review_reassignment_never_changes_actual_device_or_exposes_it(self):
        s=self.live()
        self.two_devices()
        with store.transaction() as db:
            db.execute("UPDATE orders SET stage='assigned', device='D-01'")
        current=bridge.preview(s,self.dispatch)
        self.assertEqual(current['decision']['matches']['distance_eta'][0]['action'],'continue')
        item=s.items[0]
        item.trial_device='D-02'
        item.proposal=bridge.Preference(goal='energy',closed='direct')
        before=self.tickets()
        alt=bridge.preview(s,self.dispatch)
        choice=alt['decision']['matches']['distance_eta'][0]
        self.assertEqual((choice['action'],choice['device']),('reassign','D-02'))
        self.assertEqual(alt['decision']['tasks'][0]['closed'],'direct')
        req=self.request(s,alt)
        with patch.object(bridge,'now',return_value=alt['as_of']+2):
            rid=bridge.save(req,self.dispatch)['id']
        ref=bridge.link(rid,self.observer)['linked']['sources'][0]
        self.assertEqual((ref['device'],ref['assigned_device']),('D-01','D-02'))
        self.assertNotIn('D-02',json.dumps(bridge._receipts()))
        self.assertEqual(before,self.tickets())

    def test_manual_handoff_preserves_start_charge_and_lane(self):
        points=bridge.snapshot(self.dispatch)['waypoints']
        spec=dict(pickup=points['stores'][0]['ref'],dropoff=points['stations'][0]['ref'],grams=500)
        s=bridge.Selection(source='route',route=spec,corridor=dict(goal='time',closed='express',battery=50))
        preview=bridge.preview(s,self.dispatch)
        job=preview['plans'][2]['jobs'][0]
        self.assertEqual(job['battery_before'],50)
        self.assertEqual(preview['decision']['tasks'][0]['candidates'][0]['lane'],'direct')
        s.corridor.battery=10
        self.assertFalse(bridge.preview(s,self.dispatch)['plans'][2]['jobs'])
