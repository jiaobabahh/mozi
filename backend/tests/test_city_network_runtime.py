"""Integration checks for the platform, business rules and the rolling city graph."""
import json
import sqlite3
import unittest
from itertools import product
from math import dist
from unittest.mock import patch

from fastapi import HTTPException

from backend import delivery_api as api, platform_bridge as bridge
from backend.city_routes import candidate
from backend.delivery_rolling import advance
from backend.delivery_runtime import DeliveryRun
from backend.fulfillment import store
from backend.tests import test_platform_continuous as fixtures


class CityNetworkTests(unittest.TestCase):
    setUp = fixtures.ContinuousTests.setUp
    queued = fixtures.ContinuousTests.queued
    tickets = fixtures.ContinuousTests.tickets
    orders = fixtures.ContinuousTests.orders
    selection = fixtures.ContinuousTests.selection
    start = fixtures.ContinuousTests.start
    request = fixtures.ContinuousTests.request
    live = fixtures.ContinuousTests.live
    order = fixtures.ContinuousTests.order

    def city(self, **options):
        return bridge.Selection(source='sample', mode='continuous', city_network=True, **options)

    def business(self):
        selection = self.queued(100)
        with store.transaction() as db:
            db.execute('UPDATE stations SET capacity=10')
        return self.selection([i.id for i in selection.items], mode='continuous',
                              city_network=True, deadline_minutes=160)

    def test_active_store_pref_survives_sync_and_restart(self):
        selection = self.business()
        selection.items = selection.items[:1]
        with store.transaction() as db:
            db.execute('INSERT INTO order_routes(order_id,goal,closed,due,anchor) VALUES(?,?,?,?,?)',
                       (selection.items[0].id,'distance','direct',store.now()+8000,store.now()))
        before = self.tickets()
        view = bridge.preview(selection,self.observer)
        for plan in view['plans']:
            self.assertEqual(plan['rejected'],[])
        run,_ = self.start(selection)
        job = run.jobs[0]
        self.assertLessEqual(job['delivery_distance_m'],10000)
        self.assertTrue(all(run.airways.edges[p['edge_id']]['lane']!='direct'
                            for p in job['timeline'] if 'edge_id' in p))
        advance(run,100)
        run.control('pause')
        old_edges = dict(run.airways.edges)
        batch = bridge.SyncRequest(request_id='sync-after-start')
        self.assertEqual(bridge.sync_orders(run.id,batch,self.dispatch),dict(added=3,skipped=0))
        self.assertEqual(bridge.sync_orders(run.id,batch,self.dispatch)['added'],3)
        self.assertEqual(len(run.rolling['inputs']),4)
        self.assertEqual(old_edges,{k:run.airways.edges[k] for k in old_edges})
        api.close_storage()
        api.initialize_storage(self.path)
        restored = api.get_run(run.id)
        self.assertEqual(restored.snapshot()['plan'],run.snapshot()['plan'])
        restored.clock = lambda: 0
        restored.control('resume')
        advance(restored,30000)
        self.assertEqual(restored.metrics()['on_time'],4)
        self.assertEqual(self.tickets(),before)

    def test_corridor_restrictions_use_allowed_edges_for_empty_and_loaded_legs(self):
        selection = self.business()
        for items in [[i] for i in selection.items]+[selection.items]:
            cycle = bridge._prepare(selection.model_copy(update={'items':items}),self.dispatch)[-1]
            run = cycle.build('distance_eta')
            drone = run.scene['drones'][0]
            for original in run.scene['orders']:
                order = dict(id=original['id'],payload_kg=original['payload'],created_at=0,deadline_at=9600,
                             priority=0,pickup_local=original['pickup'],dropoff_local=original['dropoff'])
                for closed,goal in product(['direct','express','eco',''],['time','energy','distance']):
                    with self.subTest(count=len(items),task=order['id'],closed=closed,goal=goal):
                        run.continuous['tasks'][order['id']].update(closed=closed,goal=goal)
                        job = candidate(run,drone,[order])
                        self.assertLessEqual(job['delivery_distance_m'],10000)
                        for point in job['timeline']:
                            if 'edge_id' in point:
                                edge = run.airways.edges[point['edge_id']]
                                self.assertNotEqual(edge['lane'],closed)
                                self.assertGreaterEqual(point['alt'],edge['min_alt'])

    def test_demo_matches_preview_and_uses_one_reservation_per_trip(self):
        run,view = self.start(self.city())
        preview = next(p for p in view['plans'] if p['method']==run.method)
        plan = run.snapshot()['plan']
        self.assertEqual(plan['network'],view['network'])
        self.assertEqual(preview,plan['optimized'])
        self.assertEqual([p['optimization']['assigned'] for p in view['plans']],[6]*3)
        self.assertEqual([p['optimization']['greedy_assigned'] for p in view['plans']],[5]*3)
        self.assertFalse(preview['optimization']['limited'])
        self.assertEqual(len({j['drone_id'] for j in run.jobs}),3)
        self.assertEqual(len({p['id'] for j in run.jobs for p in j['manifest']}),6)
        for job in run.jobs:
            for a,b in zip(job['timeline'],job['timeline'][1:]):
                if 'edge_id' not in b:
                    continue
                edge = run.airways.edges[b['edge_id']]
                self.assertEqual({a['node'],b['node']},{edge['a'],edge['b']})
                self.assertAlmostEqual(dist(run._geo_to_local(a),run._geo_to_local(b)),edge['distance_m'],5)
                self.assertFalse(any(block.crosses(run._geo_to_local(a),run._geo_to_local(b))
                                     for block in run.scene['blocks']))
        advance(run,9000)
        self.assertEqual(run.metrics()['on_time'],6)
        self.assertEqual(run.snapshot()['continuous']['returned'],3)
        self.assertEqual(len([e for e in run.events if e['kind']=='DELIVERED']),6)

    def test_charging_appointments_serialize_before_three_city_flights(self):
        run,_ = self.start(self.city(initial_battery=10,deadline_minutes=100))
        windows = sorted((j['charge_start'],j['charge_start']+j['charge_seconds']) for j in run.jobs)
        self.assertEqual(len(windows),3)
        self.assertTrue(all(a<b for a,b in windows))
        self.assertTrue(all(a[1]<=b[0] for a,b in zip(windows,windows[1:])))
        self.assertEqual(run.snapshot()['continuous']['charging'],1)
        self.assertEqual(run.snapshot()['continuous']['queued'],2)
        advance(run,9000)
        self.assertEqual(run.metrics()['on_time'],6)

    def test_close_while_flying_reverses_only_traversed_section_and_preserves_clock(self):
        run,_ = self.start(self.city())
        advance(run,37)
        before = run.snapshot()
        first = run.jobs[0]
        key = first['timeline'][1]['edge_id']
        request = api.AirwayRequest(edge_id=key,closed=True,revision=0,request_id='close')
        after = api.change_airway(run.id,request)
        self.assertEqual(after['state'],'RUNNING')
        self.assertEqual(after['drones'],before['drones'])
        self.assertEqual(after['time'],37)
        network = after['plan']['network']
        self.assertEqual(network['closed'],[key])
        self.assertEqual(network['reroutes'],2)
        self.assertTrue(all(delta['delta_m']>0 for delta in network['last_change']['changes']))
        turn = next(p for p in first['timeline'] if p.get('turn'))
        escape = next(p for p in first['timeline'] if p.get('escape_from'))
        self.assertEqual(turn['time'],37)
        self.assertEqual(escape['time'],74)
        self.assertLess(escape['battery'],turn['battery'])
        for job in run.jobs:
            self.assertTrue(all(p['time']<=37 or p.get('edge_id')!=key for p in job['timeline']))
        retried = api.change_airway(run.id,request)
        self.assertEqual(retried['plan']['network'],network)
        for change in [dict(request_id='other',closed=False),dict(revision=1,closed=False)]:
            with self.assertRaises(HTTPException) as error:
                api.change_airway(run.id,request.model_copy(update=change))
            self.assertEqual(error.exception.status_code,409)
            self.assertEqual(run.snapshot()['plan'],after['plan'])
        advance(run,50)
        run.control('pause')
        exported = json.loads(json.dumps(run.export_current()))
        imported = api.import_scene(api.ImportRequest(request_id='reroute',scene=exported))
        restored = api.get_run(imported['id'])
        restored.clock = lambda: 0
        self.assertEqual(restored.snapshot()['plan'],run.snapshot()['plan'])
        for trial in (run,restored):
            frozen = trial.snapshot()['drones']
            result = api.change_airway(trial.id,api.AirwayRequest(edge_id=key,closed=False,
                                                                   revision=1,request_id='reopen'))
            self.assertEqual(result['drones'],frozen)
            self.assertEqual(result['plan']['network']['closed'],[])
            trial.control('resume')
            advance(trial,9000)
            self.assertEqual(trial.metrics()['on_time'],6)
        self.assertEqual(restored.jobs,run.jobs)

    def test_closing_last_access_rolls_back_all_aircraft_and_storage(self):
        run,_ = self.start(self.city())
        advance(run,37)
        run.control('pause')
        node = run.jobs[0]['city_legs'][0]['target']
        keys = [key for _,key in run.airways.links[node]]
        for revision,key in enumerate(keys[:-1]):
            api.change_airway(run.id,api.AirwayRequest(edge_id=key,closed=True,
                                                       revision=revision,request_id='close'+key))
        snapshot = run.snapshot()
        record = api.store.get(run.id)
        with self.assertRaises(HTTPException) as error:
            api.change_airway(run.id,api.AirwayRequest(edge_id=keys[-1],closed=True,
                                                       revision=len(keys)-1,request_id='isolate'))
        self.assertEqual(error.exception.status_code,409)
        self.assertIn('未封闭',error.exception.detail)
        self.assertEqual(snapshot,run.snapshot())
        self.assertEqual(record,api.store.get(run.id))
        run.control('resume')
        advance(run,9000)
        self.assertEqual(run.metrics()['on_time'],6)

    def test_inflight_closure_does_not_replay_the_first_delivery(self):
        run,_ = self.start(self.city())
        flight = next(j for j in run.jobs if j['manifest'][0]['delivered_at']<j['delivered_at'])
        first = flight['manifest'][0].copy()
        advance(run,first['delivered_at']+1)
        edge = next(p['edge_id'] for p in flight['timeline'] if p['time']>run.elapsed and p.get('edge_id'))
        api.change_airway(run.id,api.AirwayRequest(edge_id=edge,closed=True,revision=0,request_id='later'))
        self.assertEqual(flight['manifest'][0],first)
        advance(run,9000)
        self.assertEqual(run.metrics()['on_time'],6)
        self.assertEqual(len([e for e in run.events if e['kind']=='DELIVERED' and e['order_id']==first['id']]),1)

    def test_previous_network_layout_remains_reproducible(self):
        run,_ = self.start(self.city())
        record = run.to_record()
        record['rolling']['airways']['version'] = 1
        restored = DeliveryRun.from_record(record,clock=lambda:0)
        graph = restored.airways
        self.assertEqual(graph.version,1)
        self.assertEqual(set(graph.edges),set(run.airways.edges))
        for edge in graph.edges.values():
            if edge['a'] in graph.terminals or edge['b'] in graph.terminals:
                continue
            a,b = graph.points[edge['a']],graph.points[edge['b']]
            if a[1]==b[1]:
                self.assertEqual(edge['lane'],'direct')
        self.assertEqual(DeliveryRun.from_record(restored.to_record()).airways.edges,graph.edges)

    def test_save_failure_reverts_every_change_and_allows_retry(self):
        run,_ = self.start(self.city())
        advance(run,37)
        run.control('pause')
        before = run.snapshot()
        persisted = api.store.get(run.id)
        edge = run.jobs[0]['timeline'][1]['edge_id']
        request = api.AirwayRequest(edge_id=edge,closed=True,revision=0,request_id='retry')
        with (patch.object(api.store,'save',side_effect=sqlite3.OperationalError('test')),
              self.assertLogs('backend.delivery_api',level='ERROR'), self.assertRaises(HTTPException) as error):
            api.change_airway(run.id,request)
        self.assertEqual(error.exception.status_code,503)
        self.assertEqual(run.snapshot(),before)
        self.assertEqual(api.store.get(run.id),persisted)
        self.assertEqual(api.change_airway(run.id,request)['plan']['network']['revision'],1)

    def test_loaded_business_order_stays_on_its_aircraft_during_closure(self):
        selection = self.live(True).model_copy(update={'mode':'continuous','coordinated':True,'city_network':True})
        tickets = self.tickets()
        run,_ = self.start(selection)
        advance(run,27)
        edge = next(p['edge_id'] for p in run.jobs[0]['timeline'] if p.get('edge_id') and p['time']>27)
        api.change_airway(run.id,api.AirwayRequest(edge_id=edge,closed=True,revision=0,request_id='divert'))
        self.assertEqual([j['drone_id'] for j in run.jobs],['SIM-01'])
        self.assertEqual([leg['kind'] for leg in run.jobs[0]['city_legs']],['dropoff','return'])
        for point in run.jobs[0]['timeline']:
            if point.get('edge_id') and point['time']>27:
                self.assertNotEqual(point['edge_id'],edge)
                self.assertNotEqual(run.airways.edges[point['edge_id']]['lane'],'express')
        advance(run,30000)
        self.assertEqual(run.metrics()['on_time'],1)
        self.assertEqual(self.tickets(),tickets)

    def test_fourth_aircraft_preview_matches_shared_cruise_layer(self):
        cycle = bridge._prepare(self.city(fleet_size=4),self.dispatch)[-1]
        run = cycle.build('distance_eta')
        devices = cycle.describe()['devices']
        self.assertEqual([d['alt'] for d in run.scene['drones']],[120,160,200,120])
        for device,drone in zip(devices,run.scene['drones']):
            self.assertEqual(device['origin']['alt'],drone['alt'])
            self.assertEqual(device['home']['alt'],drone['alt'])
