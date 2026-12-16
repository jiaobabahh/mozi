"""Run with uvicorn backend.fulfillment.app:app --port 18081."""
import asyncio
import logging
import secrets
import sqlite3
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from .store import digest, initialize, log, now, transaction
from .workflow import (ISSUES, ROLES, SUPPORT_KINDS, actions, device_issue, find_order,
                       companions, manually_offline, project_orders, require, resources)
from .views import daily_view, describe_issue, dispatch_overview, incident_select, incident_view, order_view
from .wechat import credentials, exchange_code
from .geography import geography
from .routing import GOALS, RESERVE, energy_budget, km, remaining_range, route
from .charging import charge_sites, change_charge, confirm_charge, energy_snapshot
from .batch import batch_plan
from .coordination import coordination,peak_example
from .operations import operations
from .trial import peak_report, incident_exercise, fleet_exercise, route_exercise
from .simulation import compare_strategies
from .advisor import advisor, review, review_report
from .fleet import fleet_plan, apply_wave
from .dispatching import (MODE_NAMES, Planner, assign, attach_forecasts, begin_leg, latest_fix,
                          policy, reconcile, selection, sync_alerts)

WEB = Path(__file__).with_name('web')
SWEEP_SECONDS = 5
logger = logging.getLogger(__name__)

def sweep():
    with transaction() as db:
        reconcile(db)

@asynccontextmanager
async def lifespan(app):
    initialize()
    app.state.scanner = {'last_success':None, 'failures':0}
    async def watch():
        failures = 0
        while True:
            try:
                await asyncio.to_thread(sweep)
                failures = 0
                app.state.scanner = {'last_success':now(), 'failures':0}
            except sqlite3.Error:
                failures += 1
                app.state.scanner = {**app.state.scanner, 'failures':failures}
                logger.exception('订单定时检查失败，已连续失败 %s 次',failures)
            await asyncio.sleep(min(30,SWEEP_SECONDS * 2**min(max(failures-1,0),3)))
    task = asyncio.create_task(watch())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

app = FastAPI(title='MOZI 配送履约', lifespan=lifespan)
app.mount('/assets',StaticFiles(directory=WEB),name='assets')

@app.get('/')
def login_page():
    return FileResponse(WEB/'login.html')

@app.get('/partner')
def partner():
    return FileResponse(WEB/'partner.html')

@app.get('/dispatch')
def dispatch():
    return FileResponse(WEB/'dispatch.html')

def identify(db, auth, roles=None, *, access_code_only=False):
    scheme, _, key = auth.partition(' ')
    require(scheme=='Bearer' and key,'请使用有效的账号访问码',401)
    if key.startswith('ws.'):
        require(not access_code_only,'请输入账号访问码',401)
        row = db.execute("""SELECT a.name,a.role,a.scope,a.digest FROM web_sessions w
            JOIN actors a ON a.digest=w.actor_digest WHERE w.digest=? AND w.expires>?
            AND NOT EXISTS (SELECT 1 FROM suspended_actors WHERE actor=a.name)""",
            (digest(key),now())).fetchone()
    else:
        row = db.execute("""SELECT name,role,scope,digest FROM actors WHERE digest=?
                          AND NOT EXISTS (SELECT 1 FROM suspended_actors WHERE actor=actors.name)""",(digest(key),)).fetchone()
    require(row is not None,'访问码无效或会话已过期，请重新登录',401)
    require(roles is None or row['role'] in roles,'此账号没有该入口的权限',403)
    return row

PORTALS = {'customer':('customer',),'partner':('merchant','station','carrier'),'dispatch':('dispatch','observer')}

def destination(actor):
    portal = next(name for name,roles in PORTALS.items() if actor['role'] in roles)
    return {'portal':portal, 'name':actor['name']}

def issue_session(db, actor):
    session = 'ws.'+secrets.token_urlsafe(32)
    db.execute('DELETE FROM web_sessions WHERE expires<=?',(now(),))
    db.execute('INSERT INTO web_sessions VALUES(?,?,?)',(digest(session),actor['digest'],now()+8*3600))
    return dict(destination(actor),session=session)

@app.post('/api/session')
def login(authorization: str=Header(default='')):
    with transaction() as db:
        actor = identify(db,authorization,access_code_only=True)
        return issue_session(db,actor)

@app.get('/api/session')
def current_session(authorization: str=Header(default='')):
    with transaction(write=False) as db:
        return destination(identify(db,authorization))

@app.delete('/api/session',status_code=204)
def logout(authorization: str=Header(default='')):
    with transaction() as db:
        scheme, _, key = authorization.partition(' ')
        if scheme=='Bearer':
            db.execute('DELETE FROM web_sessions WHERE digest=?',(digest(key),))

