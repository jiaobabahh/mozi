import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from backend.fulfillment.app import (Change, DeviceReport, IssueNote, Purchase, change, current_session,
                                     history, incident_history, login, logout, note, purchase, report, sweep, workspace)
from backend.fulfillment.store import now, seed, transaction


class FulfillmentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, MOZI_FULFILLMENT_DB=str(Path(tmp.name)/'business.db'),
                                     MOZI_DISPATCH_MAP=''))
        keys = seed(extra_customers=('顾客甲','顾客乙'))
        self.keys = {name:'Bearer '+key for name,key in keys.items()}
        self.counter = 0

    def test_dispatch_model_contains_station_and_detachable_vehicle(self):
        import json
        import struct
        from backend.fulfillment.app import dispatch_model
        model = dispatch_model()
        self.assertEqual(model.media_type,'model/gltf-binary')
        with Path(model.path).open('rb') as source:
            magic,version,size,length,kind = struct.unpack('<4sIII4s',source.read(20))
            self.assertEqual((magic,version,size,kind),(b'glTF',2,Path(model.path).stat().st_size,b'JSON'))
            graph = json.loads(source.read(length))
        roots = {graph['nodes'][i]['name'] for i in graph['scenes'][graph['scene']]['nodes']}
        self.assertTrue({'MOZI_D-01','Cargo','H1','C1','Door_A1','Door_A2'} <= roots)

    def place(self, **kwargs):
        self.counter += 1
        body = Purchase(product='rice',station='海棠站',request_key=f'client-{self.counter:04}',**kwargs)
        receipt = purchase(body,self.keys['顾客甲'])
        self.assertEqual(receipt,purchase(body,self.keys['顾客甲']))
        return receipt['id']

    def act(self, who, oid, action, **args):
        version = self.order(oid)['version']
        return change(oid,Change(action=action,version=version,**args),self.keys[who])

    def view(self, who, portal):
        return workspace(portal,self.keys[who])

    def order(self, oid):
        return next(o for o in self.view('顾客甲','customer')['orders'] if o['id']==oid)

    def queued(self):
        oid = self.place()
        self.act('禾田店员',oid,'accept')
        self.act('禾田店员',oid,'ready')
        return oid

    def telemetry(self,device='D-01',**changes):
        who='东区配送员' if device=='D-01' else '西区配送员'
        data=dict(action='telemetry',latitude=22.5475,longitude=114.0524,
                  battery=86,max_payload_g=1000,charging=False)
        return report(device,DeviceReport(**{**data,**changes}),self.keys[who])

    def test_idle_telemetry_is_private_validated_and_bound_to_the_current_job(self):
        from backend.fulfillment.app import positions
        from pydantic import ValidationError
        carrier=self.keys['东区配送员']
        key=self.keys['调度员']
        self.telemetry()
        d=workspace('dispatch',key)['devices'][0]
        self.assertEqual((86,1000,False,114.0524),(d['battery'],d['max_payload_g'],d['charging'],d['longitude']))
        self.assertTrue(d['telemetry_at'] and d['available'])
        self.assertNotIn('devices',self.view('顾客甲','customer'))
        self.assertIsNone(self.view('西区配送员','partner')['devices'][0]['battery'])
        for fields in [dict(battery=101),dict(battery=True),dict(max_payload_g=0),dict(charging='no')]:
            with self.assertRaises(ValidationError):
                self.telemetry(**fields)
        for fields in [dict(action='heartbeat'),dict(latitude=None),dict(charging=None),dict(order_id='stale')]:
            with self.assertRaises(HTTPException):
                self.telemetry(**fields)
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        with self.assertRaises(HTTPException):
            self.telemetry()
        self.assertEqual([],positions(oid,key))
        self.telemetry(order_id=oid,longitude=114.0625)
        self.assertEqual([114.0625],[p['longitude'] for p in positions(oid,key)])
        report('D-01',DeviceReport(action='offline'),carrier)
        with self.assertRaises(HTTPException):
            self.telemetry(order_id=oid)

    def test_dispatch_recommendation_ranks_explains_and_skips_incomplete_devices(self):
        from backend.fulfillment.app import candidates
        oid=self.queued()
        self.telemetry()
        self.telemetry('D-02',longitude=114.085,battery=90)
        ops=self.keys['调度员']
        self.assertEqual('recommend',workspace('dispatch',ops)['policy']['mode'])
        def compare():
            return candidates(oid,self.keys['运维观察员'])
        plan=compare()
        self.assertEqual('queued',self.order(oid)['stage'])
        self.assertEqual('D-01',plan['recommended'])
        self.assertEqual(500,plan['weight_g'])
        first,second=plan['devices']
        self.assertEqual(0,first['pickup_km'])
        self.assertGreater(first['score'],second['score'])
        self.assertIn('电量',first['reason'])
        self.telemetry(longitude=114.0574,latitude=22.5479,max_payload_g=1500)
        scored=compare()['devices'][0]
        self.assertEqual('距离 47.4 · 电量 25.8 · 载荷余量 13.3',scored['reason'])
        self.assertEqual(86.5,scored['score'])
        for user in ('东区配送员','顾客甲','禾田店员'):
            with self.assertRaises(HTTPException):
                candidates(oid,self.keys[user])
        for args,reason in [(dict(charging=True),'充电'),(dict(battery=9),'电量'),
                            (dict(max_payload_g=300),'载荷')]:
            self.telemetry(**args)
            result=compare()
            self.assertEqual('D-02',result['recommended'])
            self.assertIn(reason,result['devices'][1]['reason'])
            self.assertFalse(result['devices'][1]['selectable'])
            with self.assertRaises(HTTPException):
                self.act('调度员',oid,'assign',device='D-01')
        with patch.dict(os.environ,MOZI_DISPATCH_MAP='missing-config.json'):
            self.assertIsNone(compare()['recommended'])
        with patch('time.time',return_value=now()+310):
            report('D-02',DeviceReport(action='heartbeat'),self.keys['西区配送员'])
            later=compare()
            self.assertIsNone(later['recommended'])
            stale=next(d for d in later['devices'] if d['id']=='D-02')
            self.assertIn('过期',stale['reason'])

    def test_policy_permissions_stale_recommendations_and_audit(self):
        from backend.fulfillment.app import PolicyChange, set_policy, candidates, decisions
        from backend.fulfillment.store import initialize
        ops=self.keys['调度员']
        observer=self.keys['运维观察员']
        oid=self.queued()
        self.telemetry()
        self.telemetry('D-02',battery=65)
        manual=PolicyChange(mode='manual',version=1)
        for role in ('运维观察员','禾田店员','东区配送员','顾客甲'):
            with self.assertRaises(HTTPException):
                set_policy(manual,self.keys[role])
        set_policy(manual,ops)
        initialize()
        self.assertIsNone(candidates(oid,ops)['recommended'])
        self.assertEqual({'mode':'manual','version':2},workspace('dispatch',ops)['policy'])
        with self.assertRaises(HTTPException):
            set_policy(PolicyChange(mode='auto',version=1),ops)
        with self.assertRaises(HTTPException):
            self.act('调度员',oid,'assign',device='D-01',policy_version=1)
        set_policy(PolicyChange(mode='recommend',version=2),ops)
        self.assertEqual('D-01',candidates(oid,ops)['recommended'])
        self.telemetry(battery=42)
        with self.assertRaises(HTTPException):
            self.act('调度员',oid,'assign',device='D-01',recommended=True,policy_version=3)
        self.act('调度员',oid,'assign',device='D-02',recommended=True,policy_version=3)
        entry=decisions(observer)[0]
        self.assertEqual(oid,entry['order_id'])
        self.assertIn('采纳推荐',entry['detail'])
        self.assertIn('电量',entry['detail'])
        with self.assertRaises(HTTPException):
            decisions(self.keys['顾客甲'])

    def test_auto_dispatch_reassigns_only_before_load_and_never_duplicates_a_trip(self):
        from backend.fulfillment.app import PolicyChange, set_policy, positions, progress
        ops=self.keys['调度员']
        set_policy(PolicyChange(mode='auto',version=1),ops)
        self.telemetry()
        self.telemetry('D-02',longitude=114.08)
        oid=self.queued()
        self.assertEqual('assigned',self.order(oid)['stage'])
        self.assertEqual(oid,self.view('东区配送员','partner')['devices'][0]['order_id'])
        self.telemetry(order_id=oid,battery=8)
        self.assertEqual(oid,self.view('西区配送员','partner')['devices'][0]['order_id'])
        self.assertEqual({},workspace('dispatch',ops,compact=True)['tracks'])
        self.assertEqual(1,len(positions(oid,ops)))
        self.assertEqual('已调整配送安排',progress(oid,self.keys['顾客甲'])['milestones'][-1]['label'])
        with self.assertRaises(HTTPException):
            self.act('东区配送员',oid,'load')
        self.act('西区配送员',oid,'load')
        self.telemetry()
        report('D-02',DeviceReport(action='offline'),self.keys['西区配送员'])
        sweep()
        active=workspace('dispatch',ops,compact=True)
        self.assertEqual('transit',self.order(oid)['stage'])
        self.assertEqual('D-02',active['orders'][0]['device'])
        events=[e for e in history(oid,ops) if e['action'] in ('分配任务','重新分配')]
        self.assertEqual(2,len(events))
        self.assertIn('电量',events[1]['detail'])
        self.assertEqual('系统',events[1]['actor'])

    def test_takeover_blocks_automatic_actions_until_release_and_recovers_from_offline(self):
        from backend.fulfillment.app import PolicyChange, set_policy
        ops=self.keys['调度员']
        self.telemetry()
        oid=self.queued()
        first=self.order(oid)['version']
        with self.assertRaises(HTTPException):
            self.act('运维观察员',oid,'takeover')
        self.act('调度员',oid,'takeover')
        set_policy(PolicyChange(mode='auto',version=1),ops)
        sweep()
        self.assertEqual('queued',self.order(oid)['stage'])
        self.assertNotIn('manual_hold',self.order(oid))
        self.assertTrue(workspace('dispatch',ops)['orders'][0]['manual_hold'])
        with self.assertRaises(HTTPException):
            change(oid,Change(action='resume',version=first),ops)
        self.act('调度员',oid,'resume')
        self.assertEqual('assigned',self.order(oid)['stage'])
        self.act('调度员',oid,'takeover')
        self.telemetry('D-02')
        report('D-01',DeviceReport(action='offline'),self.keys['东区配送员'])
        self.assertEqual('D-01',workspace('dispatch',ops)['orders'][0]['device'])
        self.act('调度员',oid,'resume')
        self.assertEqual('D-02',workspace('dispatch',ops)['orders'][0]['device'])
        self.act('西区配送员',oid,'load')
        with self.assertRaises(HTTPException):
            self.act('调度员',oid,'takeover')

    def test_auto_serializes_last_slot_priorities_and_rechecks_waiting_work(self):
        from backend.fulfillment.app import PolicyChange, set_policy
        ops=self.keys['调度员']
        orders=[]
        for _ in range(2):
            self.counter+=1
            oid=purchase(Purchase(product='rice',station='南门站',request_key=f'single-slot-{self.counter}'),
                         self.keys['顾客甲'])['id']
            self.act('禾田店员',oid,'accept')
            self.act('禾田店员',oid,'ready')
            orders.append(oid)
        a,b=orders
        self.act('调度员',b,'priority',priority=2)
        set_policy(PolicyChange(mode='auto',version=1),ops)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(self.telemetry,['D-01','D-02']))
        snapshot=workspace('dispatch',ops)
        self.assertEqual(['queued','assigned'],[self.order(i)['stage'] for i in orders])
        self.assertEqual(1,next(s['load'] for s in snapshot['stations'] if s['id']=='南门站'))
        carrier='东区配送员' if snapshot['devices'][0]['order_id']==b else '西区配送员'
        self.act(carrier,b,'load')
        self.act(carrier,b,'arrive')
        self.act('南门站员',b,'handover')
        self.assertEqual('queued',self.order(a)['stage'])
        self.act('南门站员',b,'verify_pickup',pickup_code=self.order(b)['pickup_code'])
        self.assertEqual('assigned',self.order(a)['stage'])
        self.assertEqual(1,sum(e['action']=='分配任务' for e in history(a,ops)))
        other=next(d for d in workspace('dispatch',ops)['devices'] if not d['order_id'])
        self.telemetry(other['id'],charging=True)
        assigned=next(d for d in workspace('dispatch',ops)['devices'] if d['order_id'])
        self.telemetry(assigned['id'],order_id=a,charging=True)
        self.assertTrue(any(i['kind']=='equipment' for i in workspace('dispatch',ops)['incidents']))
        self.assertNotIn('load',self.view('东区配送员' if assigned['id']=='D-01' else '西区配送员','partner')['orders'][0]['actions'])

    def test_auto_waits_for_fresh_complete_reports_and_exposes_why_to_dispatch_only(self):
        from backend.fulfillment.app import PolicyChange,set_policy
        self.online()
        ops=self.keys['调度员']
        set_policy(PolicyChange(mode='auto',version=1),ops)
        oid=self.queued()
        def preview():
            return workspace('dispatch',ops,compact=True)['orders'][0]
        self.assertEqual('queued',preview()['stage'])
        self.assertIn('设备状态',preview()['dispatch_note'])
        self.assertNotIn('dispatch_note',self.order(oid))
        self.telemetry(longitude=115)
        self.assertIn('试用范围',preview()['dispatch_note'])
        with patch.dict(os.environ,MOZI_DISPATCH_MAP='missing-site-config'):
            self.telemetry()
            self.assertIn('配送点坐标',preview()['dispatch_note'])
        with patch('time.time',return_value=now()+301):
            report('D-01',DeviceReport(action='heartbeat'),self.keys['东区配送员'])
            self.assertIn('过期',preview()['dispatch_note'])
            self.telemetry()
            self.assertEqual('assigned',preview()['stage'])
            self.assertNotIn('dispatch_note',preview())

    def test_local_role_sessions_only_allow_active_trial_accounts_on_this_loopback_origin(self):
        from starlette.requests import Request
        from backend.fulfillment.local import LocalRole,local_session,local_roles
        from backend.fulfillment.accounts import provision, set_access
        from backend.fulfillment.store import LOCAL_CUSTOMER
        def request(host='127.0.0.1:18081',origin='http://127.0.0.1:18081',peer='127.0.0.1'):
            return Request(dict(type='http',scheme='http',method='POST',path='/api/local/session',
                client=(peer,42510),server=('127.0.0.1',18081),
                headers=[(b'host',host.encode()),(b'origin',origin.encode())]))
        def enter(name,**kwargs):
            return local_session(LocalRole(name=name),request(**kwargs))
        dispatch=enter('调度员')
        self.assertEqual({'portal','name','session'},set(dispatch))
        self.assertEqual('dispatch',workspace('dispatch','Bearer '+dispatch['session'])['role'])
        merchant=enter('禾田店员',host='localhost:18081',origin='http://localhost:18081')
        self.assertEqual('partner',merchant['portal'])
        with self.assertRaises(HTTPException):
            workspace('dispatch','Bearer '+merchant['session'])
        for args in [dict(peer='192.0.2.1'),dict(origin=''),dict(origin='https://example.org'),
                     dict(host='example.org',origin='http://example.org'),
                     dict(host='127.0.0.1:80',origin='http://127.0.0.1:80')]:
            with self.assertRaises(HTTPException):
                enter('调度员',**args)
        provision('其他员工','dispatch')
        set_access('禾田店员','assign',role='dispatch')
        set_access('调度员','suspend')
        roles=local_roles(request())
        self.assertEqual([LOCAL_CUSTOMER],[a['name'] for a in roles if a['role']=='customer'])
        names=[a['name'] for a in roles]
        self.assertIn('运维观察员',names)
        for name in ('调度员','其他员工','禾田店员'):
            self.assertNotIn(name,names)
            with self.assertRaises(HTTPException):
                enter(name)

    def test_miniprogram_direct_entry_only_issues_a_loopback_customer_session(self):
        from starlette.requests import Request
        from backend.fulfillment.accounts import set_access
        from backend.fulfillment.app import Body
        from backend.fulfillment.local import customer_session
        from backend.fulfillment.store import LOCAL_CUSTOMER
        def request(*, peer='127.0.0.1', host='127.0.0.1:18081', origin=None, marker=True):
            headers=[(b'host',host.encode())]
            if origin is not None:
                headers.append((b'origin',origin.encode()))
            if marker:
                headers.append((b'x-mozi-miniprogram',b'1'))
            return Request(dict(type='http',scheme='http',method='POST',path='/api/local/customer-session',
                client=(peer,42510),server=('127.0.0.1',18081),headers=headers))
        self.place()
        session=customer_session(Body(),request())
        self.assertEqual('customer',session['portal'])
        auth='Bearer '+session['session']
        self.assertEqual([],workspace('customer',auth)['orders'])
        for portal in ('dispatch','partner'):
            with self.assertRaises(HTTPException) as denied:
                workspace(portal,auth)
            self.assertEqual(403,denied.exception.status_code)
        for args in [dict(peer='192.0.2.1'),dict(host='example.org'),dict(origin='https://example.org'),
                     dict(marker=False)]:
            with self.assertRaises(HTTPException) as denied:
                customer_session(Body(),request(**args))
            self.assertEqual(403,denied.exception.status_code)
        set_access(LOCAL_CUSTOMER,'suspend')
        with self.assertRaises(HTTPException):
            customer_session(Body(),request())

    def test_route_preview_compares_algorithms_objectives_and_simulated_closure(self):
        from backend.fulfillment.app import preview_route
        def preview(**args):
            return preview_route(store='禾田厨房',station='海棠站',
                                 authorization=self.keys['运维观察员'],**args)
        plan=preview()
        self.assertTrue(plan['simulation'])
        by_goal={r['goal']:r for r in plan['alternatives']}
        self.assertEqual({'time','distance','energy'},set(by_goal))
        self.assertLess(by_goal['time']['seconds'],by_goal['distance']['seconds'])
        self.assertLess(by_goal['distance']['km'],by_goal['energy']['km'])
        self.assertLess(by_goal['energy']['cost_pct'],by_goal['time']['cost_pct'])
        for r in by_goal.values():
            self.assertEqual(r['dijkstra']['cost'],r['astar']['cost'])
            self.assertGreaterEqual(r['dijkstra']['expanded'],r['astar']['expanded'])
            self.assertEqual(114.0524,r['path'][0]['longitude'])
            self.assertEqual(114.0847,r['path'][-1]['longitude'])
            self.assertGreater(len(r['path']),3)
        detour=preview(closed='express')
        self.assertNotEqual(by_goal['time']['path'],next(r['path'] for r in detour['alternatives'] if r['goal']=='time'))
        with self.assertRaises(HTTPException):
            preview_route(store='禾田厨房',station='海棠站',authorization=self.keys['顾客甲'])
        with patch.dict(os.environ,MOZI_DISPATCH_MAP='no-map.json'):
            with self.assertRaises(HTTPException):
                preview()

    def test_selected_plan_and_eta_follow_the_order_without_sharing_the_route(self):
        from backend.fulfillment.app import choose_route,RouteChoice,progress,preview_route
        key=self.keys['调度员']
        self.telemetry()
        oid=self.queued()
        def select(who,**kwargs):
            return choose_route(oid,RouteChoice(version=self.order(oid)['version'],**kwargs),self.keys[who])
        def customer():
            return progress(oid,self.keys['顾客甲'])['order']
        with self.assertRaises(HTTPException):
            select('运维观察员',goal='energy')
        select('调度员',goal='energy')
        self.act('调度员',oid,'assign',device='D-01')
        before=customer()
        self.assertGreater(before['eta']['minutes'],0)
        self.assertNotIn('flight',before)
        self.assertEqual(before['eta'],self.view('禾田店员','partner')['orders'][0]['eta'])
        self.assertEqual('energy',workspace('dispatch',key,compact=True)['orders'][0]['flight']['goal'])
        self.act('东区配送员',oid,'load')
        select('调度员',goal='time',closed='express')
        first=customer()['eta']
        self.assertLess(first['minutes'],before['eta']['minutes'])
        self.telemetry(order_id=oid,longitude=114.078,latitude=22.549)
        updated=workspace('dispatch',key,compact=True)['orders'][0]
        self.assertLess(updated['eta']['minutes'],first['minutes'])
        self.assertEqual(114.078,updated['flight']['path'][0]['longitude'])
        self.assertNotEqual('express',updated['flight']['lane'])
        self.assertEqual(114.078,preview_route(store='',station='',oid=oid,authorization=key)['alternatives'][0]['path'][0]['longitude'])
        with patch('time.time',return_value=now()+301):
            self.assertEqual('stale',customer()['eta']['state'])
            self.assertIsNone(customer()['eta']['minutes'])
        with patch('time.time',return_value=now()+1200):
            self.telemetry(order_id=oid,longitude=114.077)
            self.assertEqual('delayed',customer()['eta']['state'])
        self.act('东区配送员',oid,'arrive')
        self.assertNotIn('eta',customer())
        with self.assertRaises(HTTPException):
            select('调度员',goal='time')

    def test_projected_reserve_blocks_new_jobs_and_rechecks_before_handover(self):
        from backend.fulfillment.app import candidates,choose_route,RouteChoice,PolicyChange,set_policy
        ops=self.keys['调度员']
        self.telemetry(battery=23)
        oid=self.queued()
        plan=candidates(oid,ops)
        low=next(r for r in plan['devices'] if r['id']=='D-01')
        self.assertLess(low['energy']['arrival_pct'],10)
        self.assertFalse(low['selectable'])
        self.assertIn('余电',low['reason'])
        with self.assertRaises(HTTPException):
            self.act('调度员',oid,'assign',device='D-01')
        choose_route(oid,RouteChoice(version=self.order(oid)['version'],goal='energy'),ops)
        self.assertEqual('D-01',candidates(oid,ops)['recommended'])
        self.act('调度员',oid,'assign',device='D-01')
        self.telemetry('D-02',longitude=114.055)
        set_policy(PolicyChange(version=1,mode='auto'),ops)
        choose_route(oid,RouteChoice(version=self.order(oid)['version'],goal='time'),ops)
        current=workspace('dispatch',ops,compact=True)['orders'][0]
        self.assertEqual('D-02',current['device'])
        self.assertGreater(current['flight']['energy']['arrival_pct'],10)
        self.act('西区配送员',oid,'load')
        self.telemetry('D-02',order_id=oid,battery=12)
        flying=workspace('dispatch',ops,compact=True)['orders'][0]
        self.assertTrue(flying['flight']['energy']['risk'])
        self.assertEqual('D-02',flying['device'])

    def test_carrier_load_action_matches_at_store_reserve_check(self):
        self.telemetry()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        def task():
            return workspace('partner',self.keys['东区配送员'],screen='tasks')['orders'][0]
        self.telemetry(order_id=oid,battery=23)
        self.assertNotIn('load',task()['actions'])
        with self.assertRaises(HTTPException) as blocked:
            self.act('东区配送员',oid,'load')
        self.assertEqual(409,blocked.exception.status_code)
        self.assertIn('余电',blocked.exception.detail)
        self.assertEqual(blocked.exception.detail,task()['hint'])
        # The pre-pickup estimate includes travel to the store. A carrier already
        # at the store only needs enough power for the delivery leg.
        self.telemetry(order_id=oid,longitude=114.070,battery=29)
        self.assertIn('余电',task()['hint'])
        self.assertIn('load',task()['actions'])
        self.act('东区配送员',oid,'load')
        self.assertEqual('transit',self.order(oid)['stage'])

    def test_charge_queue_is_serialized_separate_from_pickup_and_only_released_by_confirmation(self):
        from backend.fulfillment.app import ChargeChange, manage_charge,PolicyChange,set_policy
        ops=self.keys['调度员']
        def resources():
            return workspace('dispatch',ops,screen='resources',compact=True)
        def charge(action,who=ops,**params):
            params.setdefault('version',resources()['energy']['version'])
            return manage_charge(ChargeChange(action=action,**params),who)
        self.telemetry(battery=14)
        self.telemetry('D-02',battery=60)
        with self.assertRaises(HTTPException):
            charge('enqueue',self.keys['运维观察员'],device='D-01')
        old=resources()['energy']['version']
        charge('enqueue',device='D-01')
        with self.assertRaises(HTTPException):
            charge('enqueue',device='D-02',version=old)
        charge('enqueue',device='D-02',station='海棠站')
        energy=resources()['energy']
        station=next(s for s in energy['sites'] if s['id']=='海棠站')
        self.assertEqual((1,1,1),(station['slots'],station['used'],station['waiting']))
        self.assertEqual(['D-01','D-02'],[q['device'] for q in station['queue']])
        self.assertFalse(any(d['available'] for d in resources()['devices']))
        self.assertFalse(any(s['load'] for s in resources()['stations']))
        self.telemetry(charging=True,battery=55)
        with patch('time.time',return_value=now()+7200):
            sweep()
            self.assertFalse(any(d['available'] for d in resources()['devices']))
            self.assertTrue(next(s for s in resources()['energy']['sites'] if s['id']=='海棠站')['queue'][0]['overdue'])
        oid=self.queued()
        set_policy(PolicyChange(mode='auto',version=1),ops)
        self.assertEqual('queued',self.order(oid)['stage'])
        self.telemetry(battery=90)
        self.assertEqual('assigned',self.order(oid)['stage'])
        self.assertEqual('D-01',resources()['orders'][0]['device'])
        with self.assertRaises(HTTPException):
            charge('enqueue',device='D-01')
        site=next(s for s in resources()['energy']['sites'] if s['id']=='海棠站')
        self.assertEqual(('D-02',0),(site['queue'][0]['device'],site['waiting']))
        charge('capacity',station='海棠站',slots=2)
        charge('cancel',device='D-02')
        self.assertTrue(resources()['devices'][1]['available'])

    def test_in_transit_energy_alarm_is_private_and_requires_a_new_reading_to_clear(self):
        ops=self.keys['调度员']
        self.telemetry()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('东区配送员',oid,'load')
        self.telemetry(order_id=oid,battery=23)
        def alarms():
            return [i for i in workspace('dispatch',ops)['incidents'] if i['kind']=='reserve']
        self.assertEqual(1,len(alarms()))
        self.assertNotIn('电',self.order(oid)['hint'])
        with patch('time.time',return_value=now()+305):
            sweep()
            self.assertEqual(1,len(alarms()))
        self.telemetry(order_id=oid,battery=21,longitude=114.08)
        self.assertEqual([],alarms())

    def test_route_simulation_matrix_consistency_and_projection(self):
        from backend.fulfillment.routing import GOALS,LANES,route
        from backend.fulfillment.geography import EXAMPLE
        def point(pair):
            return dict(longitude=pair[0],latitude=pair[1])
        for a in EXAMPLE['stores'].values():
            for b in EXAMPLE['stations'].values():
                for closed in ('',*LANES):
                    for goal in GOALS:
                        with self.subTest(origin=a,end=b,closed=closed,goal=goal):
                            r=route(point(a),point(b),500,goal,closed,True)
                            self.assertEqual(r['astar']['cost'],r['dijkstra']['cost'])
                            self.assertNotEqual(closed,r['lane'])
                            self.assertEqual(point(a),r['path'][0])
                            self.assertEqual(point(b),r['path'][-1])
                            self.assertGreater(r['seconds'],45)
                            heavier=route(point(a),point(b),1500,goal,closed)
                            self.assertGreater(heavier['cost_pct'],r['cost_pct'])
                            self.assertEqual(heavier['km'],r['km'])
        self.assertIsNone(route(point([110,22]),point([114,22]),500))
        self.assertIsNone(route(point([114,22]),None,500))

    def test_smart_charging_accounts_for_wait_time_and_cannot_shrink_below_occupancy(self):
        from backend.fulfillment.app import ChargeChange,manage_charge
        ops=self.keys['调度员']
        def update(action,**params):
            v=workspace('dispatch',ops,screen='resources')['energy']['version']
            return manage_charge(ChargeChange(action=action,version=v,**params),ops)
        self.telemetry(battery=14)
        self.telemetry('D-02',battery=15)
        first=update('enqueue',device='D-01')['station']
        second=update('enqueue',device='D-02')['station']
        self.assertNotEqual(first,second)
        update('cancel',device='D-02')
        update('enqueue',station=first,device='D-02')
        update('capacity',station=first,slots=2)
        with self.assertRaises(HTTPException):
            update('capacity',station=first,slots=1)
        self.telemetry(charging=True,battery=75)
        with self.assertRaises(HTTPException):
            update('cancel',device='D-01')
        self.assertNotIn('energy',self.view('顾客甲','customer'))
        with transaction() as db:
            self.assertEqual(2,db.execute('SELECT count(admitted) FROM charge_requests').fetchone()[0])

    def mixed_queue(self):
        light=purchase(Purchase(product='noodle',station='海棠站',request_key='batch-noodle'),self.keys['顾客甲'])['id']
        self.act('南街店员',light,'accept')
        self.act('南街店员',light,'ready')
        self.act('调度员',light,'priority',priority=2)
        heavy=self.queued()
        self.telemetry(max_payload_g=1500)
        self.telemetry('D-02',battery=70,max_payload_g=400)
        return light,heavy

    def coordination(self,role='调度员',**params):
        return workspace('dispatch',self.keys[role],screen='coordination',compact=True,**params)['batch']

    def test_batch_preserves_scarce_payload_and_commits_only_confirmed_recommendations(self):
        from backend.fulfillment.app import BatchCommit,commit_batch,candidates
        ops=self.keys['调度员']
        light,heavy=self.mixed_queue()
        self.assertEqual('D-01',candidates(light,ops)['recommended'])
        plan=self.coordination()
        self.assertEqual((2,1),(len(plan['matches']),plan['sequential']))
        self.assertEqual({light:'D-02',heavy:'D-01'},{m['order_id']:m['device'] for m in plan['matches']})
        self.assertEqual('queued',self.order(light)['stage'])
        observed=self.coordination('运维观察员')
        self.assertEqual(2,len(observed['matches']))
        self.assertIsNone(observed['token'])
        self.assertNotIn('batch',self.view('顾客甲','customer'))
        with self.assertRaises(HTTPException):
            workspace('dispatch',self.keys['顾客甲'],screen='coordination')
        body=BatchCommit(token=plan['token'])
        with self.assertRaises(HTTPException):
            commit_batch(body,self.keys['运维观察员'])
        self.telemetry('D-02',battery=9)
        with self.assertRaises(HTTPException):
            commit_batch(body,ops)
        self.assertTrue(all(self.order(i)['stage']=='queued' for i in (light,heavy)))
        self.telemetry('D-02',battery=70,max_payload_g=400)
        body=BatchCommit(token=self.coordination()['token'])
        def send(_):
            try:
                return commit_batch(body,ops)['count']
            except HTTPException as exc:
                return exc.status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual([2,409],sorted(pool.map(send,[1,2])))
        for oid in (light,heavy):
            self.assertEqual('assigned',self.order(oid)['stage'])
            records=[e for e in history(oid,ops) if e['action']=='分配任务']
            self.assertEqual(1,len(records))
            self.assertIn('批量',records[0]['detail'])
        self.assertEqual([],self.coordination()['matches'])

    def test_auto_batch_uses_same_optimizer_and_honors_manual_control(self):
        from backend.fulfillment.app import PolicyChange,set_policy
        ops=self.keys['调度员']
        light,heavy=self.mixed_queue()
        set_policy(PolicyChange(mode='manual',version=1),ops)
        self.assertEqual([],self.coordination()['matches'])
        first=self.queued()
        self.act('调度员',first,'takeover')
        set_policy(PolicyChange(mode='auto',version=2),ops)
        active={o['id']:o['device'] for o in workspace('dispatch',ops)['orders']}
        self.assertEqual({first:None,light:'D-02',heavy:'D-01'},active)
        self.assertEqual(1,self.coordination()['held'])
        self.assertEqual([],self.coordination()['matches'])

    def test_batch_load_and_aging_change_ranking_without_relaxing_capacity(self):
        from backend.fulfillment.app import candidates
        ops=self.keys['调度员']
        self.telemetry()
        self.telemetry('D-02')
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('东区配送员',oid,'load')
        self.act('东区配送员',oid,'arrive')
        self.act('海棠站员',oid,'handover')
        old,priority=self.queued(),self.queued()
        self.act('调度员',priority,'priority',priority=1)
        self.assertEqual('D-02',candidates(old,ops)['recommended'])
        self.assertEqual(priority,self.coordination()['matches'][0]['order_id'])
        with transaction() as db:
            db.execute('UPDATE orders SET changed=changed-550 WHERE id=?',(old,))
        plan=self.coordination()
        self.assertEqual(1,len(plan['matches']))
        self.assertEqual(old,plan['matches'][0]['order_id'])
        self.assertEqual('D-02',plan['matches'][0]['device'])
        self.assertEqual(1,next(d for d in plan['fleet'] if d['id']=='D-01')['recent'])
        self.assertEqual(old,workspace('dispatch',ops,screen='tasks',phase='queued')['orders'][0]['id'])
        self.assertEqual(old,workspace('dispatch',ops,compact=True)['orders'][0]['id'])
        self.assertNotIn('recent',self.view('东区配送员','partner')['devices'][0])

    def test_batch_matches_brute_force_with_queue_and_slot_constraints(self):
        from backend.fulfillment.batch import optimize
        from random import Random
        from itertools import product
        rng=Random(42)
        for trial in range(80):
            slots={'A':rng.randrange(3),'B':rng.randrange(3)}
            rows=[(dict(id=i,station=rng.choice('AB')),
                [dict(id=d,score=rng.randrange(20,100)) for d in range(3) if rng.randrange(3)])
                for i in range(5)]
            def value(pairs):
                return len(pairs),-sum(o['id'] for o,d in pairs),sum(d['score'] for o,d in pairs)
            def possible(pairs):
                return (len({d['id'] for o,d in pairs})==len(pairs) and
                        all(sum(o['station']==site for o,d in pairs)<=count for site,count in slots.items()))
            chosen=optimize(rows,slots)
            self.assertTrue(possible(chosen))
            feasible=([(o,d) for (o,_),d in zip(rows,way) if d] for way in product(*[[None,*opts] for _,opts in rows]))
            self.assertEqual(max(value(p) for p in feasible if possible(p)),value(chosen),trial)

    def test_station_projection_counts_only_arrivals_and_never_frees_a_reserved_slot_by_time(self):
        self.telemetry()
        a=self.queued()
        self.act('调度员',a,'assign',device='D-01')
        self.act('东区配送员',a,'load')
        self.telemetry(order_id=a,longitude=114.079)
        self.telemetry('D-02')
        b=self.queued()
        self.act('调度员',b,'assign',device='D-02')
        self.act('西区配送员',b,'load')
        self.act('西区配送员',b,'arrive')
        self.act('海棠站员',b,'handover')
        self.queued()
        def station():
            return next(s for s in self.coordination()['stations'] if s['id']=='海棠站')
        row=station()
        self.assertEqual((2,1,1,1,0),(row['load'],row['onsite'],row['incoming'],row['gap'],row['unknown']))
        self.assertEqual([1,2,2,2],row['forecast'])
        with patch('time.time',return_value=now()+301):
            row=station()
            self.assertEqual((2,1,1),(row['load'],row['unknown'],row['gap']))
            self.assertEqual([1,1,1,1],row['forecast'])
            self.assertEqual([],self.coordination()['matches'])
        self.act('海棠站员',b,'verify_pickup',pickup_code=self.order(b)['pickup_code'])
        self.assertEqual((1,0),(station()['load'],station()['gap']))

    def test_risk_escalation_recovery_and_severity_are_limited_to_dispatch(self):
        ops=self.keys['调度员']
        self.telemetry()
        first=self.queued()
        self.act('调度员',first,'assign',device='D-01')
        self.act('东区配送员',first,'load')
        oid=self.queued()
        with transaction() as db:
            db.execute('UPDATE orders SET changed=changed-485 WHERE id=?',(oid,))
        self.assertEqual(1,self.coordination()['warning'])
        with patch('time.time',return_value=now()+130):
            sweep()
            alerts=workspace('dispatch',ops,screen='incidents')['incidents']
            delayed=next(i for i in alerts if i['kind']=='queue_time')
            self.assertEqual('重要',delayed['severity'])
            self.assertTrue(delayed['advice'])
            self.assertNotIn('severity',self.order(oid))
            report('D-01',DeviceReport(action='offline'),self.keys['东区配送员'])
            urgent=workspace('dispatch',ops,compact=True)['incidents'][0]
            self.assertEqual(('紧急',first),(urgent['severity'],urgent['order_id']))
            self.assertIn('人工',urgent['advice'])
            self.telemetry('D-02')
            self.act('调度员',oid,'assign',device='D-02')
            self.assertFalse(any(i['kind']=='queue_time' for i in workspace('dispatch',ops)['incidents']))

    def test_peak_example_cannot_commit_or_change_live_data(self):
        from backend.fulfillment.app import BatchCommit,commit_batch
        from backend.fulfillment.store import db_path
        self.mixed_queue()
        before=db_path().read_bytes()
        trial=self.coordination(scenario='peak')
        self.assertEqual('peak',trial['scenario'])
        self.assertIsNone(trial['token'])
        self.assertGreater(len(trial['matches']),trial['sequential'])
        self.assertTrue(any(s['gap'] for s in trial['stations']))
        self.assertEqual(before,db_path().read_bytes())
        with self.assertRaises(HTTPException):
            commit_batch(BatchCommit(token='0'*64),self.keys['调度员'])
        self.assertEqual(2,self.coordination()['total'])

    def fleet_plan(self,who='调度员',**fields):
        return workspace('dispatch',self.keys[who],screen='fleet',**fields)['fleet']

    def test_fleet_combines_two_parcels_only_with_payload_energy_and_two_slots(self):
        orders={self.queued(),self.queued()}
        self.telemetry(max_payload_g=999)
        self.assertEqual(1,self.fleet_plan()['served'])
        self.telemetry(battery=29)
        self.assertEqual(1,self.fleet_plan()['served'])
        self.telemetry()
        plan=self.fleet_plan()
        self.assertEqual((1,2),(plan['baseline']['served'],plan['served']))
        trip,=plan['trips']
        self.assertEqual(('D-01',1000,orders),(trip['device'],trip['grams'],set(trip['orders'])))
        self.assertIsNotNone(plan['token'])
        self.assertIsNone(self.fleet_plan('运维观察员')['token'])
        self.assertEqual(0,self.view('调度员','dispatch')['stations'][1]['load'])
        with transaction() as db:
            db.execute("UPDATE stations SET capacity=1 WHERE id='海棠站'")
        self.assertEqual(1,self.fleet_plan()['served'])

    def confirm_fleet(self,plan,who='调度员',**fields):
        from backend.fulfillment.app import FleetCommit,commit_fleet
        payload=dict(token=plan['token'],objective=plan['objective'])
        return commit_fleet(FleetCommit(**{**payload,**fields}),self.keys[who])

    def test_fleet_commit_recomputes_the_plan_and_reserves_each_parcel_once(self):
        a,b=self.queued(),self.queued()
        self.telemetry()
        plan=self.fleet_plan()
        with self.assertRaises(HTTPException) as error:
            self.confirm_fleet(plan,'运维观察员')
        self.assertEqual(403,error.exception.status_code)
        self.telemetry(max_payload_g=990)
        with self.assertRaises(HTTPException):
            self.confirm_fleet(plan)
        self.assertEqual('queued',self.order(a)['stage'])
        self.telemetry()
        plan=self.fleet_plan()
        with ThreadPoolExecutor(2) as pool:
            receipts=list(pool.map(self.confirm_fleet,[plan,plan]))
        self.assertEqual(receipts[0],receipts[1])
        self.assertEqual((2,1),(receipts[0]['served'],receipts[0]['runs']))
        view=self.view('调度员','dispatch')
        self.assertEqual(2,next(s for s in view['stations'] if s['id']=='海棠站')['load'])
        self.assertEqual({a,b},set(view['devices'][0]['order_ids']))
        for oid in a,b:
            events=history(oid,self.keys['调度员'])
            self.assertEqual(1,sum(e['action']=='分配任务' for e in events))
            self.assertEqual('assigned',self.order(oid)['stage'])

    def test_fleet_carrier_confirms_the_pair_but_handover_and_customer_codes_stay_independent(self):
        from backend.fulfillment.app import positions
        a=self.queued()
        b=purchase(Purchase(product='rice',station='海棠站',request_key='other-customer'),self.keys['顾客乙'])['id']
        def other(who,action):
            version=self.view('顾客乙','customer')['orders'][0]['version']
            change(b,Change(version=version,action=action),self.keys[who])
        other('禾田店员','accept')
        other('禾田店员','ready')
        self.telemetry()
        plan=self.fleet_plan()
        self.confirm_fleet(plan)
        self.assertNotIn(b,str(self.view('顾客甲','customer')))
        self.assertFalse(self.view('西区配送员','partner')['orders'])
        def assigned(oid):
            return next(o for o in self.view('东区配送员','partner')['orders'] if o['id']==oid)
        self.assertEqual(b,assigned(a)['companion']['id'])
        with self.assertRaises(HTTPException):
            self.act('东区配送员',a,'load')
        self.act('东区配送员',a,'load',companion=assigned(a)['companion'])
        self.assertEqual('transit',assigned(b)['stage'])
        self.telemetry(order_id=b,longitude=114.065)
        for oid in a,b:
            self.assertEqual(114.065,positions(oid,self.keys['调度员'])[0]['longitude'])
        self.act('东区配送员',a,'arrive',companion=assigned(a)['companion'])
        self.assertEqual('arrived',assigned(b)['stage'])
        self.act('海棠站员',a,'handover')
        self.assertEqual([b],self.view('调度员','dispatch')['devices'][0]['order_ids'])
        self.assertNotIn('pickup_code',self.view('顾客乙','customer')['orders'][0])
        other('海棠站员','handover')
        self.assertTrue(self.view('调度员','dispatch')['devices'][0]['available'])
        self.act('海棠站员',a,'verify_pickup',pickup_code=self.order(a)['pickup_code'])
        self.assertEqual('ready',self.view('顾客乙','customer')['orders'][0]['stage'])
        self.assertEqual(1,next(s for s in self.view('调度员','dispatch')['stations'] if s['id']=='海棠站')['load'])

    def test_pair_load_uses_combined_reserve_and_offline_record_needs_both_versions(self):
        a,b=self.queued(),self.queued()
        self.telemetry()
        self.confirm_fleet(self.fleet_plan())
        self.telemetry(order_id=a,battery=29)
        pair=self.view('东区配送员','partner')['orders']
        self.assertCountEqual([a,b],[o['id'] for o in pair])
        for order in pair:
            self.assertNotIn('load',order['actions'])
            self.assertIn('余电',order['hint'])
            with self.assertRaises(HTTPException):
                self.act('东区配送员',order['id'],'load',companion=order['companion'])
        self.assertTrue(all('record_load' not in o['actions'] for o in self.view('调度员','dispatch')['orders']))
        report('D-01',DeviceReport(action='offline'),self.keys['东区配送员'])
        first,second=self.view('调度员','dispatch')['orders']
        self.assertIn('record_load',first['actions'])
        self.act('调度员',second['id'],'priority',priority=2)
        def record(companion):
            self.act('调度员',first['id'],'record_load',companion=companion,reason='已核实合送两份餐品')
        with self.assertRaises(HTTPException):
            record(first['companion'])
        record(next(o for o in self.view('调度员','dispatch')['orders'] if o['id']==first['id'])['companion'])
        self.assertEqual(['transit','transit'],[self.order(oid)['stage'] for oid in (a,b)])

    def test_fleet_shared_weight_rechecked_at_pickup_and_split_never_releases_busy_device(self):
        from backend.fulfillment.app import choose_route,RouteChoice,set_policy,PolicyChange,preview_route
        a,b=self.queued(),self.queued()
        self.telemetry()
        plan=self.fleet_plan()
        self.confirm_fleet(plan)
        actor=self.keys['调度员']
        def current():
            return next(o for o in self.view('调度员','dispatch')['orders'] if o['id']==a)
        original=current()
        self.assertEqual(plan['trips'][0]['arrival'],original['flight']['energy']['arrival_pct'])
        self.assertEqual(1000,preview_route(oid=a,authorization=actor)['weight_g'])
        with self.assertRaises(HTTPException):
            choose_route(a,RouteChoice(version=original['version'],goal='energy'),actor)
        self.telemetry(order_id=b,max_payload_g=910)
        with self.assertRaises(HTTPException):
            self.act('东区配送员',a,'load',companion=original['companion'])
        self.assertEqual({a,b},{i['order_id'] for i in self.view('调度员','dispatch')['incidents']
                                if i['kind']=='equipment' and not i['closed']})
        self.telemetry('D-02')
        self.act('调度员',a,'priority',priority=2)
        set_policy(PolicyChange(mode='auto',version=1),actor)
        self.assertEqual('D-02',current()['device'])
        self.assertNotIn('companion',current())
        self.assertEqual([b],self.view('调度员','dispatch')['devices'][0]['order_ids'])
        self.act('东区配送员',b,'load')
        self.assertEqual('transit',self.order(b)['stage'])

    def test_fleet_dispatch_and_low_battery_reservations_share_a_single_checked_snapshot(self):
        from backend.fulfillment.app import manage_charge,ChargeChange
        self.queued()
        self.telemetry()
        self.telemetry('D-02',battery=19,longitude=114.087,latitude=22.5335)
        plan=self.fleet_plan()
        self.assertEqual(['D-01'],[t['device'] for t in plan['trips']])
        self.assertEqual([('D-02','南门站')],[(c['device'],c['station']) for c in plan['charges']])
        actor=self.keys['调度员']
        manage_charge(ChargeChange(action='capacity',station='南门站',slots=2,version=1),actor)
        with self.assertRaises(HTTPException):
            self.confirm_fleet(plan)
        self.assertEqual(1,self.fleet_plan()['total'])
        self.assertEqual(1,self.confirm_fleet(self.fleet_plan())['charges'])
        view=workspace('dispatch',actor,screen='resources')
        self.assertEqual('南门站',view['devices'][1]['charge_station'])
        self.assertFalse(view['devices'][1]['available'])
        self.assertFalse(self.fleet_plan()['charges'])

    def test_fleet_objective_and_nearest_station_describe_real_support_without_changing_destinations(self):
        a,b=self.queued(),self.queued()
        for device in ('D-01','D-02'):
            self.telemetry(device,longitude=114.087,latitude=22.5335)
        eco=self.fleet_plan()
        fast=self.fleet_plan(objective='speed')
        self.assertEqual(1,eco['runs'])
        self.assertEqual(2,fast['runs'])
        self.assertLess(eco['energy'],fast['energy'])
        self.assertLess(fast['seconds'],eco['seconds'])
        self.assertEqual(1,eco['transfers'])
        self.assertEqual('南门站',eco['trips'][0]['source'])
        self.assertEqual('海棠站',eco['trips'][0]['station'])
        with self.assertRaises(HTTPException):
            self.confirm_fleet(eco,objective='speed')
        self.act('调度员',b,'takeover')
        with self.assertRaises(HTTPException):
            self.confirm_fleet(eco)
        latest=self.fleet_plan()
        self.assertEqual([a],latest['trips'][0]['orders'])
        self.assertEqual(1,latest['held'])

    def test_fleet_trial_isolated_uses_the_live_solver_and_accounts_for_every_station_and_device(self):
        sample=self.fleet_plan(scenario='peak')
        self.assertEqual(('peak',None),(sample['scenario'],sample['token']))
        self.assertEqual((5,7),(sample['baseline']['served'],sample['served']))
        self.assertTrue(sample['transfers'])
        self.assertEqual(2,len(sample['charges']))
        self.assertEqual(2,len({c['station'] for c in sample['charges']}))
        self.assertEqual(1,sample['held'])
        self.assertEqual(1,sum(s['pending'] for s in sample['sites']))
        devices=[entry['device'] for entry in sample['charges']+sample['trips']]+[d['device'] for d in sample['idle']]
        self.assertEqual(9,len(set(devices)))
        self.assertEqual(9,len(devices))
        for site in sample['sites']:
            self.assertLessEqual(site['load']+site['proposed'],site['capacity'])
        self.assertFalse(self.view('顾客甲','customer')['orders'])
        self.assertEqual(0,self.fleet_plan()['total'])
        with self.assertRaises(HTTPException):
            workspace('partner',self.keys['东区配送员'],screen='fleet')

    def test_fleet_history_splits_delivery_energy_only_if_loaded_together(self):
        a,b=self.queued(),self.queued()
        self.telemetry()
        self.confirm_fleet(self.fleet_plan())
        def peer():
            return next(o['companion'] for o in self.view('东区配送员','partner')['orders'] if o['id']==a)
        self.act('东区配送员',a,'load',companion=peer())
        self.act('东区配送员',a,'arrive',companion=peer())
        self.act('海棠站员',a,'handover')
        self.act('海棠站员',b,'handover')
        stats=self.operations()['summary']
        self.assertEqual(2,stats['arrived'])
        self.assertEqual(2,stats['modeled'])
        # The demo route uses 19.5 percentage points for the two 500 g parcels.
        self.assertEqual(9.8,stats['energy'])

    def test_fleet_large_queue_keeps_coverage_and_consolidates_compatible_singles(self):
        stamp=now()
        with transaction() as db:
            db.execute("UPDATE stations SET capacity=14 WHERE id='海棠站'")
            for i in range(14):
                name=f'F-{i:02}'
                db.execute("INSERT INTO devices VALUES(?,'东区配送',1,?,?)",(name,stamp,stamp))
                db.execute('INSERT INTO device_status VALUES(?,22.5475,114.0524,?,82,1000,0,?)',(name,stamp,stamp))
                db.execute("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,stage,created,changed)
                          VALUES(?,'顾客甲',?,'rice','禾田厨房',2200,'海棠站','queued',?,?)""",(name,name,stamp,stamp))
        plan=self.fleet_plan()
        self.assertFalse(plan['exact'])
        self.assertEqual((14,14,7),(plan['baseline']['served'],plan['served'],plan['runs']))
        self.assertEqual(14,len({o for t in plan['trips'] for o in t['orders']}))
        self.assertEqual(14,self.fleet_plan(objective='speed')['runs'])

    def test_fleet_failed_charge_rolls_back_both_orders_and_receipt_before_retry(self):
        import sqlite3
        from backend.fulfillment.app import decisions
        a,b=self.queued(),self.queued()
        self.telemetry()
        self.telemetry('D-02',battery=18,latitude=22.5335,longitude=114.087)
        plan=self.fleet_plan()
        with transaction() as db:
            db.execute("""CREATE TRIGGER stop_trial BEFORE INSERT ON charge_requests
                        BEGIN SELECT RAISE(ABORT,'simulated failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.confirm_fleet(plan)
        self.assertEqual(['queued','queued'],[self.order(o)['stage'] for o in (a,b)])
        self.assertFalse(any(e['action']=='全局调度' for e in decisions(self.keys['调度员'])))
        self.assertEqual(plan['token'],self.fleet_plan()['token'])
        with transaction() as db:
            db.execute('DROP TRIGGER stop_trial')
        self.assertEqual(2,self.confirm_fleet(plan)['served'])

    def test_fleet_never_pairs_conflicting_routes_or_charges_unreachable_or_stale_devices(self):
        from backend.fulfillment.app import choose_route,RouteChoice,set_policy,PolicyChange
        a=self.queued()
        self.queued()
        self.telemetry()
        self.telemetry('D-02',battery=11)
        actor=self.keys['调度员']
        choose_route(a,RouteChoice(version=self.order(a)['version'],goal='energy',closed='direct'),actor)
        plan=self.fleet_plan()
        self.assertEqual(1,plan['served'])
        self.assertFalse(plan['charges'])
        self.telemetry('D-02',battery=18,latitude=22.5335,longitude=114.087)
        with transaction() as db:
            db.execute("UPDATE device_status SET telemetry_at=telemetry_at-301 WHERE device='D-02'")
        self.assertFalse(self.fleet_plan()['charges'])
        set_policy(PolicyChange(mode='manual',version=1),actor)
        self.assertIsNone(self.fleet_plan()['token'])
        with self.assertRaises(HTTPException):
            self.confirm_fleet(plan)

    def advisor(self,who='调度员',**fields):
        return workspace('dispatch',self.keys[who],screen='advisor',compact=True,**fields)['advisor']

    def review(self,case,decision='approve',reason='已联系原配送方，确认未接货',who='调度员'):
        from backend.fulfillment.app import Review,review_advice
        body=Review(issue=case['id'],token=case['token'],decision=decision,reason=reason)
        return review_advice(body,self.keys[who])

    def test_advisor_review_revalidates_and_retries_return_the_same_receipt(self):
        from backend.fulfillment.app import progress
        oid=self.interrupted_pickup()
        case=self.advisor()['selected']
        for who in ('运维观察员','顾客甲','东区配送员'):
            with self.assertRaises(HTTPException) as denied:
                self.review(case,who=who)
            self.assertEqual(403,denied.exception.status_code)
        self.telemetry('D-02',battery=12)
        with self.assertRaises(HTTPException) as stale:
            self.review(case)
        self.assertEqual(409,stale.exception.status_code)
        self.assertEqual('follow',self.advisor()['selected']['action'])
        self.telemetry('D-02',battery=79)
        updated=self.advisor()['selected']
        with self.assertRaises(HTTPException):
            self.review(updated,reason='  ')
        with ThreadPoolExecutor(max_workers=2) as pool:
            receipts=list(pool.map(self.review,[updated,updated]))
        self.assertEqual(receipts[0],receipts[1])
        self.assertEqual('D-02',receipts[0]['target'])
        with self.assertRaises(HTTPException):
            self.review(updated,decision='decline')
        self.assertEqual(oid,self.view('西区配送员','partner')['devices'][0]['order_id'])
        self.assertEqual(1,sum(e['action']=='重新分配' for e in history(oid,self.keys['调度员'])))
        for item in case['issues']:
            record=incident_history(item['id'],self.keys['调度员'])
            self.assertIsNotNone(record['closed'])
            self.assertIn('批准处置',[e['action'] for e in record['history']])
        self.assertNotIn('原配送方',str(progress(oid,self.keys['顾客甲'])))

    def interrupted_pickup(self):
        self.telemetry()
        self.telemetry('D-02',battery=82)
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        with transaction() as db:
            db.execute('UPDATE orders SET changed=changed-650 WHERE id=?',(oid,))
        report('D-01',DeviceReport(action='offline'),self.keys['东区配送员'])
        return oid

    def test_advisor_focus_matches_related_issue_and_never_substitutes_another_case(self):
        self.interrupted_pickup()
        case=self.advisor()['selected']
        for issue in case['issues']:
            panel=self.advisor(focus=issue['id'])
            self.assertFalse(panel['focus_missing'])
            self.assertEqual(case['id'],panel['selected']['id'])
        self.review(case)
        self.assertTrue(self.advisor()['selected'])
        for panel in (self.advisor(focus=case['id']),self.advisor(scenario='peak',focus=99999)):
            self.assertTrue(panel['focus_missing'])
            self.assertTrue(panel['cases'])
            self.assertIsNone(panel['selected'])

    def test_advisor_groups_related_signals_explains_the_replacement_without_acting(self):
        from backend.fulfillment.store import db_path
        oid=self.interrupted_pickup()
        before=db_path().read_bytes()
        panel=self.advisor()
        case=panel['selected']
        self.assertEqual((1,2),(panel['total'],panel['signals']))
        self.assertEqual({'offline','load'},{s['kind'] for s in case['issues']})
        self.assertEqual((oid,'D-01','重要'),(case['order_id'],case['device'],case['severity']))
        self.assertEqual(('reassign','D-02'),(case['action'],case['target']))
        self.assertTrue(case['seconds'] and case['arrival'] and case['token'])
        self.assertIn('离线',case['cause'])
        self.assertIn('载荷',case['choices'][0]['reason'])
        self.assertIsNone(self.advisor('运维观察员')['selected']['token'])
        self.assertEqual(before,db_path().read_bytes())
        for user in ('东区配送员','顾客乙','海棠站员'):
            with self.assertRaises(HTTPException):
                self.advisor(user)
        with self.assertRaises(HTTPException):
            workspace('customer',self.keys['顾客甲'],screen='advisor')

    def test_advisor_separates_rejection_recovery_and_measured_delivery(self):
        oid=self.interrupted_pickup()
        case=self.advisor()['selected']
        self.review(case,'decline','先等待配送方回电')
        self.assertEqual(oid,self.view('东区配送员','partner')['devices'][0]['order_id'])
        refreshed=self.advisor()['selected']
        self.assertEqual('decline',refreshed['last']['decision'])
        self.assertNotEqual(case['token'],refreshed['token'])
        self.review(refreshed)
        def audit():
            return self.advisor('运维观察员',archive=True)['report']
        report=audit()
        self.assertEqual((2,1,1,0),(report['total'],report['approved'],report['resolved'],report['arrived']))
        self.assertEqual('decline',report['rows'][1]['decision'])
        self.assertIsNone(report['rows'][0]['actual'])
        self.act('西区配送员',oid,'load')
        with patch('time.time',return_value=now()+120):
            self.act('西区配送员',oid,'arrive')
            report=audit()
        self.assertEqual(1,report['arrived'])
        self.assertEqual('D-02',report['rows'][0]['target'])
        self.assertIn(report['rows'][0]['actual'],(120,121))
        self.assertEqual(case['seconds'],report['rows'][0]['seconds'])
        self.assertNotIn('token',str(report))

    def test_advisor_exercise_previews_an_approval_in_isolation_and_exposes_no_live_ticket(self):
        from backend.fulfillment.store import db_path
        self.interrupted_pickup()
        before=db_path().read_bytes()
        demo=self.advisor('运维观察员',scenario='peak')
        self.assertEqual('peak',demo['scenario'])
        self.assertGreaterEqual(demo['total'],3)
        self.assertEqual('紧急',demo['selected']['severity'])
        self.assertTrue(any(r['title']=='站点容量已满' and r['severity']=='重要' for r in demo['cases']))
        self.assertTrue(any(r['order_id']=='EX-501' for r in demo['cases']))
        for row in demo['cases']:
            case=self.advisor(scenario='peak',focus=row['id'])['selected']
            self.assertIsNone(case['token'])
            if case['order_id']=='EX-501':
                self.assertEqual('reassign',case['action'])
                self.assertEqual('D-02',case['preview']['target'])
                self.assertEqual(0,case['preview']['remaining'])
            elif case['stage']=='transit':
                self.assertEqual('follow',case['action'])
                self.assertEqual(case['device'],case['preview']['device'])
                self.assertEqual(case['count'],case['preview']['remaining'])
        self.assertEqual(before,db_path().read_bytes())
        self.assertEqual(0,self.advisor(archive=True)['report']['total'])
        with self.assertRaises(HTTPException):
            self.advisor(archive=True,scenario='peak')

    def test_advisor_respects_batch_match_and_does_not_issue_the_rest_of_the_batch(self):
        light,heavy=self.mixed_queue()
        row=next(r for r in self.advisor()['cases'] if r['order_id']==light)
        case=self.advisor(focus=row['id'])['selected']
        self.assertEqual(('assign','D-02'),(case['action'],case['target']))
        self.assertIn('400 克',case['rationale'])
        self.review(case,reason='确认小件使用轻载设备')
        self.assertEqual('queued',self.order(heavy)['stage'])
        self.assertEqual(light,self.view('西区配送员','partner')['devices'][0]['order_id'])

    def test_advisor_never_rebinds_a_held_or_loaded_order_and_checks_each_new_note(self):
        oid=self.interrupted_pickup()
        old=self.advisor()['selected']
        self.act('调度员',oid,'takeover')
        with self.assertRaises(HTTPException):
            self.review(old)
        case=self.advisor()['selected']
        self.assertEqual('follow',case['action'])
        self.assertIn('人工接管',case['advice'])
        self.act('调度员',oid,'record_load',reason='人工核实已接货')
        case=self.advisor()['selected']
        self.assertEqual(('紧急','follow',None),(case['severity'],case['action'],case['target']))
        note(case['id'],IssueNote(note='正在联系'),self.keys['调度员'])
        with self.assertRaises(HTTPException):
            self.review(case)
        self.review(self.advisor()['selected'],reason='确认仍在配送，等待位置上报')
        self.assertIsNone(self.advisor()['selected']['token'])
        self.assertEqual(oid,self.view('东区配送员','partner')['devices'][0]['order_id'])
        self.assertEqual(0,self.advisor(archive=True)['report']['resolved'])
        report('D-01',DeviceReport(action='online'),self.keys['东区配送员'])
        self.assertEqual(1,self.advisor(archive=True)['report']['resolved'])

    def test_advisor_reopens_review_after_two_minutes_for_unresolved_urgent_cases(self):
        oid=self.interrupted_pickup()
        self.act('调度员',oid,'record_load',reason='配送方已取走餐品')
        stamp=now()
        with patch('time.time',return_value=stamp):
            self.review(self.advisor()['selected'],reason='联系配送方核实位置')
        with patch('time.time',return_value=stamp+119):
            case=self.advisor()['selected']
            self.assertIsNone(case['token'])
            self.assertFalse(case['overdue'])
            self.assertEqual(stamp+120,case['check_at'])
        with patch('time.time',return_value=stamp+120):
            due=self.advisor()
            self.assertEqual(1,due['overdue'])
            self.assertTrue(due['selected']['token'])
            self.review(due['selected'],reason='再次联系配送方，仍需跟进')
            self.assertEqual(stamp+240,self.advisor()['selected']['check_at'])
            self.assertEqual(oid,self.view('东区配送员','partner')['devices'][0]['order_id'])

    def test_advisor_excludes_later_reassignments_and_aggregates_the_review_once(self):
        from backend.fulfillment.app import decisions
        oid=self.interrupted_pickup()
        self.review(self.advisor()['selected'])
        log=decisions(self.keys['运维观察员'])
        self.assertEqual(1,sum(row['action']=='批准处置' for row in log))
        self.online()
        self.telemetry()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('调度员',oid,'assign',device='D-02')
        self.act('西区配送员',oid,'load')
        self.act('西区配送员',oid,'arrive')
        review=self.advisor(archive=True)['report']
        self.assertEqual((1,0),(review['assigned'],review['arrived']))
        self.assertTrue(review['rows'][0]['diverted'])
        self.assertIsNone(review['rows'][0]['actual'])

    def test_advisor_assignment_failure_rolls_back_audit_and_all_related_issues(self):
        import sqlite3
        oid=self.interrupted_pickup()
        case=self.advisor()['selected']
        with transaction() as db:
            db.execute("""CREATE TRIGGER stop_reassignment BEFORE UPDATE OF device ON orders
                        BEGIN SELECT RAISE(ABORT,'assignment rejected'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.review(case)
        after=self.advisor()['selected']
        self.assertEqual(case['token'],after['token'])
        self.assertEqual(0,self.advisor(archive=True)['report']['total'])
        self.assertEqual(oid,self.view('东区配送员','partner')['devices'][0]['order_id'])
        for issue in case['issues']:
            record=incident_history(issue['id'],self.keys['运维观察员'])
            self.assertEqual('待处理',record['status'])
            self.assertNotIn('批准处置',[e['action'] for e in record['history']])

    def test_advisor_explains_an_eta_alert_without_replacing_a_healthy_device(self):
        self.telemetry()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        due=now()-90
        with transaction() as db:
            db.execute('UPDATE order_routes SET due=? WHERE order_id=?',(due,oid))
        sweep()
        row=next(r for r in self.advisor()['cases'] if r['order_id']==oid)
        case=self.advisor(focus=row['id'])['selected']
        self.assertEqual('follow',case['action'])
        self.assertEqual(due,case['due'])
        self.assertGreater(case['estimate'],due+60)
        self.assertIn('超时',case['advice'])

    def test_advisor_manual_mode_keeps_the_original_binding_and_only_shows_support_count(self):
        from backend.fulfillment.app import PolicyChange, set_policy,open_support,Support
        oid=self.interrupted_pickup()
        original=self.advisor()['selected']
        set_policy(PolicyChange(version=1,mode='manual'),self.keys['调度员'])
        with self.assertRaises(HTTPException):
            self.review(original)
        self.assertIn('手动模式',self.advisor()['selected']['advice'])
        open_support(oid,Support(kind='complaint',message='核实配送情况',request_key='complaint-500'),self.keys['顾客甲'])
        panel=self.advisor()
        self.assertEqual(1,panel['support'])
        self.assertNotIn('核实配送情况',str(panel))
        self.review(panel['selected'],reason='已改用手动处理')
        self.assertEqual(oid,self.view('东区配送员','partner')['devices'][0]['order_id'])
        self.assertEqual(1,self.advisor()['support'])

    def operations(self,who='调度员',**fields):
        return workspace('dispatch',self.keys[who],screen='operations',compact=True,**fields)['operations']

    def test_simulation_uses_same_workload_enforces_slots_and_never_commits(self):
        from backend.fulfillment.app import Simulation,simulate
        from backend.fulfillment.store import db_path
        from pydantic import ValidationError
        self.queued()
        self.telemetry()
        before=db_path().read_bytes()
        def run(waves,devices=2,slots=2,user='运维观察员'):
            return simulate(Simulation(waves=waves,devices=devices,slots=slots),self.keys[user])
        comparison=run([2,0,0,0])
        self.assertEqual(comparison,run([2,0,0,0],user='调度员'))
        cases=comparison['cases']
        self.assertEqual(['single','batch','eco'],[c['strategy'] for c in cases])
        self.assertEqual([1,2,2],[c['frames'][0]['active'] for c in cases])
        self.assertLess(cases[2]['energy'],cases[1]['energy'])
        self.assertGreater(cases[2]['minutes'],cases[1]['minutes'])
        self.assertEqual(1,run([2,0,0,0],slots=1)['cases'][1]['frames'][0]['active'])
        for case in run([2,7,3,10],devices=3,slots=1)['cases']:
            self.assertEqual(61,len(case['frames']))
            self.assertLessEqual(case['on_time'],case['frames'][-1]['arrived'])
            for minute,frame in enumerate(case['frames']):
                self.assertEqual(sum([2,7,3,10][:minute//15+1]),
                                 frame['waiting']+frame['active']+frame['arrived'])
                self.assertLessEqual(frame['active'],2)
        for waves in ([0]*4,[1,-1,2,2],[1,2],[20,21,20,20],[True,0,0,0]):
            with self.assertRaises(ValidationError):
                run(waves)
        for user in ('顾客乙','海棠站员','东区配送员'):
            with self.assertRaises(HTTPException):
                run([2,0,0,0],user=user)
        self.assertEqual(before,db_path().read_bytes())

    def test_operations_trial_is_separate_paged_and_has_illustrative_tracks(self):
        from backend.fulfillment.store import db_path
        oid=self.queued()
        before=db_path().read_bytes()
        with patch.dict(os.environ,MOZI_DISPATCH_MAP='missing-config.json'):
            example=self.operations(scenario='peak')
            second=self.operations(scenario='peak',page=2)
        self.assertEqual('peak',example['scenario'])
        self.assertEqual(7,example['forecast']['samples'])
        self.assertGreater(max(s['gap'] for s in example['forecast']['slots']),0)
        self.assertGreater(len(example['sites']),2)
        self.assertNotIn(oid,str(example))
        self.assertFalse(set(r['id'] for r in example['archive']) & set(r['id'] for r in second['archive']))
        path=second['archive'][0]['sample']
        self.assertGreater(len(path),2)
        self.assertEqual(second['archive'][0]['arrived'],path[-1]['at'])
        self.assertEqual(before,db_path().read_bytes())
        self.assertEqual(1,self.operations()['summary']['orders'])
        for portal,who in [('customer','顾客甲'),('partner','南街店员')]:
            with self.assertRaises(HTTPException):
                workspace(portal,self.keys[who],screen='operations',scenario='peak')

    def test_operations_forecast_handles_midnight_known_bookings_and_unavailable_devices(self):
        self.assertEqual(0,self.operations()['forecast']['samples'])
        stamp=1735746600  # 23:50 Beijing time
        with patch('time.time',return_value=stamp-8*86400):
            self.place()
        for day in range(7,0,-1):
            with patch('time.time',return_value=stamp-day*86400+60):
                self.place()
                self.place()
                self.act('顾客甲',self.place(),'cancel')
                self.place(scheduled=stamp-day*86400+90)
            with patch('time.time',return_value=stamp-day*86400+900):
                self.place()
        with transaction() as db:
            db.execute("UPDATE orders SET stage='collected' WHERE stage IN ('pending','reserved')")
        with patch('time.time',return_value=stamp):
            self.telemetry()
            self.telemetry('D-02',charging=True)
            self.queued()
            self.place(scheduled=stamp+180)
            self.place(scheduled=stamp+3600)
            data=self.operations(days=1)
            self.assertEqual(4,data['summary']['orders'])  # Also includes today's 00:05 order.
            self.assertEqual(3,data['hours'][23])
            fc=data['forecast']
            self.assertEqual((7,1,1),(fc['samples'],fc['available'],fc['backlog']))
            self.assertEqual([2,1,0,0],[s['predicted'] for s in fc['slots']])
            self.assertEqual([1,0,0,0],[s['reserved'] for s in fc['slots']])
            self.assertEqual([3,0,0,0],[s['gap'] for s in fc['slots']])
            self.assertEqual(4,sum(sum(s['demand']) for s in data['sites']))
            self.assertEqual(fc,self.operations(days=30,station='南门站')['forecast'])
            for fields in (dict(station='已注销站'),dict(days=0)):
                with self.assertRaises(HTTPException):
                    self.operations(**fields)

    def test_operations_counts_only_comparable_arrivals_and_replays_reported_positions(self):
        from backend.fulfillment.app import positions
        self.telemetry()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('东区配送员',oid,'load')
        self.telemetry(order_id=oid,longitude=114.06)
        self.telemetry(order_id=oid,longitude=114.08)
        self.act('东区配送员',oid,'arrive')
        self.act('顾客甲',self.place(),'cancel')
        self.place()
        with transaction() as db:
            stamp=now()
            db.execute("UPDATE events SET at=? WHERE action='配送方接货'",(stamp-175,))
            db.execute("UPDATE events SET at=? WHERE action='配送到站'",(stamp,))
            db.execute("UPDATE order_routes SET due=?",(stamp-60,))
        data=self.operations('运维观察员')
        stats=data['summary']
        self.assertEqual((3,1,1,175),(stats['orders'],stats['cancelled'],stats['arrived'],stats['seconds']))
        self.assertEqual((1,1,1),(stats['timed'],stats['on_time'],stats['modeled']))
        self.assertGreater(stats['energy'],0)
        self.assertEqual(3,sum(data['hours']))
        self.assertEqual(3,sum(site['orders'] for site in data['sites']))
        self.assertEqual([(oid,2)],[(r['id'],r['points']) for r in data['archive']])
        self.assertEqual(2,len(positions(oid,self.keys['运维观察员'])))
        self.assertNotIn('顾客甲',str(data))
        self.assertIsNone(self.operations(station='南门站')['summary']['seconds'])
        with transaction() as db:
            db.execute('UPDATE order_routes SET due=due-1')
        self.assertEqual(0,self.operations()['summary']['on_time'])
        with transaction() as db:
            db.execute('UPDATE order_routes SET due=NULL')
        with patch.dict(os.environ,MOZI_DISPATCH_MAP='missing-config.json'):
            missing=self.operations()['summary']
            self.assertEqual((0,None,0),(missing['modeled'],missing['energy'],missing['timed']))
        for user in ('顾客甲','东区配送员','禾田店员'):
            with self.assertRaises(HTTPException):
                self.operations(user)

    def test_eta_warning_is_filterable_and_resolves_on_arrival(self):
        key=self.keys['调度员']
        self.telemetry()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('东区配送员',oid,'load')
        with transaction() as db:
            db.execute('UPDATE order_routes SET due=? WHERE order_id=?',(now()-60,oid))
        sweep()
        def filtered():
            return workspace('dispatch',key,screen='incidents',level='重要')
        warning=filtered()
        self.assertEqual(1,warning['incident_total'])
        self.assertEqual('eta_delay',warning['incidents'][0]['kind'])
        self.assertEqual('delayed',self.order(oid)['eta']['state'])
        self.act('东区配送员',oid,'arrive')
        self.assertEqual(0,filtered()['incident_total'])

    def test_held_and_oversized_jobs_do_not_block_eligible_work_later_in_queue(self):
        self.telemetry(max_payload_g=400)
        for _ in range(12):
            self.queued()
        oid=purchase(Purchase(product='noodle',station='海棠站',request_key='after-heavy-jobs'),self.keys['顾客甲'])['id']
        self.act('南街店员',oid,'accept')
        self.act('南街店员',oid,'ready')
        self.act('调度员',oid,'takeover')
        self.assertFalse(self.coordination()['matches'])
        self.act('调度员',oid,'resume')
        plan=self.coordination()
        self.assertEqual(oid,plan['matches'][0]['order_id'])
        self.assertEqual(5,len(plan['unmatched']))
        self.assertEqual(13,plan['total'])
        self.assertIn('载荷',plan['unmatched'][0]['reason'])
        shortage=workspace('dispatch',self.keys['调度员'],screen='incidents',q='无可用运力')
        self.assertEqual(12,shortage['incident_total'])

    def test_batch_mid_commit_error_rolls_back_orders_reservations_and_decision_logs(self):
        from backend.fulfillment import app as service
        ops=self.keys['调度员']
        ids=self.mixed_queue()
        body=service.BatchCommit(token=self.coordination()['token'])
        real_assign=service.assign
        def fail_second(db,order,*args):
            if order['id']==ids[1]:
                raise RuntimeError('transaction rollback test')
            real_assign(db,order,*args)
        with patch.object(service,'assign',side_effect=fail_second),self.assertRaises(RuntimeError):
            service.commit_batch(body,ops)
        with transaction(write=False) as db:
            self.assertEqual(2,db.execute("SELECT count(*) FROM orders WHERE stage='queued' AND device IS NULL").fetchone()[0])
            self.assertEqual(0,db.execute("SELECT count(*) FROM order_routes").fetchone()[0])
            self.assertEqual(0,db.execute("SELECT count(*) FROM events WHERE action='分配任务'").fetchone()[0])
        self.assertEqual(2,service.commit_batch(body,ops)['count'])

    def test_batch_station_pressure_and_policy_change_invalidate_proposals(self):
        from backend.fulfillment.app import BatchCommit,commit_batch,set_policy,PolicyChange
        light,heavy=self.mixed_queue()
        ops=self.keys['调度员']
        plan=self.coordination()
        station=next(s for s in plan['stations'] if s['id']=='海棠站')
        self.assertEqual([0,0,0,0],station['forecast'])
        self.assertEqual(2,station['additional'][-1])
        self.assertEqual(0,station['load'])
        with transaction() as db:
            db.execute("UPDATE stations SET capacity=1 WHERE id='海棠站'")
        with self.assertRaises(HTTPException):
            commit_batch(BatchCommit(token=plan['token']),ops)
        changed=self.coordination()
        self.assertEqual([light],[m['order_id'] for m in changed['matches']])
        set_policy(PolicyChange(mode='manual',version=1),ops)
        with self.assertRaises(HTTPException):
            commit_batch(BatchCommit(token=changed['token']),ops)
        self.assertEqual('queued',self.order(heavy)['stage'])
        self.assertEqual('queued',self.order(light)['stage'])

    def test_web_login_routes_roles_and_preserves_workspace_permissions(self):
        for who,portal in [('顾客甲','customer'),('禾田店员','partner'),('东区配送员','partner'),
                           ('海棠站员','partner'),('调度员','dispatch'),('运维观察员','dispatch')]:
            with self.subTest(who=who):
                session = login(self.keys[who])
                token = 'Bearer '+session['session']
                self.assertEqual(portal,session['portal'])
                self.assertEqual(who,workspace(portal,token)['name'])
                self.assertEqual(portal,current_session(token)['portal'])
                with self.assertRaises(HTTPException):
                    workspace('partner' if portal=='dispatch' else 'dispatch',token)
                with self.assertRaises(HTTPException):
                    login(token)
                logout(token)
                with self.assertRaises(HTTPException):
                    workspace(portal,token)

    def test_web_session_expiry_and_independent_logins(self):
        with self.assertRaises(HTTPException):
            login('Bearer invalid')
        first = 'Bearer '+login(self.keys['调度员'])['session']
        second = 'Bearer '+login(self.keys['禾田店员'])['session']
        logout(first)
        self.assertEqual('partner',current_session(second)['portal'])
        with transaction() as db:
            db.execute('UPDATE web_sessions SET expires=?',(now()-1,))
        with self.assertRaises(HTTPException):
            current_session(second)

    def test_only_partner_workspace_exposes_own_assigned_scope(self):
        for who,scope in [('禾田店员','禾田厨房'),('东区配送员','东区配送'),('海棠站员','海棠站')]:
            self.assertEqual(scope,workspace('partner',self.keys[who],screen='tasks')['scope'])
        for who,portal in [('顾客甲','customer'),('调度员','dispatch'),('运维观察员','dispatch')]:
            self.assertNotIn('scope',self.view(who,portal))

    def test_dispatch_network_includes_catalog_before_first_order(self):
        for actor in ('调度员','运维观察员'):
            view = self.view(actor,'dispatch')
            self.assertCountEqual(view['stores'],['禾田厨房','南街面馆'])
            self.assertCountEqual([row['id'] for row in view['stations']],['海棠站','南门站'])
            self.assertEqual([],view['orders'])
        self.assertNotIn('stores',self.view('禾田店员','partner'))

    def online(self, who='东区配送员', device='D-01'):
        report(device,DeviceReport(action='online'),self.keys[who])
        report(device,DeviceReport(action='position'),self.keys[who])

    def test_arrival_handover_pickup_and_audit(self):
        self.online()
        oid = self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('东区配送员',oid,'load')
        self.act('东区配送员',oid,'arrive')
        self.assertNotIn('pickup_code',self.order(oid))
        for who in ['南门站员','东区配送员','调度员','顾客甲']:
            with self.assertRaises(HTTPException):
                self.act(who,oid,'handover')
        self.act('海棠站员',oid,'handover')
        self.assertEqual('可以取餐啦',self.order(oid)['label'])
        self.assertTrue(self.order(oid)['pickup_code'])
        self.assertNotIn('pickup_code',self.view('禾田店员','partner')['orders'][0])
        self.act('海棠站员',oid,'verify_pickup',pickup_code=self.order(oid)['pickup_code'])
        self.assertEqual('collected',self.order(oid)['stage'])
        self.assertEqual('站点确认交接',history(oid,self.keys['调度员'])[-2]['action'])

    def test_queue_recovery_scopes_and_reassignment(self):
        oid = self.queued()
        ops = self.view('运维观察员','dispatch')
        incident = next(i for i in ops['incidents'] if i['kind']=='fleet')
        self.assertEqual(oid,incident['order_id'])
        self.assertEqual([],self.view('南街店员','partner')['orders'])
        self.assertEqual([],self.view('顾客乙','customer')['orders'])
        for who,act in [('南街店员','accept'),('运维观察员','assign'),('禾田店员','assign')]:
            with self.assertRaises(HTTPException):
                self.act(who,oid,act,device='D-01')
        with self.assertRaises(HTTPException):
            self.view('顾客甲','dispatch')
        with self.assertRaises(HTTPException):
            self.act('调度员',oid,'assign',device='D-01')
        note(incident['id'],IssueNote(note='已联系配送方'),self.keys['调度员'])
        self.online()
        self.act('调度员',oid,'assign',device='D-01')
        self.online('西区配送员','D-02')
        self.act('调度员',oid,'assign',device='D-02')
        with self.assertRaises(HTTPException):
            self.act('东区配送员',oid,'load')
        closed = incident_history(incident['id'],self.keys['调度员'])
        self.assertIsNotNone(closed['closed'])
        self.assertEqual(['发现异常','跟进异常','资源已恢复','异常关闭'],[e['action'] for e in closed['history']])
        self.assertEqual('调度员',closed['history'][-1]['actor'])
        self.assertEqual('',self.order(oid)['hint'])
        self.assertEqual('assigned',self.view('禾田店员','partner')['orders'][0]['stage'])

    def test_scheduled_rejection_and_expired_acceptance(self):
        oid = self.place(scheduled=now()+3600)
        self.assertEqual('reserved',self.order(oid)['stage'])
        with self.assertRaises(HTTPException):
            self.act('禾田店员',oid,'accept')
        with transaction() as db:
            db.execute('UPDATE orders SET scheduled=? WHERE id=?',(now()-5,oid))
        sweep()
        self.assertEqual('pending',self.order(oid)['stage'])
        with transaction() as db:
            db.execute('UPDATE orders SET changed=changed-650 WHERE id=?',(oid,))
        sweep()
        self.assertIn('accept',[i['kind'] for i in self.view('调度员','dispatch')['incidents']])
        self.act('禾田店员',oid,'reject',reason='餐品售罄')
        self.assertEqual('餐品售罄',self.order(oid)['reason'])

    def test_device_station_capacity_and_concurrent_assignment(self):
        self.online()
        orders = [self.queued(),self.queued()]
        def try_assign(oid):
            try:
                self.act('调度员',oid,'assign',device='D-01')
                return True
            except HTTPException:
                return False
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(try_assign,orders))
        self.assertEqual(1,sum(outcomes))
        winner = orders[outcomes.index(True)]
        self.act('东区配送员',winner,'load')
        with transaction() as db:
            db.execute('UPDATE orders SET changed=changed-400 WHERE id=?',(winner,))
            db.execute('UPDATE devices SET position_at=position_at-400,heartbeat=heartbeat-400')
            db.execute('UPDATE stations SET capacity=1')
        sweep()
        kinds = {i['kind'] for i in self.view('调度员','dispatch')['incidents'] if not i['closed']}
        self.assertTrue({'offline','position','capacity'}.issubset(kinds))
        self.online('西区配送员','D-02')
        with self.assertRaises(HTTPException):
            self.act('调度员',orders[outcomes.index(False)],'assign',device='D-02')
        self.act('东区配送员',winner,'arrive')
        with transaction() as db:
            db.execute('UPDATE orders SET changed=changed-650 WHERE id=?',(winner,))
        sweep()
        self.assertIn('handover',[i['kind'] for i in self.view('调度员','dispatch')['incidents'] if not i['closed']])

    def test_offline_load_and_redispatch(self):
        self.online()
        oid = self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        report('D-01', DeviceReport(action='offline'), self.keys['东区配送员'])
        with self.assertRaises(HTTPException) as failed:
            self.act('东区配送员',oid,'load')
        self.assertEqual(409,failed.exception.status_code)
        self.assertEqual('assigned', self.order(oid)['stage'])
        self.online()
        with transaction() as db:
            db.execute('UPDATE devices SET heartbeat=heartbeat-301')
            db.execute('UPDATE orders SET changed=changed-610')
        with self.assertRaises(HTTPException):
            self.act('东区配送员',oid,'load')
        self.act('调度员',oid,'priority',priority=2)
        self.assertIn('接货超时',self.view('调度员','dispatch')['orders'][0]['hint'])
        self.online('西区配送员','D-02')
        self.act('调度员',oid,'assign',device='D-02')
        self.act('西区配送员',oid,'load')
        self.assertEqual('transit', self.order(oid)['stage'])

    def test_manual_load_requires_dispatch_reason_and_offline_device(self):
        self.online()
        oid = self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        with self.assertRaises(HTTPException):
            self.act('调度员',oid,'record_load',reason='已电话核对')
        report('D-01',DeviceReport(action='offline'),self.keys['东区配送员'])
        for who,reason in [('调度员',' '),('东区配送员','已核对'),('运维观察员','已核对')]:
            with self.assertRaises(HTTPException):
                self.act(who,oid,'record_load',reason=reason)
        self.act('调度员',oid,'record_load',reason='已电话核对')
        self.assertEqual('transit',self.order(oid)['stage'])
        event=next(e for e in history(oid,self.keys['调度员']) if e['action']=='调度补录接货')
        self.assertEqual(('调度员','已电话核对'),(event['actor'],event['detail']))

    def test_pickup_requires_station_verification_and_releases_only_once(self):
        self.online()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('东区配送员',oid,'load')
        self.act('东区配送员',oid,'arrive')
        self.act('海棠站员',oid,'handover')
        def load():
            return next(s['load'] for s in self.view('调度员','dispatch')['stations'] if s['id']=='海棠站')
        self.act('顾客甲',oid,'collect')
        self.assertEqual(1,load())
        self.assertTrue(self.order(oid)['pickup_reported'])
        self.act('顾客甲',oid,'undo_collect')
        self.assertFalse(self.order(oid)['pickup_reported'])
        self.assertNotIn('pickup_code', self.view('海棠站员','partner')['orders'][0])
        code=self.order(oid)['pickup_code']
        for who,value in [('南门站员',code),('海棠站员','wrong'),('顾客甲',code)]:
            with self.assertRaises(HTTPException):
                self.act(who,oid,'verify_pickup',pickup_code=value)
        self.assertEqual(1,load())
        self.act('海棠站员',oid,'verify_pickup',pickup_code=code.lower())
        self.assertEqual(0,load())
        with self.assertRaises(HTTPException):
            self.act('海棠站员',oid,'verify_pickup',pickup_code=code)
        self.assertNotIn('pickup_code',self.order(oid))
        self.assertNotIn(code, str(history(oid,self.keys['调度员'])))

    def test_overdue_pickup_escalates_and_can_be_corrected_after_check(self):
        self.online()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('东区配送员',oid,'load')
        self.act('东区配送员',oid,'arrive')
        self.act('海棠站员',oid,'handover')
        with self.assertRaises(HTTPException):
            self.act('调度员',oid,'resolve_pickup',reason='过早')
        with transaction() as db:
            db.execute('UPDATE orders SET changed=changed-1801')
        sweep()
        self.assertIn('取餐核验超时',self.view('海棠站员','partner')['orders'][0]['hint'])
        self.assertEqual('ready',self.order(oid)['stage'])
        with self.assertRaises(HTTPException):
            self.act('调度员',oid,'resolve_pickup',reason=' ')
        self.act('调度员',oid,'resolve_pickup',reason='现场复核，餐品已取走')
        self.assertEqual('collected',self.order(oid)['stage'])
        self.assertTrue(any(e['detail']=='现场复核，餐品已取走' for e in history(oid,self.keys['调度员'])))

    def test_notes_do_not_duplicate_recovery(self):
        oid=self.queued()
        def issue():
            return next(i for i in self.view('调度员','dispatch')['incidents'] if i['order_id']==oid)
        incident=issue()['id']
        self.online()
        for _ in range(3):
            note(incident,IssueNote(note='核实现场'),self.keys['调度员'])
            self.assertEqual('等待分配',issue()['status'])
        self.assertEqual(1,sum(e['action']=='资源已恢复' for e in incident_history(incident,self.keys['调度员'])['history']))
        report('D-01',DeviceReport(action='offline'),self.keys['东区配送员'])
        self.online()
        self.assertEqual(2,sum(e['action']=='资源已恢复' for e in incident_history(incident,self.keys['调度员'])['history']))

    def test_scanner_recovers_after_lock_and_promotes_due_order_without_reads(self):
        import asyncio
        import sqlite3
        from backend.fulfillment import app as service
        oid=self.place(scheduled=now()+120)
        with transaction() as db:
            db.execute('UPDATE orders SET scheduled=?',(now()-1,))
        async def exercise():
            attempts = 0
            real_connect=sqlite3.connect
            def flaky(*args,**kwargs):
                nonlocal attempts
                attempts+=1
                if attempts==2:
                    raise sqlite3.OperationalError('database is locked')
                return real_connect(*args,**kwargs)
            with patch.object(service,'SWEEP_SECONDS',0.02,create=True), patch('sqlite3.connect',side_effect=flaky):
                with self.assertLogs(service.__name__,level='WARNING'):
                    async with service.lifespan(service.app):
                        for _ in range(80):
                            await asyncio.sleep(0.01)
                            if attempts>=4:
                                break
                        self.assertGreaterEqual(attempts,4)
        asyncio.run(exercise())
        self.assertEqual(1,sum(e['action']=='预约进入接单队列' for e in history(oid,self.keys['调度员'])))

    def test_workspaces_page_history_and_do_not_scale_queries_with_closed_orders(self):
        import sqlite3
        import json
        from backend.fulfillment import app as service
        with transaction() as db:
            db.executemany("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,stage,created,changed)
                VALUES(?,'顾客甲',?,'rice','禾田厨房',2200,'海棠站','collected',?,?)""",
                [(f'Closed{i}',f'past-{i:04}',i,i) for i in range(1000)])
            db.executemany("""INSERT INTO incidents(kind,order_id,owner,status,opened,closed)
                VALUES('fleet',?,'调度员','已关闭',1,2)""",[(f'Closed{i}',) for i in range(1000)])
        oid=self.place()
        service.sweep()
        sql=[]
        connect=sqlite3.connect
        def traced(*args,**kw):
            db=connect(*args,**kw)
            db.set_trace_callback(sql.append)
            return db
        with patch('sqlite3.connect',side_effect=traced):
            view=self.view('调度员','dispatch')
        self.assertLess(len(sql),30)
        self.assertNotIn('BEGIN IMMEDIATE',sql)
        self.assertLess(len(json.dumps(view)),5000)
        self.assertEqual([oid],[o['id'] for o in view['orders']])
        self.assertNotIn('history',view['incidents'][0])
        past=workspace('dispatch',self.keys['调度员'],screen='tasks',phase='finished',page=2)
        self.assertEqual(1000,past['total'])
        self.assertEqual(10,len(past['orders']))
        self.assertEqual('Closed989',past['orders'][0]['id'])
        found=workspace('dispatch',self.keys['运维观察员'],screen='tasks',q='closed791')
        self.assertEqual('Closed791',found['orders'][0]['id'])
        self.assertEqual([],found['orders'][0]['actions'])
        issues=workspace('dispatch',self.keys['调度员'],screen='incidents',status='closed',page=2)
        self.assertEqual((1000,10),(issues['incident_total'],len(issues['incidents'])))
        self.assertEqual((10,2),(issues['page_size'],issues['incident_page']))
        self.assertEqual(0,workspace('partner',self.keys['南街店员'],phase='finished')['total'])
        self.assertEqual(0,workspace('customer',self.keys['顾客乙'],phase='finished')['total'])

    def test_customer_progress_and_receipt_are_scoped_and_only_show_public_events(self):
        from backend.fulfillment.app import progress
        oid = self.queued()
        a, b = self.keys['顾客甲'], self.keys['顾客乙']
        issue = self.view('调度员','dispatch')['incidents'][0]
        note(issue['id'], IssueNote(note='内部备注'), self.keys['调度员'])
        self.assertEqual(oid, workspace('customer',a,pending_key='client-0001')['receipt'])
        self.assertIsNone(workspace('customer',b,pending_key='client-0001')['receipt'])
        self.assertEqual([],workspace('customer',a,phase='finished')['orders'])
        for key,status in ((b,404),(self.keys['禾田店员'],403)):
            with self.assertRaises(HTTPException) as ex:
                progress(oid,key)
            self.assertEqual(status,ex.exception.status_code)
        view=progress(oid,a)
        self.assertEqual(self.order(oid),view['order'])
        self.assertEqual(['已下单','商家接单','备餐完成'],[m['label'] for m in view['milestones']])
        self.assertTrue(all(set(m)=={'label','at'} for m in view['milestones']))
        self.assertNotIn('内部备注',str(view))

    def test_additive_migration_preserves_preexisting_orders_across_restarts(self):
        from backend.fulfillment.store import initialize
        oid = self.place()
        before = self.order(oid)
        with transaction() as db:
            db.execute('ALTER TABLE orders DROP COLUMN pickup_reported')
            db.execute('ALTER TABLE orders DROP COLUMN manual_hold')
        initialize()
        initialize()
        self.assertEqual(before,self.order(oid))
        self.act('禾田店员',oid,'accept')
        self.assertEqual('preparing',self.order(oid)['stage'])
        self.act('禾田店员',oid,'ready')
        self.assertFalse(workspace('dispatch',self.keys['调度员'])['orders'][0]['manual_hold'])

    def test_local_entry_uses_workspace_project_and_explicit_overrides(self):
        from backend.fulfillment.local import project_path
        with patch.dict(os.environ):
            os.environ.pop('MOZI_WX_PROJECT',None)
            self.assertEqual(Path(__file__).resolve().parents[2]/'wechat-client',project_path())
            os.environ['MOZI_WX_PROJECT']=str(Path.cwd()/'alt')
            self.assertEqual(Path.cwd()/'alt',project_path())

    def test_late_telemetry_cannot_reenable_manually_disabled_device(self):
        self.online()
        who=self.keys['东区配送员']
        report('D-01',DeviceReport(action='offline'),who)
        for action in ('heartbeat','position'):
            with self.assertRaises(HTTPException) as ex:
                report('D-01',DeviceReport(action=action),who)
            self.assertEqual(409,ex.exception.status_code)
            device=self.view('东区配送员','partner')['devices'][0]
            self.assertFalse(device['online'])
            self.assertFalse(device['available'])
        report('D-01',DeviceReport(action='online'),who)
        report('D-01',DeviceReport(action='heartbeat'),who)
        self.assertTrue(self.view('东区配送员','partner')['devices'][0]['available'])

    def test_compact_snapshot_bounds_queues_preserving_totals_routes_and_partner_pages(self):
        stamp=now()
        with transaction() as db:
            db.executemany("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,stage,
                       priority,created,changed) VALUES(?,'顾客甲',?,'rice','禾田厨房',2200,?,?,?,?,?)""",
                       [(f'Q{i:04}',f'item-{i:04}','海棠站' if i%2 else '南门站',
                         'queued' if i<1000 else 'pending',2 if i==400 else 0,stamp+i,stamp) for i in range(1001)])
        sweep()
        ops=self.keys['调度员']
        first=workspace('dispatch',ops,compact=True)
        self.assertEqual((1001,1000,1002,1002),
                         (first['backlog'],first['queued_count'],first['open_count'],first['unhandled_count']))
        self.assertEqual(3,len(first['incidents']))
        self.assertEqual(['Q0400','Q0000','Q0001'],[o['id'] for o in first['orders']])
        self.assertEqual({'南门站':500,'海棠站':500},{r['station']:r['waiting'] for r in first['routes']})
        self.assertLess(len(str(first)),6000)
        merchant=self.keys['禾田店员']
        view=workspace('partner',merchant,screen='tasks',phase='current')
        self.assertEqual(('pending',1,1000),(view['tab'],view['total'],view['stage_counts']['queued']))
        q=workspace('partner',merchant,screen='tasks',phase='queued',page=2)
        self.assertEqual((1000,10,'Q0009'),(q['total'],len(q['orders']),q['orders'][0]['id']))
        self.assertEqual(0,workspace('partner',self.keys['南街店员'],screen='tasks',phase='queued')['total'])
        self.assertEqual([],workspace('partner',self.keys['南门站员'],screen='tasks',phase='queued')['orders'])
        self.assertEqual(10,len(workspace('dispatch',ops,screen='tasks',phase='queued')['orders']))
        self.online()
        change('Q0400',Change(action='assign',version=1,device='D-01'),ops)
        following=workspace('dispatch',ops,compact=True)
        self.assertEqual(999,following['queued_count'])
        self.assertEqual(4,len(following['orders']))
        self.assertTrue(any(o['device']=='D-01' and o['stage']=='assigned' for o in following['orders']))

    def test_customer_recovery_identifier_is_private_stable_and_different_per_account(self):
        key=self.keys['顾客甲']
        first=workspace('customer',key)['receipt_scope']
        other=self.view('顾客乙','customer')['receipt_scope']
        session='Bearer '+login(key)['session']
        self.assertTrue(first and first!=other)
        self.assertEqual(first,workspace('customer',session)['receipt_scope'])
        self.assertNotIn(first,key)
        self.assertNotIn('digest',self.view('顾客甲','customer'))
        self.assertNotIn('receipt_scope',self.view('调度员','dispatch'))

    def test_note_retry_is_idempotent_under_concurrent_requests_and_after_closure(self):
        oid=self.queued()
        actor=self.keys['调度员']
        issue=next(i['id'] for i in self.view('调度员','dispatch')['incidents'] if i['order_id']==oid)
        body=IssueNote(note='已核实站位',request_key='memo-unique01')
        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual([{'id':issue}]*3,list(pool.map(lambda _:note(issue,body,actor),range(3))))
        with self.assertRaises(HTTPException) as changed:
            note(issue,IssueNote(note='内容变更',request_key='memo-unique01'),actor)
        self.assertEqual(409,changed.exception.status_code)
        self.online()
        self.act('调度员',oid,'assign',device='D-01')
        self.assertEqual({'id':issue},note(issue,body,actor))
        events=incident_history(issue,actor)['history']
        self.assertEqual(1,sum(e['action']=='跟进异常' for e in events))

    def test_wechat_login_is_scoped_to_customer_and_reuses_only_verified_identity(self):
        from backend.fulfillment.app import WechatCode, wechat_login
        with patch('backend.fulfillment.app.exchange_code',side_effect=['user-a','user-b','user-a']):
            a,b,again=[wechat_login(WechatCode(code='temp-'+str(i))) for i in range(3)]
        self.assertEqual('customer',a['portal'])
        self.assertEqual({'session','name','portal'},set(a))
        self.assertNotEqual(a['session'],again['session'])
        self.assertEqual(a['name'],again['name'])
        self.assertNotEqual(a['name'],b['name'])
        auth='Bearer '+a['session']
        oid=purchase(Purchase(product='rice',station='海棠站',request_key='mobile-test'),auth)['id']
        self.assertEqual(oid,workspace('customer','Bearer '+again['session'])['orders'][0]['id'])
        self.assertEqual([],workspace('customer','Bearer '+b['session'])['orders'])
        with self.assertRaises(HTTPException):
            workspace('dispatch',auth)
        logout(auth)
        with self.assertRaises(HTTPException):
            workspace('customer',auth)

    def test_wechat_provider_validates_response_without_disclosing_session_secrets(self):
        from backend.fulfillment.wechat import exchange_code
        from backend.fulfillment.store import digest
        import json
        with patch.dict(os.environ,MOZI_WECHAT_APP_ID='',MOZI_WECHAT_APP_SECRET=''), \
             patch('backend.fulfillment.wechat.HTTPSConnection') as connect:
            with self.assertRaises(HTTPException) as missing:
                exchange_code('temporary')
            self.assertEqual(503,missing.exception.status_code)
            connect.assert_not_called()
            os.environ.update(MOZI_WECHAT_APP_ID='sample',MOZI_WECHAT_APP_SECRET='server-value')
            connection=connect.return_value
            response=connection.getresponse.return_value
            response.status=200
            response.read.return_value=json.dumps({'openid':'id-test','session_key':'session-test'})
            self.assertEqual(digest('wechat-v1:sample:id-test'),exchange_code('a&b'))
            self.assertIn('js_code=a%26b',connection.request.call_args.args[1])
            for payload,status in [({'errcode':40029},401),({'errcode':45011},429),
                                   ({'openid':'id-test'},502),({'errcode':-1,'errmsg':'server-value'},502)]:
                response.read.return_value=json.dumps(payload)
                with self.assertRaises(HTTPException) as ex:
                    exchange_code('temporary')
                self.assertEqual(status,ex.exception.status_code)
                self.assertNotIn('server-value',ex.exception.detail)
            connection.request.side_effect=TimeoutError('server-value')
            with self.assertRaises(HTTPException) as ex:
                exchange_code('temporary')
            self.assertEqual(502,ex.exception.status_code)
            self.assertNotIn('server-value',ex.exception.detail)


    def test_account_management_requires_valid_scopes_and_invalidates_sessions(self):
        from backend.fulfillment.accounts import provision, set_access
        with self.assertRaises(ValueError):
            provision('新店员','merchant','不存在的门店')
        key='Bearer '+provision('新店员','merchant','禾田厨房')
        oid=self.place()
        session='Bearer '+login(key)['session']
        self.assertEqual(oid,workspace('partner',session)['orders'][0]['id'])
        set_access('新店员','suspend')
        for token in (key,session):
            with self.assertRaises(HTTPException):
                workspace('partner',token)
        set_access('新店员','enable')
        self.assertEqual('partner',login(key)['portal'])
        with self.assertRaises(HTTPException):
            workspace('partner',session)
        with self.assertRaises(ValueError):
            set_access('顾客甲','assign','dispatch','')
        set_access('新店员','assign','merchant','南街面馆')
        self.assertEqual([],workspace('partner',key)['orders'])

    def test_tls_entry_rejects_missing_certificates_and_does_not_seed_accounts(self):
        from backend.fulfillment.secure import tls_options
        with patch.dict(os.environ,MOZI_HTTPS_CERT='',MOZI_HTTPS_KEY=''):
            with self.assertRaises(ValueError):
                tls_options()
        with patch.dict(os.environ,MOZI_HTTPS_CERT='not-here.pem',MOZI_HTTPS_KEY='not-here.key'):
            with self.assertRaises(ValueError):
                tls_options()
        self.assertEqual([],self.view('顾客甲','customer')['orders'])

    def test_customer_cancelled_order_archives_and_closes_alert_without_reopening(self):
        from backend.fulfillment.app import progress
        for scheduled in (None,now()+3600):
            oid=self.place(scheduled=scheduled)
            if not scheduled:
                with transaction() as db:
                    db.execute("UPDATE orders SET changed=changed-601 WHERE id=?",(oid,))
                sweep()
            self.assertIn('cancel',self.order(oid)['actions'])
            for who in ('顾客乙','禾田店员','调度员'):
                with self.assertRaises(HTTPException):
                    self.act(who,oid,'cancel')
            self.act('顾客甲',oid,'cancel')
            view=progress(oid,self.keys['顾客甲'])
            self.assertEqual('cancelled',view['order']['stage'])
            self.assertEqual('已取消订单',view['milestones'][-1]['label'])
            self.assertNotIn(oid,[o['id'] for o in self.view('调度员','dispatch')['orders']])
            self.assertNotIn(oid,[i['order_id'] for i in self.view('调度员','dispatch')['incidents']])
            with self.assertRaises(HTTPException):
                self.act('禾田店员',oid,'accept')
        for who,portal in [('顾客甲','customer'),('禾田店员','partner'),('调度员','dispatch')]:
            archived=workspace(portal,self.keys[who],screen='tasks',phase='finished')
            self.assertEqual(2,archived['total'])
            self.assertEqual(2,len(archived['orders']))

    def test_accept_and_cancel_compete_for_one_order_version(self):
        oid=self.place()
        def act_once(pair):
            who,operation=pair
            try:
                change(oid,Change(action=operation,version=1),self.keys[who])
                return 200
            except HTTPException as exc:
                return exc.status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(act_once,[('禾田店员','accept'),('顾客甲','cancel')]))
        self.assertCountEqual([200,409],results)
        self.assertEqual(2,self.order(oid)['version'])
        self.assertNotIn('cancel',self.order(oid)['actions'])
        self.assertIn(self.order(oid)['stage'],('cancelled','preparing'))

    def test_after_sales_case_is_not_auto_closed_and_keeps_internal_notes_private(self):
        from backend.fulfillment.app import Support, Reply, open_support, answer_support, progress
        oid=self.place()
        a,b,dispatch=self.keys['顾客甲'],self.keys['顾客乙'],self.keys['调度员']
        body=Support(kind='refund',message='商家接单后希望取消',request_key='support-0001')
        with self.assertRaises(HTTPException):
            open_support(oid,body,a)
        self.act('禾田店员',oid,'accept')
        with self.assertRaises(HTTPException):
            open_support(oid,body,b)
        first=open_support(oid,body,a)
        self.assertEqual(first,open_support(oid,body,a))
        with self.assertRaises(HTTPException):
            open_support(oid,body.model_copy(update={'request_key':'another-0002'}),a)
        issue=first['id']
        note(issue,IssueNote(note='仅供内部跟进'),dispatch)
        self.act('禾田店员',oid,'ready')
        sweep()
        case=progress(oid,a)['support'][0]
        self.assertIsNone(case['closed'])
        self.assertNotIn('仅供内部跟进',str(case))
        self.assertEqual('refund',case['kind'])
        for user in (a,b,self.keys['禾田店员'],self.keys['运维观察员']):
            with self.assertRaises(HTTPException):
                answer_support(issue,Reply(reply='未授权答复'),user)
        reply=Reply(reply='已核实并转交商家继续处理')
        self.assertEqual(answer_support(issue,reply,dispatch),answer_support(issue,reply,dispatch))
        with self.assertRaises(HTTPException):
            answer_support(issue,Reply(reply='尝试覆盖答复'),dispatch)
        self.assertEqual(first,open_support(oid,body,a))
        view=progress(oid,a)
        self.assertEqual(reply.reply,view['support'][0]['reply'])
        self.assertIsNotNone(view['support'][0]['closed'])
        self.assertEqual('queued',view['order']['stage'])
        self.assertNotIn('仅供内部跟进',str(view))
        self.assertEqual(1,sum(e['action']=='答复顾客' for e in incident_history(issue,dispatch)['history']))

    def test_three_dimensional_route_example_is_read_only_and_separate_from_live_coordinates(self):
        from backend.fulfillment.app import route_example
        example=route_example(self.keys['运维观察员'])
        self.assertEqual(2,len(example['flights']))
        self.assertEqual(4,len(example['sites']))
        for flight in example['flights']:
            self.assertTrue(flight['path'])
            self.assertNotIn('order_id',flight)
        with self.assertRaises(HTTPException):
            route_example(self.keys['东区配送员'])
        live=workspace('dispatch',self.keys['调度员'],compact=True)
        self.assertEqual(([],{}),(live['orders'],live['tracks']))

    def test_existing_reports_survive_repeatable_altitude_migration(self):
        from backend.fulfillment.store import initialize
        from backend.fulfillment.app import positions
        oid=self.queued()
        self.online()
        self.act('调度员',oid,'assign',device='D-01')
        with transaction() as db:
            # Recreate the previous schema in this test's isolated temporary DB.
            db.execute('DROP TABLE position_reports')
            db.execute("""CREATE TABLE position_reports (
                id INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
                device TEXT NOT NULL REFERENCES devices(id), latitude REAL NOT NULL,
                longitude REAL NOT NULL, at INTEGER NOT NULL)""")
            db.execute("INSERT INTO position_reports VALUES(1,?,'D-01',22.54,114.06,?)",(oid,now()))
        initialize()
        report('D-01',DeviceReport(action='position',order_id=oid,latitude=22.55,longitude=114.07,altitude_m=42),
               self.keys['东区配送员'])
        initialize()
        path=positions(oid,self.keys['调度员'])
        self.assertEqual([(114.06,None),(114.07,42)],[(p['longitude'],p['altitude_m']) for p in path])

    def test_altitude_follows_reported_position_in_dispatch_only_and_never_carries_forward(self):
        from backend.fulfillment.app import positions,progress
        from pydantic import ValidationError
        a,b=self.queued(),self.queued()
        self.telemetry()
        self.confirm_fleet(self.fleet_plan())
        carrier=self.keys['东区配送员']
        for value in (-1,True,'42',float('inf'),float('nan')):
            with self.assertRaises(ValidationError):
                DeviceReport(action='position',altitude_m=value)
        for action in ('heartbeat','position'):
            with self.assertRaises(HTTPException):
                report('D-01',DeviceReport(action=action,order_id=a,altitude_m=30),carrier)
        def send(height):
            report('D-01',DeviceReport(action='position',order_id=a,latitude=22.54,longitude=114.06,
                                        altitude_m=height),carrier)
        send(0)
        self.telemetry(order_id=b,altitude_m=62.5)
        send(None)
        for who in ('调度员','运维观察员'):
            view=workspace('dispatch',self.keys[who],compact=True)
            for oid in (a,b):
                for path in (positions(oid,self.keys[who]),view['tracks'][oid]):
                    self.assertEqual([0,62.5,None],[p['altitude_m'] for p in path])
        self.assertNotIn('altitude_m',str(progress(a,self.keys['顾客甲'])))
        with self.assertRaises(HTTPException):
            positions(a,carrier)

    def test_position_history_is_scoped_to_current_task_and_requires_both_coordinates(self):
        from backend.fulfillment.app import positions
        carrier=self.keys['东区配送员']
        dispatch=self.keys['调度员']
        self.online()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('东区配送员',oid,'load')
        with self.assertRaises(HTTPException):
            report('D-01',DeviceReport(action='position',latitude=22.1),carrier)
        with self.assertRaises(HTTPException):
            report('D-01',DeviceReport(action='heartbeat',latitude=22.1,longitude=114.2),carrier)
        self.assertEqual([],positions(oid,dispatch))
        for step in range(2):
            report('D-01',DeviceReport(action='position',order_id=oid,latitude=22.1,longitude=114.2+step*0.01),carrier)
        report('D-01',DeviceReport(action='position'),carrier)
        self.assertEqual([114.2,114.2+0.01],[p['longitude'] for p in positions(oid,dispatch)])
        for who in ('顾客甲','东区配送员','禾田店员'):
            with self.assertRaises(HTTPException):
                positions(oid,self.keys[who])
        self.act('东区配送员',oid,'arrive')
        self.act('海棠站员',oid,'handover')
        new=self.queued()
        self.act('调度员',new,'assign',device='D-01')
        with self.assertRaises(HTTPException):
            report('D-01',DeviceReport(action='position',order_id=oid,latitude=22.1,longitude=114.2),carrier)
        self.assertEqual([],positions(new,dispatch))

    def test_geographic_sites_are_explicit_and_bad_config_never_silently_places_examples(self):
        def geo():
            return workspace('dispatch',self.keys['调度员'],compact=True)['geography']
        with patch.dict(os.environ,MOZI_DISPATCH_MAP=''):
            self.assertTrue(geo()['demo'])
            self.assertEqual(4,len(geo()['sites']))
        path=Path(os.environ['MOZI_FULFILLMENT_DB']).with_suffix('.json')
        with patch.dict(os.environ,MOZI_DISPATCH_MAP=str(path)):
            self.assertEqual([],geo()['sites'])
            path.write_text('{"stores":{"禾田厨房":[114,22],"未登记":[110,23]},"tiles":"off"}',encoding='utf8')
            result=geo()
            self.assertFalse(result['demo'])
            self.assertEqual([dict(field='store',name='禾田厨房',latitude=22,longitude=114)],result['sites'])
            self.assertIsNone(result['tiles'])
            def replay_tiles():
                return workspace('dispatch',self.keys['运维观察员'],screen='resources',compact=True)['map_tiles']
            self.assertIsNone(replay_tiles())
            path.write_text('{"tiles":{"url":"https://tiles.example.org/{z}/{x}/{y}.png","credit":"Area"}}',encoding='utf8')
            self.assertEqual({'url':'https://tiles.example.org/{z}/{x}/{y}.png','credit':'Area'},replay_tiles())
            for bad in ['{"stations":{"海棠站":[22,114]}}','{"stores":{"禾田厨房":[1,NaN]}}',
                        '{"tiles":{"url":"javascript:test","credit":"x"}}','[]']:
                path.write_text(bad,encoding='utf8')
                invalid=geo()
                self.assertTrue(invalid['invalid'])
                self.assertFalse(invalid['demo'])
                self.assertEqual([],invalid['sites'])
                self.assertIsNone(invalid['tiles'])

    def test_live_overview_keeps_only_current_assignment_coordinate_samples(self):
        self.online()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        def snapshot():
            return workspace('dispatch',self.keys['运维观察员'],compact=True)
        def point(i):
            report('D-01',DeviceReport(action='position',order_id=oid,longitude=114+i/1000,latitude=22.54),
                   self.keys['东区配送员'])
        self.assertEqual({},snapshot()['tracks'])
        for i in range(34):
            point(i)
        report('D-01',DeviceReport(action='position'),self.keys['东区配送员'])
        samples=snapshot()['tracks'][oid]
        self.assertEqual(32,len(samples))
        self.assertEqual([114.002,114.033],[samples[0]['longitude'],samples[-1]['longitude']])
        self.assertEqual('D-01',samples[-1]['device'])
        for who,portal in [('顾客甲','customer'),('东区配送员','partner')]:
            view=workspace(portal,self.keys[who],compact=True)
            self.assertTrue({'tracks','geography','daily'}.isdisjoint(view))
        report('D-02',DeviceReport(action='online'),self.keys['西区配送员'])
        for device in ('D-02','D-01'):
            self.act('调度员',oid,'assign',device=device)
            self.assertEqual({},snapshot()['tracks'])
        point(37)
        new_samples=snapshot()['tracks'][oid]
        self.assertEqual(1,len(new_samples))
        self.assertNotEqual(samples[-1]['leg'],new_samples[0]['leg'])
        self.act('东区配送员',oid,'load')
        self.act('东区配送员',oid,'arrive')
        self.act('海棠站员',oid,'handover')
        self.assertEqual({},snapshot()['tracks'])

    def test_hourly_series_uses_beijing_midnight_and_does_not_mix_creation_with_pickup(self):
        midnight=1767196800  # 2026-01-01 00:00 in Beijing
        before,a,b,c,after=[self.place() for _ in range(5)]
        with transaction() as db:
            db.executemany("UPDATE orders SET created=?,changed=?,stage=? WHERE id=?",[
                (midnight-90,midnight,'collected',before),
                (midnight,midnight+3600,'collected',a),
                (midnight+1,midnight+100,'cancelled',b),
                (midnight+3670,midnight+3670,'pending',c),
                (midnight+3999,midnight+3999,'collected',after)])
        with patch('backend.fulfillment.app.now',return_value=midnight+3900):
            stats=workspace('dispatch',self.keys['调度员'],compact=True)['daily']
        self.assertEqual([2,1],stats['placed_by_hour'])
        self.assertEqual([1,1],stats['picked_by_hour'])
        self.assertEqual((2,1),(stats['collected'],stats['cancelled']))

    def test_daily_summary_counts_actual_handoffs_and_open_cases(self):
        from backend.fulfillment.app import Support, open_support
        a=self.keys['顾客甲']
        self.online()
        oid=self.queued()
        self.act('调度员',oid,'assign',device='D-01')
        self.act('东区配送员',oid,'load')
        self.act('东区配送员',oid,'arrive')
        self.act('海棠站员',oid,'handover')
        self.act('海棠站员',oid,'verify_pickup',pickup_code=self.order(oid)['pickup_code'])
        cancelled=self.place()
        self.act('顾客甲',cancelled,'cancel')
        open_support(oid,Support(kind='complaint',message='包装破损',request_key='case-0100'),a)
        with transaction() as db:
            stamp=now()
            db.execute("UPDATE events SET at=? WHERE action='配送方接货'",(stamp-120,))
            db.execute("UPDATE events SET at=? WHERE action='配送到站'",(stamp,))
        ops=self.keys['调度员']
        stats=workspace('dispatch',ops,compact=True)['daily']
        self.assertEqual((1,1,120,1),(stats['collected'],stats['cancelled'],stats['delivery_seconds'],stats['support_open']))
        self.assertEqual(1,workspace('dispatch',ops,screen='incidents',status='support')['incident_total'])
        with transaction() as db:
            db.execute("UPDATE orders SET changed=changed-86401")
            db.execute("UPDATE events SET at=at-86401")
        next_day=workspace('dispatch',ops,compact=True)['daily']
        self.assertEqual((0,0,None,1),(next_day['collected'],next_day['cancelled'],next_day['delivery_seconds'],next_day['support_open']))
