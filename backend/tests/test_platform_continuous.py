"""Rolling platform journeys on disposable fulfillment and simulation databases."""
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from backend import platform_bridge as bridge, delivery_api as api
from backend.delivery_rolling import advance
from backend.delivery_runtime import DeliveryRun
from backend.fulfillment import store
from backend.tests import test_platform_decisions as fixtures


class ContinuousTests(unittest.TestCase):
    setUp = fixtures.DecisionTests.setUp
    tickets = fixtures.DecisionTests.tickets
    order = fixtures.DecisionTests.order
    orders = fixtures.DecisionTests.orders
    selection = fixtures.DecisionTests.selection
    request = fixtures.DecisionTests.request
    live = fixtures.DecisionTests.live

    def sample(self, **params):
        args = dict(source='sample', mode='continuous', fleet_size=1, deadline_minutes=45, initial_battery=32)
        return bridge.Selection(**{**args, **params})

    def start(self, selection):
        view = bridge.preview(selection, self.observer)
        req = self.request(selection, view)
        rid = bridge.save(req, self.dispatch)['id']
        self.assertEqual(bridge.save(req, self.dispatch)['id'], rid)
        run = api.get_run(rid)
        run.clock = lambda: 0
        run.anchor = 0
        self.assertFalse(run.jobs, 'the preview must never pre-book the simulation')
        run.control('start')
        return run, view

    def queued(self, battery=39):
        keys = self.orders(4)
        now = store.now()
        with store.transaction() as db:
            db.execute("UPDATE devices SET enabled=1,heartbeat=? WHERE id='D-01'", (now,))
            db.execute('INSERT OR REPLACE INTO device_status VALUES(?,?,?,?,?,?,?,?)',
                       ('D-01',22.5501,114.0847,now,battery,2000,0,now))
            db.execute("UPDATE orders SET stage='queued'")
        return self.selection(keys, mode='continuous', deadline_minutes=160)

    def test_predict_and_run_use_the_same_clock_and_costs(self):
        before = self.tickets()
        run, preview = self.start(self.sample())
        self.assertEqual(len(run.jobs),1)
        self.assertEqual(run.snapshot()['continuous']['next_release_at'],90)
        self.assertEqual(run.snapshot()['continuous']['charging'],1)
        advance(run, run.jobs[0]['delivered_at'])
        self.assertEqual(run.snapshot()['drones'][0]['phase'],'返站中')
        self.assertEqual(len(run.jobs),1)
        advance(run, 9000)
        self.assertEqual(run.end_reason,'COMPLETED')
        self.assertEqual(run.snapshot()['plan']['optimized'],preview['plans'][2])
        self.assertEqual(run.snapshot()['continuous']['returned'],3)
        self.assertEqual(run.elapsed,run.jobs[-1]['return_at'])
        self.assertEqual(run.snapshot()['drones'][0]['position'],run.snapshot()['plan']['drones'][0]['home'])
        self.assertEqual(self.tickets(),before)

    def test_at_most_one_charging_drone_per_slot_and_contiguous_intervals(self):
        run,_ = self.start(self.sample(fleet_size=2,release_interval=0,initial_battery=10))
        self.assertEqual(len(run.jobs),2)
        first,second = run.jobs
        self.assertEqual(first['start'],second['charge_start'])
        self.assertEqual(run.snapshot()['continuous']['queued'],1)
        advance(run,first['start'])
        self.assertEqual(run.snapshot()['continuous']['charging'],1)
        self.assertEqual(run.snapshot()['continuous']['queued'],0)
        advance(run,9000)
        self.assertEqual(run.snapshot()['continuous']['charge_seconds'],900)
        self.assertEqual([e['kind'] for e in run.events if e['kind'].startswith('CHARGE_')].count('CHARGE_COMPLETED'),2)
        for frame in run.recording.data['pending']:
            self.assertLessEqual(sum(d['phase']=='充电中' for d in frame['drones']),1)

    def test_default_demo_departs_then_recharges_on_return(self):
        run,_ = self.start(bridge.Selection(source='sample',mode='continuous'))
        self.assertEqual(run.jobs[0]['start'],0)
        advance(run,run.jobs[0]['return_at'])
        self.assertEqual(run.snapshot()['drones'][0]['phase'],'充电中')
        self.assertEqual(run.jobs[1]['charge_start'],run.jobs[0]['return_at'])
        advance(run,run.jobs[1]['start'])
        self.assertAlmostEqual(run.snapshot()['drones'][0]['battery'],100)
        advance(run,9000)
        self.assertEqual(run.metrics()['delivered'],3)

    def test_pause_insert_idempotency_and_priority_at_return(self):
        run,_ = self.start(self.sample())
        advance(run,200)
        run.control('pause')
        frozen = run.snapshot()
        args = dict(request_id='urgent',pickup=(25,0),dropoff=(200,120),payload=.5,deadline_seconds=2700,priority=2)
        key = run.add_order(**args)
        self.assertEqual(run.add_order(**args),key)
        with self.assertRaises(ValueError):
            run.add_order(**{**args,'priority':1})
        paused = run.snapshot()
        self.assertEqual((paused['time'],paused['drones'],paused['plan']),(200,frozen['drones'],frozen['plan']))
        run.control('resume')
        self.assertEqual(len(run.jobs),1)
        advance(run,9000)
        self.assertEqual(run.jobs[1]['id'],key)
        self.assertEqual(run.jobs[1]['assigned_at'],run.jobs[0]['return_at'])
        self.assertEqual(run.metrics()['delivered'],4)
        self.assertEqual([j['round'] for j in run.jobs],[1,2,3,4])

    def test_due_at_the_same_time_as_return_and_different_clock_steps(self):
        run,_ = self.start(self.sample())
        key = run.add_order((0,0),(300,0),.2,2700,priority=2,release_at=run.jobs[0]['return_at'])
        another = DeliveryRun.from_record(json.loads(json.dumps(run.to_record())),clock=lambda:0)
        advance(run,10000)
        for boundary in range(0,10000,37):
            advance(another,boundary)
            if another.state=='STOPPED':
                break
        self.assertEqual(run.jobs[1]['id'],key)
        self.assertEqual(run.jobs,another.jobs)
        self.assertEqual(run.events,another.events)

    def test_recover_during_charge_and_reopen_archived_run(self):
        run,_ = self.start(self.sample())
        advance(run,127)
        api.initialize_storage().save(run)
        before = run.snapshot()
        api.close_storage()
        archive = api.initialize_storage(self.path)
        restored = api.get_run(run.id)
        self.assertEqual(restored.state,'PAUSED')
        self.assertEqual(restored.snapshot()['drones'],before['drones'])
        self.assertEqual(restored.snapshot()['continuous'],before['continuous'])
        restored.clock = lambda:0
        restored.control('resume')
        advance(restored,5000)
        advance(run,5000)
        self.assertEqual(run.jobs,restored.jobs)
        archive.save(restored)
        self.assertTrue(archive.history_detail(run.id)['continuous'])
        self.assertEqual(bridge.link(run.id,self.observer)['linked']['delivered'],3)
        self.assertEqual(archive.history_detail(run.id)['snapshot']['continuous']['returned'],3)

    def test_import_and_manual_stop_never_release_future_tasks(self):
        run,_ = self.start(self.sample())
        advance(run,30)
        run.control('pause')
        imported = api.import_scene(api.ImportRequest(request_id='import',scene=run.export()))
        self.assertEqual(imported['continuous'],run.snapshot()['continuous'])
        run.control('stop')
        self.assertEqual(run.pending_order_count,0)
        self.assertEqual(run.snapshot()['continuous']['next_release_at'],None)
        self.assertEqual(sum(e['kind']=='INPUT_CANCELLED' for e in run.events),2)
        self.assertEqual(run.snapshot()['continuous']['returned'],0)

    def test_business_one_drone_three_rounds_and_no_invented_pickup_release(self):
        selection = self.queued()
        before = self.tickets()
        run, view = self.start(selection)
        plans = view['plans']
        reverse = selection.model_copy(update={'items':selection.items[::-1]})
        self.assertEqual(bridge.preview(reverse,self.observer)['plans'],plans)
        self.assertEqual(run.snapshot()['continuous']['source'],'orders')
        advance(run,20000)
        self.assertEqual(run.metrics()['delivered'],3)
        self.assertEqual(run.snapshot()['plan']['optimized'],plans[2])
        self.assertEqual(len(plans[2]['rejected']),1)
        self.assertIn('取餐位',plans[2]['rejected'][0]['reason'])
        self.assertTrue(any(j['return_at'] > j['delivered_at'] for j in run.jobs))
        self.assertTrue(any(j['charge_seconds'] > 0 for j in run.jobs[1:]))
        for prev,cur in zip(run.jobs,run.jobs[1:]):
            self.assertEqual(cur['assigned_at'],prev['return_at'])
            self.assertEqual(cur['battery_at_charge'],prev['battery_after'])
            for key in ('lon','lat'):
                self.assertAlmostEqual(prev['timeline'][-1][key],cur['timeline'][0][key])
        self.assertEqual(before,self.tickets())

    def test_preserve_loaded_position_and_lane_for_anonymous_trip(self):
        selection = self.live(True).model_copy(update={'mode':'continuous'})
        before = self.tickets()
        run,view = self.start(selection)
        job = run.jobs[0]
        self.assertEqual(job['battery_before'],67)
        self.assertTrue(job['loaded'])
        self.assertNotEqual(job['lane'],'express')
        self.assertAlmostEqual(job['timeline'][0]['lon'],114.074)
        self.assertAlmostEqual(job['timeline'][0]['lat'],22.545)
        self.assertEqual(job['depart_at'],0)
        self.assertEqual(view['continuous']['devices'][0]['device'],'D-01')
        self.assertEqual(bridge.link(run.id,self.observer)['linked']['devices'][0]['device'],'D-01')
        advance(run,job['handoff_at'])
        self.assertAlmostEqual(run.snapshot()['drones'][0]['battery'],job['battery_at_delivery'])
        self.assertEqual(run.snapshot()['drones'][0]['phase'],'交付中')
        self.assertFalse({'PICKUP','DEPARTED'} & {e['kind'] for e in run.events})
        encoded = json.dumps([run.export(),bridge._receipts()],ensure_ascii=False)
        for value in (selection.items[0].id,'D-01','海棠站','禾田厨房','private-client-ref'):
            self.assertNotIn(value,encoded)
        self.assertEqual(before,self.tickets())

    def test_business_insertion_keeps_corridor_but_not_custody(self):
        selection = self.live(True).model_copy(update={'mode':'continuous'})
        run,_ = self.start(selection)
        with self.assertRaisesRegex(ValueError,'取餐站'):
            run.add_order((0,0),(0,20),.5,3000)
        src = run.scene['orders'][0]
        key = run.add_order(src['pickup'],src['dropoff'],.5,3000,priority=2)
        self.assertEqual(len(run.jobs),1)
        advance(run,10000)
        self.assertEqual(run.jobs[1]['id'],key)
        self.assertFalse(run.jobs[1]['loaded'])
        self.assertNotEqual(run.jobs[1]['lane'],'express')
        self.assertEqual(run.jobs[1]['round'],2)
        self.assertEqual(run.metrics()['delivered'],2)

    def test_low_power_in_transit_checks_remaining_reserve_not_a_second_departure(self):
        selection = self.live(True)
        with store.transaction() as db:
            db.execute("UPDATE device_status SET battery=19 WHERE device='D-01'")
            db.execute("UPDATE position_reports SET latitude=22.5501,longitude=114.0845")
        self.assertFalse(bridge.preview(selection,self.dispatch)['plans'][0]['jobs'])
        run,_ = self.start(selection.model_copy(update={'mode':'continuous'}))
        self.assertEqual(run.jobs[0]['battery_before'],19)
        self.assertGreaterEqual(run.jobs[0]['battery_after'],10)
        self.assertEqual(run.jobs[0]['charge_seconds'],0)
        self.assertAlmostEqual(run.jobs[0]['timeline'][0]['lon'],114.0845)

    def test_repeated_addresses_require_explicit_route_when_rules_differ(self):
        selection = self.queued(battery=92)
        with store.transaction() as db:
            db.execute("UPDATE orders SET store='禾田厨房',station='海棠站'")
        selection.items[1].proposal = bridge.Preference(goal='time',closed='express')
        run,view = self.start(selection)
        tid = next(r['task'] for r in view['routes'] if r.get('proposal'))
        src = run.scene['orders'][0]
        args = (src['pickup'],src['dropoff'],.4,4000)
        with self.assertRaisesRegex(ValueError,'不同的通道'):
            run.add_order(*args)
        with self.assertRaisesRegex(ValueError,'模板'):
            run.add_order((9300,0),*args[1:],template_id=tid)
        key = run.add_order(*args,template_id=tid,priority=2)
        self.assertEqual(run.continuous['tasks'][key]['closed'],'express')
        self.assertEqual(run.rolling['inputs'][-1]['template_id'],tid)
        self.assertEqual(len(run.rolling['inputs']),5)
        advance(run,10000)
        self.assertEqual(run.jobs[1]['id'],key)
        self.assertNotEqual(run.jobs[1]['lane'],'express')

    def test_shared_coordinates_do_not_transfer_station_capacity(self):
        from backend.delivery_continuous import register_input
        run,_ = self.start(self.queued())
        first,second = run.scene['station_ids']
        target = run.scene['homes'][0]
        run.scene['homes'][1] = target
        template = next(t for t in run.rolling['inputs'] if run.continuous['tasks'][t['order_id']]['station']==second)
        template['dropoff'] = list(target)
        event = {**template,'order_id':'extra'}
        with self.assertRaisesRegex(ValueError,'位置重叠'):
            register_input(run,event,0,None)
        register_input(run,event,0,template['order_id'])
        self.assertNotEqual(first,run.continuous['tasks']['extra']['station'])
        self.assertEqual(second,run.continuous['tasks']['extra']['station'])

    def test_busy_or_stale_drone_cannot_reappear_on_unrelated_task(self):
        selection = self.queued()
        with store.transaction() as db:
            db.execute("UPDATE orders SET device='D-01',stage='transit' WHERE id=?",(selection.items[0].id,))
        with self.assertRaisesRegex(HTTPException,'没有可用于连续调度'):
            bridge.preview(selection.model_copy(update={'items':selection.items[1:]}),self.dispatch)
        with store.transaction() as db:
            db.execute("UPDATE orders SET device=NULL,stage='queued'")
            db.execute("UPDATE device_status SET telemetry_at=telemetry_at-301")
        with self.assertRaisesRegex(HTTPException,'没有可用于连续调度'):
            bridge.preview(selection,self.dispatch)

    def test_only_authorized_fresh_review_can_be_saved(self):
        selection = self.queued()
        view = bridge.preview(selection,self.observer)
        req = self.request(selection,view)
        with self.assertRaises(HTTPException):
            bridge.save(req,self.observer)
        with patch.object(bridge,'now',return_value=view['as_of']+61):
            with self.assertRaisesRegex(HTTPException,'60 秒'):
                bridge.save(req,self.dispatch)
        with store.transaction() as db:
            db.execute("UPDATE device_status SET battery=90")
        with self.assertRaisesRegex(HTTPException,'已变化'):
            bridge.save(req,self.dispatch)
        self.assertFalse(bridge._receipts())

    def test_old_waves_and_unrelated_runs_are_unchanged(self):
        ordinary = DeliveryRun(114,22,order_count=0,dispatch_mode='rolling')
        with self.assertRaises(ValueError):
            ordinary.add_order((0,0),(0,100),.25,120,priority=2)
        self.assertNotIn('continuous',ordinary.snapshot())
        for source, fields in [('sample',dict(initial_battery=-1)),('sample',dict(release_interval=True)),
                               ('route',{}),('orders',dict(initial_battery=45))]:
            with self.subTest(source=source,fields=fields), self.assertRaises(ValueError):
                bridge.Selection(mode='continuous',source=source,**fields)
        run,_ = self.start(self.sample())
        with self.assertRaises(ValueError):
            run.change_zone('Z')
        with self.assertRaises(ValueError):
            run.schedule_fault('F','drone_loss',5)

    def test_no_save_when_deadlines_impossible_or_no_charger(self):
        selection = self.sample(deadline_minutes=1)
        preview = bridge.preview(selection,self.dispatch)
        self.assertTrue(all(not p['jobs'] for p in preview['plans']))
        with self.assertRaisesRegex(HTTPException,'没有可执行'):
            bridge.save(self.request(selection,preview),self.dispatch)
        selection = self.queued(battery=18)
        with store.transaction() as db:
            db.execute("DELETE FROM charge_sites")
        view = bridge.preview(selection,self.dispatch)
        self.assertEqual(view['continuous']['charging_slots'],0)
        self.assertTrue(all(not p['jobs'] for p in view['plans']))
        self.assertIn('充电位',view['plans'][0]['rejected'][0]['reason'])