class Body(BaseModel):
    model_config = ConfigDict(extra='forbid')

class WechatCode(Body):
    code: str = Field(min_length=1,max_length=256)

@app.post('/api/session/wechat')
def wechat_login(body: WechatCode):
    subject = exchange_code(body.code)  # Never hold a SQLite write lock during the network call.
    with transaction() as db:
        binding=db.execute('SELECT actor FROM wechat_identities WHERE subject=?',(subject,)).fetchone()
        if binding:
            name=binding['actor']
        else:
            name='微信顾客'+uuid4().hex[:12]
            db.execute("INSERT INTO actors(name,role,scope,digest) VALUES(?,'customer','',?)",
                       (name,digest(secrets.token_urlsafe(32))))
            db.execute('INSERT INTO wechat_identities VALUES(?,?)',(subject,name))
        actor=db.execute("""SELECT name,role,digest FROM actors WHERE name=? AND role='customer'
                          AND NOT EXISTS (SELECT 1 FROM suspended_actors WHERE actor=actors.name)""",(name,)).fetchone()
        require(actor,'该顾客账号暂不可用',403)
        return issue_session(db,actor)

@app.get('/api/health')
def health():
    with transaction(write=False) as db:
        db.execute('SELECT 1 FROM actors LIMIT 1')
    return {'ok':True,'wechat_configured':all(credentials())}

class Purchase(Body):
    product: str
    station: str
    request_key: str = Field(min_length=8,max_length=100)
    scheduled: int | None = None

class Companion(Body):
    id: str = Field(min_length=1,max_length=64)
    version: int = Field(ge=1,strict=True)

class Change(Body):
    companion: Companion | None = None
    version: int = Field(ge=1)
    policy_version: int | None = Field(default=None,ge=1)
    recommended: bool = Field(default=False,strict=True)
    action: Literal['cancel','accept','reject','ready','assign','priority','takeover','resume','load','record_load','arrive',
                    'handover','collect','undo_collect','verify_pickup','resolve_pickup']
    pickup_code: str = Field(default='', max_length=16)
    device: str = ''
    reason: str = Field(default='',max_length=200)
    priority: int = Field(default=0,ge=0,le=2)

class PolicyChange(Body):
    mode: Literal['manual','recommend','auto']
    version: int = Field(ge=1,strict=True)

class RouteChoice(Body):
    version: int = Field(ge=1,strict=True)
    goal: Literal['time','distance','energy']
    closed: Literal['','direct','express','eco']=''

class BatchCommit(Body):
    token: str = Field(pattern='^[a-f0-9]{64}$')

class FleetCommit(BatchCommit):
    objective: Literal['economy','speed']

class Review(Body):
    issue: int = Field(ge=1,strict=True)
    token: str = Field(pattern='^[a-f0-9]{64}$')
    decision: Literal['approve','decline']
    reason: str = Field(max_length=240)

class Simulation(Body):
    waves: list[StrictInt] = Field(min_length=4,max_length=4)
    devices: int = Field(ge=1,le=12,strict=True)
    slots: int = Field(ge=1,le=8,strict=True)

    @field_validator('waves')
    @classmethod
    def demand(cls,values):
        if min(values)<0 or not 1<=sum(values)<=80:
            raise ValueError('四个时段订单量须非负，合计 1 至 80 单')
        return values

class ChargeChange(Body):
    action: Literal['enqueue','cancel','capacity']
    version: int = Field(ge=1,strict=True)
    device: str = ''
    station: str = ''
    slots: int | None = Field(default=None,ge=1,le=8,strict=True)

class DeviceReport(Body):
    action: Literal['online','offline','position','heartbeat','telemetry']
    battery: int | None = Field(default=None,ge=0,le=100,strict=True)
    max_payload_g: int | None = Field(default=None,ge=1,le=100000,strict=True)
    charging: bool | None = Field(default=None,strict=True)
    order_id: str | None = Field(default=None,max_length=64)
    latitude: float | None = Field(default=None,ge=-90,le=90,strict=True,allow_inf_nan=False)
    longitude: float | None = Field(default=None,ge=-180,le=180,strict=True,allow_inf_nan=False)
    altitude_m: float | None = Field(default=None,ge=0,strict=True,allow_inf_nan=False)

class IssueNote(Body):
    note: str = Field(min_length=1,max_length=300)
    request_key: str | None = Field(default=None,min_length=8,max_length=100)

class Support(Body):
    kind: Literal['complaint','refund']
    message: str = Field(min_length=1,max_length=300)
    request_key: str = Field(min_length=8,max_length=100)

class Reply(Body):
    reply: str = Field(min_length=1,max_length=300)

@app.middleware('http')
async def no_cache(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control']='no-store'
    else:
        response.headers['Cache-Control']='no-cache'
    return response

@app.get('/api/workspace/{portal}')
def workspace(portal: Literal['customer','partner','dispatch'], authorization: str=Header(default=''),
              screen: Literal['overview','tasks','resources','incidents','coordination','operations','advisor','fleet']='overview',
              phase: Literal['all','current','finished','active','backlog','queued','ready','pending','preparing',
                             'out','reserved','arrived','incoming']='all',
              status: Literal['open','closed','all','support','待处理','处理中','等待分配']='open',
              page: int=1, q: str='', oid: str='', store: str='', station: str='', pending_key: str='',
              compact: bool=False,scenario: Literal['live','peak']='live',
              level: Literal['','紧急','重要','一般','提示']='',days: int=7,focus: int=0,archive: bool=False,
              objective: Literal['economy','speed']='economy'):
    require(page>=1,'页码必须为正数',422)
    simulation_screen=screen in ('coordination','operations','advisor','fleet')
    require((not simulation_screen or portal=='dispatch') and
            (scenario=='live' or simulation_screen),'此视图仅适用于调度台',422)
    with transaction(write=False) as db:
        actor=identify(db,authorization,PORTALS[portal])
        stamp=now()
        planner=None
        if screen=='fleet':
            data=fleet_exercise(stamp,objective) if scenario=='peak' else fleet_plan(db,actor,stamp,objective)
            return dict(screen=screen,as_of=stamp,name=actor['name'],role=actor['role'],role_label=ROLES[actor['role']],
                        policy=policy(db),scanner=getattr(app.state,'scanner',None),fleet=data,
                        open_count=db.execute('SELECT count(*) FROM incidents WHERE closed IS NULL').fetchone()[0])
        if screen=='advisor':
            require(not (archive and scenario=='peak'),'演练不产生业务复盘记录',422)
            if scenario=='peak':
                data=incident_exercise(stamp,focus)
            elif archive:
                data=dict(scenario='live',report=review_report(db,stamp,page))
            else:
                data=advisor(db,actor,stamp,page,focus)
            return dict(screen=screen,as_of=stamp,name=actor['name'],role=actor['role'],role_label=ROLES[actor['role']],
                        policy=policy(db),scanner=getattr(app.state,'scanner',None),advisor=data,
                        open_count=db.execute('SELECT count(*) FROM incidents WHERE closed IS NULL').fetchone()[0])
        if screen=='operations':
            require(days in (1,7,30),'请选择今天、近 7 天或近 30 天',422)
            data=(peak_report(stamp,days,station,page) if scenario=='peak' else operations(db,stamp,days,station,page))
            return dict(screen=screen,as_of=stamp,name=actor['name'],role=actor['role'],role_label=ROLES[actor['role']],
                        policy=policy(db),scanner=getattr(app.state,'scanner',None),operations=data,
                        map_tiles=data['tiles'],open_count=db.execute('SELECT count(*) FROM incidents WHERE closed IS NULL').fetchone()[0])
        if portal=='dispatch' and screen=='overview' and compact:
            view=dispatch_overview(db,actor)
            view['daily']=daily_view(db,stamp)
        else:
            view=order_view(db,actor,portal,screen,phase,page,q.strip(),oid,store,station)
        view.update(name=actor['name'],role=actor['role'],role_label=ROLES[actor['role']],as_of=stamp)
        if portal=='customer':
            # Stable across sessions. No account name or credential in a local storage key.
            view['receipt_scope']=digest('mozi-receipts-v1:'+actor['digest'])[:24]
            view.update(products=[dict(row) for row in db.execute('SELECT * FROM products ORDER BY id')],
                        stations=[s['id'] for s in db.execute('SELECT id FROM stations ORDER BY id')])
            if pending_key:
                receipt=db.execute('SELECT id FROM orders WHERE customer=? AND request_key=?',
                                   (actor['name'],pending_key)).fetchone()
                view['receipt']=receipt['id'] if receipt else None
        if actor['role']=='carrier':
            devices,_=resources(db,stamp)
            view['devices']=[d for d in devices if d['carrier']==actor['scope']]
        if portal=='dispatch':
            devices,stations=resources(db,stamp)
            view.update(incident_view(db,screen,status,page,q.strip(),compact,level))
            view.update(devices=devices,stations=stations,screen=screen,policy=policy(db),
                        scanner=getattr(app.state,'scanner',None))
            if view['policy']['mode']=='auto' and (compact or screen=='tasks'):
                waiting=[o for o in view['orders'] if o['stage']=='queued' and not o['manual_hold']]
                if waiting:
                    planner=Planner(db,stamp,(devices,stations))
                    for order in waiting:
                        order['dispatch_note']=planner.waiting_reason(order)
            if screen!='overview':
                view['map_tiles']=geography([],[])['tiles']
            if screen=='resources':
                view['energy']=energy_snapshot(db,stamp)
                for device in devices:
                    device['range_km']=remaining_range(device)
            if screen=='coordination':
                if scenario=='peak':
                    view['batch']=peak_example(stamp)
                else:
                    planner=Planner(db,stamp,(devices,stations))
                    view['batch']=coordination(db,planner,stamp)
                if actor['role']!='dispatch':
                    view['batch']['token']=None
            if screen=='overview':
                view['stores']=[row['store'] for row in db.execute('SELECT DISTINCT store FROM products ORDER BY store')]
                if compact:
                    view['geography']=geography(view['stores'],stations)
                    charging={s['id']:s for s in charge_sites(db)}
                    for site in view['geography']['sites']:
                        if site['field']=='station' and site['name'] in charging:
                            site['charging']=charging[site['name']]
                if not compact:
                    view['backlog']=sum(o['stage'] in ('pending','preparing','queued') for o in view['orders'])
        attach_forecasts(db,view['orders'],actor['role'],stamp,planner)
        return view

@app.get('/api/incidents/{issue}/history')
def incident_history(issue: int, authorization: str=Header(default='')):
    with transaction(write=False) as db:
        identify(db,authorization,PORTALS['dispatch'])
        row=db.execute(incident_select()+'FROM incidents WHERE id=?',(issue,)).fetchone()
        require(row,'找不到该异常',404)
        events=db.execute("""SELECT actor,action,detail,at FROM events WHERE issue=? OR
                          id IN (SELECT review FROM advisor_signals WHERE issue=?) ORDER BY id""",(issue,issue))
        return dict(describe_issue(row),history=[dict(e) for e in events])

@app.post('/api/orders')
def purchase(body: Purchase, authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('customer',))
        existing=db.execute('SELECT * FROM orders WHERE customer=? AND request_key=?',
                            (actor['name'],body.request_key)).fetchone()
        if existing:
            require((existing['product'],existing['station'],existing['scheduled'])==
                    (body.product,body.station,body.scheduled),'重复请求的订单内容发生变化')
            return {'id':existing['id']}
        item=db.execute('SELECT * FROM products WHERE id=?',(body.product,)).fetchone()
        require(item and db.execute('SELECT 1 FROM stations WHERE id=?',(body.station,)).fetchone(),
                '请选择有效餐品和取餐站',422)
        stamp=now()
        require(body.scheduled is None or body.scheduled>stamp,'预约时间须晚于当前时间',422)
        oid='M'+uuid4().hex[:16].upper()
        db.execute("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,scheduled,
                   stage,created,changed) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                   (oid,actor['name'],body.request_key,item['id'],item['store'],item['price'],body.station,
                    body.scheduled,'reserved' if body.scheduled else 'pending',stamp,stamp))
        log(db,actor['name'],'预约下单' if body.scheduled else '客户下单',order=oid)
        return {'id':oid}

@app.post('/api/dispatch/policy')
def set_policy(body: PolicyChange, authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('dispatch',))
        current=policy(db)
        require(current['version']==body.version,'派单模式已更新，请刷新')
        if body.mode!=current['mode']:
            db.execute('UPDATE dispatch_policy SET mode=?,version=version+1 WHERE id=1',(body.mode,))
            log(db,actor['name'],'派单模式',MODE_NAMES[current['mode']]+' → '+MODE_NAMES[body.mode])
            reconcile(db,actor['name'])
        return policy(db)

@app.get('/api/dispatch/decisions')
def decisions(authorization: str=Header(default='')):
    with transaction(write=False) as db:
        identify(db,authorization,PORTALS['dispatch'])
        return [dict(r) for r in db.execute("""SELECT order_id,actor,action,detail,at FROM events
                WHERE action IN ('派单模式','分配任务','重新分配','人工接管','恢复调度',
                    '调整模拟航线','预约充电','充电达标','取消充电预约','调整充电位','批准处置','驳回建议','全局调度')
                ORDER BY id DESC LIMIT 30""")]

@app.post('/api/dispatch/review')
def review_advice(body: Review,authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('dispatch',))
        return review(db,actor,body,now())

@app.post('/api/dispatch/simulation')
def simulate(body: Simulation,authorization: str=Header(default='')):
    with transaction(write=False) as db:
        identify(db,authorization,PORTALS['dispatch'])
    return compare_strategies(body.waves,body.devices,body.slots)

@app.post('/api/dispatch/fleet')
def commit_fleet(body: FleetCommit,authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('dispatch',))
        return apply_wave(db,actor,body,now())

@app.post('/api/dispatch/batch')
def commit_batch(body: BatchCommit,authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('dispatch',))
        stamp=now()
        planner=Planner(db,stamp)
        require(planner.policy['mode']=='recommend','请在智能推荐模式下确认方案')
        plan,pairs=batch_plan(db,planner,stamp)
        require(plan['token'] and secrets.compare_digest(plan['token'],body.token),
                '批量方案已变化，请重新核对订单、设备和站位')
        for order,item in pairs:
            assign(db,order,item,actor['name'],f'批量确认 {len(pairs)} 单',stamp)
        reconcile(db,actor['name'])
        return dict(count=len(pairs))

@app.post('/api/dispatch/charging')
def manage_charge(body: ChargeChange,authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('dispatch',))
        stamp=now()
        result=change_charge(db,actor['name'],body,Planner(db,stamp),stamp)
        reconcile(db,actor['name'])
        return result

@app.get('/api/dispatch/route-example')
def route_example(authorization: str=Header(default='')):
    with transaction(write=False) as db:
        identify(db,authorization,PORTALS['dispatch'])
    return route_exercise()

@app.get('/api/dispatch/preview')
def preview_route(store: str='',station: str='',closed: Literal['','direct','express','eco']='',oid: str='',
                  authorization: str=Header(default='')):
    with transaction(write=False) as db:
        actor=identify(db,authorization,PORTALS['dispatch'])
        planner=Planner(db,now())
        fix=None
        weight=500
        if oid:
            order=find_order(db,actor,oid)
            require(order['stage'] in ('queued','assigned','transit'),'当前订单已结束航线规划')
            store,station=order['store'],order['station']
            weight=planner.payload(order)
            if order['stage']=='transit':
                fix=latest_fix(db,order,planner.settings.get(oid,{}))
        start=fix or planner.points.get(('store',store))
        end=planner.points.get(('station',station))
        options=[route(start,end,weight,g,closed,True) for g in GOALS]
        require(all(options),'需要已配置的本地配送点，且两点距离不超过 10 km')
        if oid and order['device']:
            device=planner.fleet[order['device']]
            if device['online'] and device['telemetry_fresh']:
                pickup=km(device,start) if order['stage']=='assigned' else 0
                for opt in options:
                    opt['energy']=energy_budget(device,opt,pickup)
        return dict(simulation=True,alternatives=options,closed=closed,weight_g=weight,reserve=RESERVE,
                    version=order['version'] if oid else None,
                    from_fix=bool(fix),fix_at=fix['at'] if fix else None)

@app.post('/api/orders/{oid}/route')
def choose_route(oid: str,body: RouteChoice,authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('dispatch',))
        order=find_order(db,actor,oid)
        require(order['version']==body.version and order['stage'] in ('queued','assigned','transit'),
                '订单已更新，请重新预览')
        require(oid not in companions(db),'合送期间不允许单独调整航线')
        planner=Planner(db,now())
        fix=latest_fix(db,order,planner.settings.get(oid,{})) if order['stage']=='transit' else None
        require(planner.planned(order,fix),'当前点位无法生成模拟航线')
        db.execute("""INSERT INTO order_routes(order_id,goal,closed) VALUES(?,?,?)
                    ON CONFLICT(order_id) DO UPDATE SET goal=excluded.goal,closed=excluded.closed""",
                   (oid,body.goal,body.closed))
        db.execute('UPDATE orders SET version=version+1 WHERE id=?',(oid,))
        label={'time':'最快','distance':'最短','energy':'节能'}[body.goal]
        closure={'':'全部开放','direct':'直连关闭','eco':'经济线关闭','express':'快线关闭'}[body.closed]
        log(db,actor['name'],'调整模拟航线',label+' · '+closure,oid)
        reconcile(db,actor['name'])
        return {'id':oid}

@app.get('/api/orders/{oid}/candidates')
def candidates(oid: str, authorization: str=Header(default='')):
    with transaction(write=False) as db:
        actor=identify(db,authorization,PORTALS['dispatch'])
        order=find_order(db,actor,oid)
        require(order['stage'] in ('queued','assigned'),'订单不在待派或待接货阶段')
        return Planner(db,now()).compare(order)

@app.post('/api/orders/{oid}/actions')
def change(oid: str, body: Change, authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization)
        sync_alerts(db)
        order=find_order(db,actor,oid)
        require(body.version==order['version'],'订单已更新，请刷新',409)
        action=body.action
        require(action in actions(actor,order),'当前账号或订单状态不允许此操作',403)
        stamp=now()
        if action in ('takeover','resume'):
            hold=action=='takeover'
            db.execute('UPDATE orders SET manual_hold=?,version=version+1 WHERE id=?',(hold,oid))
            log(db,actor['name'],'人工接管' if hold else '恢复调度',order=oid)
            reconcile(db,actor['name'])
            return {'id':oid}
        if action=='assign':
            plan=Planner(db,stamp).compare(order)
            if body.policy_version is not None or body.recommended:
                require(body.policy_version==plan['policy']['version'],'派单模式已更新，请重新选择')
            if body.recommended:
                require(body.device==plan['recommended'],'推荐已变化，请核对最新设备排名')
            item=selection(plan,body.device)
            assign(db,order,item,actor['name'],'采纳推荐' if body.recommended else '人工选择',stamp)
            reconcile(db,actor['name'])
            return {'id':oid}
        detail=''
        device,priority,code,reason=(order[k] for k in ('device','priority','code','reason'))
        stage,label={
            'cancel':('cancelled','客户取消订单'),
            'accept':('preparing','商家接单'),'reject':('rejected','商家拒单'),
            'ready':('queued','备餐完成'),
            'priority':(order['stage'],'调整优先级'),'load':('transit','配送方接货'),
            'record_load':('transit','调度补录接货'),
            'arrive':('arrived','配送到站'),'handover':('ready','站点确认交接'),
            'collect':('ready','客户反馈已领取'),'undo_collect':('ready','客户撤回领取反馈'),
            'verify_pickup':('collected','站点核验取餐'),
            'resolve_pickup':('collected','调度复核已取餐')}[action]
        reported=order['pickup_reported']
        sibling=None
        if action in ('load','record_load','arrive'):
            expected=companions(db).get(oid)
            require(expected==(body.companion.model_dump() if body.companion else None),
                    '合送订单已变化，请重新核对本趟餐品')
            if expected:
                sibling=find_order(db,actor,expected['id'])
                require(action in actions(actor,sibling),'合送任务状态已变化')
        if action in ('collect','undo_collect'):
            reported=int(action=='collect')
            stamp=order['changed']
        if action=='verify_pickup':
            supplied=body.pickup_code.strip().upper()
            require(supplied and supplied.isascii() and code and secrets.compare_digest(supplied,code),
                    '取餐码不匹配，请核对订单和取餐码',422)
            code=None
        if action=='resolve_pickup':
            detail=body.reason.strip()
            require(detail,'请先确认餐品已取走，并记录核查依据',422)
            code=None
        if action=='reject':
            reason=detail=body.reason.strip()
            require(reason,'请填写拒单原因',422)
        if action=='priority':
            # A priority edit must not restart the wait for pickup.
            stamp=order['changed']
            priority=body.priority
            detail=['普通','优先','紧急'][priority]
        if action=='load':
            planner=Planner(db,stamp)
            current=planner.fleet[device]
            require(current['carrier']==actor['scope'] and oid in current['order_ids'],'当前配送任务已变化')
            problem=device_issue(current,planner.payload(order))
            problem=problem or planner.reserve_issue(order,current,at_store=True)
            require(not problem,problem+'，请更新设备状态或联系调度改派')
        if action=='record_load':
            detail=body.reason.strip()
            require(detail,'请填写接货核实情况及补录原因',422)
        if action=='handover':
            code=secrets.token_hex(3).upper()
        if action in ('load','record_load'):
            begin_leg(db,oid,stamp)
        if sibling:
            if action!='arrive':
                begin_leg(db,sibling['id'],stamp)
                # Count co-delivery only after actual pickup, never from a proposed pairing.
                db.executemany('INSERT INTO shared_loads VALUES(?,?)',[(oid,sibling['id']),(sibling['id'],oid)])
            db.execute('UPDATE orders SET stage=?,version=version+1,changed=? WHERE id=?',
                       (stage,stamp,sibling['id']))
            log(db,actor['name'],label,detail,sibling['id'])
        db.execute("""UPDATE orders SET stage=?,device=?,priority=?,code=?,reason=?,version=version+1,
                    changed=?,pickup_reported=? WHERE id=?""",(stage,device,priority,code,reason,stamp,reported,oid))
        log(db,actor['name'],label,detail,oid)
        reconcile(db,actor['name'])
        return {'id':oid}

MILESTONES = {
    '客户取消订单':'已取消订单',
    '客户下单':'已下单','预约下单':'预约成功','预约进入接单队列':'已通知商家',
    '商家接单':'商家接单','商家拒单':'商家未接单','备餐完成':'备餐完成',
    '分配任务':'已安排配送','重新分配':'已调整配送安排',
    '配送方接货':'已接货，正在配送','调度补录接货':'已确认接货',
    '配送到站':'已送达取餐站','站点确认交接':'站点已收餐，可以领取',
    '客户反馈已领取':'已反馈领取','客户撤回领取反馈':'已撤回领取反馈',
    '站点核验取餐':'取餐已核验','调度复核已取餐':'已确认取餐',
}

def support_kinds(stage):
    if stage in ('pending','reserved','cancelled'):
        return []
    return ['complaint'] if stage=='rejected' else list(SUPPORT_KINDS)


@app.post('/api/orders/{oid}/support')
def open_support(oid: str, body: Support, authorization: str=Header(default='')):
    message=body.message.strip()
    require(message,'请填写具体情况',422)
    with transaction() as db:
        actor=identify(db,authorization,('customer',))
        order=find_order(db,actor,oid)
        existing=db.execute("""SELECT s.issue,s.message,i.kind FROM order_support s JOIN incidents i ON i.id=s.issue
                               WHERE s.order_id=? AND s.request_key=?""",(oid,body.request_key)).fetchone()
        if existing:
            require(existing['kind']==body.kind and existing['message']==message,'重复提交的内容发生变化')
            return {'id':existing['issue']}
        require(body.kind in support_kinds(order['stage']),'当前订单不支持此申请')
        pending=db.execute("""SELECT 1 FROM order_support s JOIN incidents i ON i.id=s.issue
                              WHERE s.order_id=? AND i.closed IS NULL""",(oid,)).fetchone()
        require(not pending,'已有待处理的申请，请刷新查看进展')
        issue=db.execute("""INSERT INTO incidents(kind,order_id,owner,status,opened)
                            VALUES(?,?,'调度值班','待处理',?)""",(body.kind,oid,now())).lastrowid
        db.execute('INSERT INTO order_support(issue,order_id,request_key,message) VALUES(?,?,?,?)',
                   (issue,oid,body.request_key,message))
        log(db,actor['name'],'顾客提交'+ISSUES[body.kind],message,oid,issue)
        return {'id':issue}


@app.post('/api/incidents/{issue}/reply')
def answer_support(issue: int, body: Reply, authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('dispatch',))
        reply=body.reply.strip()
        require(reply,'请填写给顾客的答复',422)
        case=db.execute('SELECT order_id,reply FROM order_support WHERE issue=?',(issue,)).fetchone()
        require(case,'找不到该售后申请',404)
        if case['reply']:
            require(case['reply']==reply,'申请已有答复，请刷新查看')
            return {'id':issue}
        db.execute('UPDATE order_support SET reply=? WHERE issue=?',(reply,issue))
        db.execute("UPDATE incidents SET owner=?,status='已关闭',closed=? WHERE id=?",(actor['name'],now(),issue))
        log(db,actor['name'],'答复顾客',reply,case['order_id'],issue)
        return {'id':issue}


@app.get('/api/orders/{oid}/progress')
def progress(oid: str, authorization: str=Header(default='')):
    with transaction(write=False) as db:
        actor=identify(db,authorization,('customer',))
        order=find_order(db,actor,oid)
        events=db.execute('SELECT at,action FROM events WHERE order_id=? AND issue IS NULL ORDER BY id',(oid,))
        milestones=[{'at':e['at'],'label':MILESTONES[e['action']]} for e in events if e['action'] in MILESTONES]
        cases=[dict(row,label=ISSUES[row['kind']]) for row in db.execute(
            """SELECT i.id,i.kind,i.opened,i.closed,s.message,s.reply FROM order_support s
                JOIN incidents i ON i.id=s.issue WHERE s.order_id=? ORDER BY i.id DESC""",(oid,))]
        options=[] if any(c['closed'] is None for c in cases) else support_kinds(order['stage'])
        projected=project_orders(db,actor,[order])
        attach_forecasts(db,projected,'customer',now())
        return {'order':projected[0],'milestones':milestones,
                'support':cases,'support_kinds':options}

@app.get('/api/orders/{oid}/history')
def history(oid: str, authorization: str=Header(default='')):
    with transaction(write=False) as db:
        identify(db,authorization,PORTALS['dispatch'])
        require(db.execute('SELECT 1 FROM orders WHERE id=?',(oid,)).fetchone(),'找不到该订单',404)
        return [dict(row) for row in db.execute(
            'SELECT actor,action,detail,at FROM events WHERE order_id=? ORDER BY id',(oid,))]

@app.get('/api/orders/{oid}/positions')
def positions(oid: str, authorization: str=Header(default='')):
    with transaction(write=False) as db:
        actor=identify(db,authorization,PORTALS['dispatch'])
        find_order(db,actor,oid)
        rows=db.execute("""SELECT device,latitude,longitude,altitude_m,at,
                           (SELECT max(after_report) FROM track_breaks b
                            WHERE b.order_id=p.order_id AND b.after_report<p.id) AS leg
                           FROM position_reports p WHERE order_id=? ORDER BY id DESC LIMIT 200""",(oid,)).fetchall()
        return [dict(r) for r in reversed(rows)]

@app.post('/api/devices/{device}/report')
def report(device: str, body: DeviceReport, authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('carrier',))
        row=db.execute('SELECT * FROM devices WHERE id=? AND carrier=?',(device,actor['scope'])).fetchone()
        require(row,'找不到该设备',404)
        stamp=now()
        telemetry=body.action=='telemetry'
        status=(body.battery,body.max_payload_g,body.charging)
        if telemetry:
            require(None not in status and body.latitude is not None and body.longitude is not None,
                    '请完整填写坐标、电量、最大载荷和充电状态',422)
        else:
            require(all(v is None for v in status),'设备状态请使用完整状态上报',422)
        if body.action in ('position','heartbeat','telemetry'):
            require(not manually_offline(row),'设备已主动下线，请先明确执行设备上线')
        if any(v is not None for v in (body.longitude,body.latitude,body.altitude_m)):
            require(body.action in ('position','telemetry') and body.longitude is not None and body.latitude is not None,
                    '位置上报须同时填写经度和纬度',422)
            tasks=[r[0] for r in db.execute("""SELECT id FROM orders WHERE device=?
                     AND stage IN ('assigned','transit','arrived')""",(device,))]
            require(body.order_id in tasks or (telemetry and not tasks and body.order_id is None),
                    '设备关联订单已变化，请刷新后再上报')
            require(body.altitude_m is None or tasks,'离地高度仅随当前配送任务的坐标记录',422)
            for oid in tasks:
                db.execute('INSERT INTO position_reports(order_id,device,latitude,longitude,at,altitude_m) VALUES(?,?,?,?,?,?)',
                           (oid,device,body.latitude,body.longitude,stamp,body.altitude_m))
            db.execute("""INSERT INTO device_status(device,latitude,longitude,fix_at) VALUES(?,?,?,?)
                        ON CONFLICT(device) DO UPDATE SET latitude=excluded.latitude,
                        longitude=excluded.longitude,fix_at=excluded.fix_at""",(device,body.latitude,body.longitude,stamp))
            if telemetry:
                db.execute("""UPDATE device_status SET battery=?,max_payload_g=?,charging=?,telemetry_at=?
                            WHERE device=?""",(*status,stamp,device))
                confirm_charge(db,device,body.battery,body.charging,stamp)
        if body.action=='offline':
            db.execute('UPDATE device_status SET telemetry_at=NULL WHERE device=?',(device,))
        db.execute('UPDATE devices SET enabled=?, heartbeat=?, position_at=? WHERE id=?',
                   (int(body.action!='offline'),stamp,stamp if body.action in ('position','telemetry') else row['position_at'],device))
        reconcile(db,actor['name'])
        return {'id':device}

@app.post('/api/incidents/{issue}/notes')
def note(issue: int, body: IssueNote, authorization: str=Header(default='')):
    with transaction() as db:
        actor=identify(db,authorization,('dispatch',))
        row=db.execute('SELECT * FROM incidents WHERE id=?',(issue,)).fetchone()
        require(row,'找不到该异常',404)
        detail=body.note.strip()
        require(detail,'请输入处理说明',422)
        if body.request_key:
            saved=db.execute("""SELECT e.detail FROM note_receipts r JOIN events e ON e.id=r.event_id
                                WHERE r.issue=? AND r.actor=? AND r.request_key=?""",
                             (issue,actor['name'],body.request_key)).fetchone()
            if saved:
                require(saved['detail']==detail,'该次提交的处理说明已变更，请重新确认')
                return {'id':issue}
        require(row['closed'] is None,'异常已关闭')
        db.execute("""UPDATE incidents SET owner=?,
            status=CASE WHEN status='待处理' THEN '处理中' ELSE status END WHERE id=?""",
            (actor['name'],issue))
        event=log(db,actor['name'],'跟进异常',detail,row['order_id'],issue)
        if body.request_key:
            db.execute('INSERT INTO note_receipts(issue,actor,request_key,event_id) VALUES(?,?,?,?)',
                       (issue,actor['name'],body.request_key,event))
        return {'id':issue}
