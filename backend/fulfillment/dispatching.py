"""Order dispatch decisions. Never sends commands to physical equipment."""
from math import ceil
from .batch import batch_plan
from .routing import energy_budget, km, route
from .geography import geography
from .store import log, now
from .workflow import FRESH, device_issue, require, resources, sync

MODE_NAMES={'recommend':'智能推荐','manual':'手动派单','auto':'全自动'}
PAIR_LOADING_SECONDS=30


def policy(db):
    return dict(db.execute('SELECT mode,version FROM dispatch_policy WHERE id=1').fetchone())


class Planner:
    """One resource snapshot per transaction, shared by comparison and assignment."""
    def __init__(self,db,stamp,snapshot=None,*,example=False):
        self.stamp=stamp
        self.policy=policy(db)
        self.devices,stations=snapshot or resources(db,stamp)
        self.stations={s['id']:s for s in stations}
        self.weights=dict(db.execute('SELECT product,grams FROM parcel_weights'))
        self.recent=dict(db.execute("""SELECT o.device,count(DISTINCT o.id) FROM events e
            JOIN orders o ON o.id=e.order_id WHERE e.action='站点确认交接' AND e.at>? AND e.at<=?
            AND o.device IS NOT NULL GROUP BY o.device""",(stamp-3600,stamp)))
        stores=[r[0] for r in db.execute('SELECT DISTINCT store FROM products')]
        geo=geography(stores,stations,example=example)
        self.demo=geo['demo']
        self.points={(p['field'],p['name']):p for p in geo['sites']}
        self.settings={r['order_id']:dict(r) for r in db.execute("""SELECT p.* FROM order_routes p
            JOIN orders o ON o.id=p.order_id WHERE o.stage IN ('queued','assigned','transit')""")}
        self.fleet={d['id']:d for d in self.devices}

    def payload(self,order):
        return self.fleet.get(order['device'],{}).get('combined_g',self.weights.get(order['product']))

    def planned(self,order,origin=None,*,grams=None):
        prefs=self.settings.get(order['id'],{})
        return route(origin or self.points.get(('store',order['store'])),
                     self.points.get(('station',order['station'])),grams or self.payload(order),
                     prefs.get('goal','time'),prefs.get('closed',''))

    def reserve_issue(self,order,device,at_store=False):
        planned=self.planned(order)
        if 'combined_g' in device and (not planned or not device['combined_g'] or not device['telemetry_fresh']):
            return '合送需要完整的航线、重量和最新状态'
        if not planned or not device['telemetry_fresh']:
            return ''
        pickup=0 if at_store else km(device,planned['path'][0])
        budget=energy_budget(device,planned,pickup)
        return reserve_block(budget)

    def load_issue(self,order):
        """Use the same pickup rules for the carrier task list and the write transaction."""
        device=self.fleet[order['device']]
        if not device['online']:
            return '设备离线，请先恢复在线，已接货请联系调度补录'
        problem=device_issue(device,self.payload(order)) or self.reserve_issue(order,device,at_store=True)
        return problem+'，请更新设备状态或联系调度改派' if problem else ''

    def compare(self,order,*,grams=None):
        station=self.stations[order['station']]
        full=not order['device'] and station['load']>=station['capacity']
        origin=self.points.get(('store',order['store']))
        target=self.points.get(('station',order['station']))
        weight=grams or self.weights.get(order['product'])
        planned=self.planned(order,grams=weight)
        choices=[]
        for d in self.devices:
            item={k:d[k] for k in ('id','carrier','battery','charging','max_payload_g','telemetry_at')}
            block=device_issue(d,weight) or ('执行其他任务' if d['order_id'] else '')
            if d['id']==order['device']:
                block='当前绑定设备'
            elif full:
                block='站点已满'
            item.update(selectable=not block,score=None,pickup_km=None,recent=self.recent.get(d['id'],0))
            if planned:
                pickup=km(d,origin) if d['telemetry_fresh'] else 0
                item['seconds']=planned['seconds']+120+ceil(pickup*130)
                if not block and pickup+km(origin,target)<=10:
                    item['energy']=energy_budget(d,planned,pickup)
                    block=reserve_block(item['energy'])
                    item['selectable']=not block
            if block:
                reason=block
            elif not d['telemetry_at']:
                reason='缺少完整设备状态，请人工核实'
            elif not d['telemetry_fresh']:
                reason='设备状态已过期，请重新上报'
            elif not weight:
                reason='缺少餐品重量，请人工核实'
            elif not origin or not target:
                reason='缺少配送点坐标，请人工核实'
            elif self.policy['mode']=='manual':
                reason='可人工分配'
            else:
                distance=km(d,origin)
                item['pickup_km']=round(distance,2)
                # Local trial radius. Straight-line distance is only a ranking signal.
                if not planned or distance+km(origin,target)>10:
                    reason='超过 10 km 试用范围，请人工核实'
                else:
                    # Round the displayed components first so the audit breakdown adds up.
                    near=round(50*(1-distance/10),1)
                    power=round(d['battery']*.30,1)
                    payload=round(20*(1-weight/d['max_payload_g']),1)
                    penalty=min(12,item['recent']*3)
                    item['score']=round(near+power+payload-penalty,1)
                    reason=f'距离 {near:.1f} · 电量 {power:.1f} · 载荷余量 {payload:.1f}'
                    if penalty:
                        reason+=f' · 近 1 小时交接 {item["recent"]} 单，减 {penalty} 分'
            item['reason']=reason
            choices.append(item)
        choices.sort(key=lambda d:(not d['selectable'],d['score'] is None,-(d['score'] or 0),d['id']))
        best=next((d['id'] for d in choices if d['score'] is not None),None)
        return dict(version=order['version'],policy=self.policy,station=station,weight_g=weight,
                    demo=self.demo,recommended=best,devices=choices)

    def waiting_reason(self,order):
        plan=self.compare(order)
        if plan['recommended']:
            return '等待自动分配'
        eligible=[d for d in plan['devices'] if d['selectable']]
        reasons=dict.fromkeys(d['reason'] for d in (eligible or plan['devices']))
        return '、'.join(list(reasons)[:2]) or '尚未登记配送设备'


def reserve_block(budget):
    return f"预计到站余电不足 {budget['reserve']}%" if budget and budget['risk'] else ''


def selection(plan,device):
    item=next((d for d in plan['devices'] if d['id']==device),None)
    require(item,'目标设备不存在')
    require(item['selectable'],item['reason'])
    return item


def assign(db,order,item,actor,source,stamp):
    """Commit a validated choice under the same BEGIN IMMEDIATE as its comparison."""
    previous=order['device']
    if previous:
        # Preserve the break even for A -> B -> A within a single second.
        db.execute("""INSERT OR IGNORE INTO track_breaks(order_id,after_report)
                    SELECT order_id,id FROM position_reports WHERE order_id=?
                    ORDER BY id DESC LIMIT 1""",(order['id'],))
    saved=db.execute("""UPDATE orders SET stage='assigned',device=?,version=version+1,changed=?
                      WHERE id=? AND version=? AND stage IN ('queued','assigned')""",
                     (item['id'],stamp,order['id'],order['version']))
    require(saved.rowcount==1,'订单已更新，请刷新')
    begin_leg(db,order['id'],stamp,stamp+item['seconds'] if 'seconds' in item else None)
    score='' if item['score'] is None else f"{item['score']:.1f} 分 · "
    detail=f"{source} · {previous or '待分配'} → {item['id']} · {score}{item['reason']}"
    return log(db,actor,'重新分配' if previous else '分配任务',detail,order['id'])


def reconcile(db,actor='系统'):
    """Execute only on writes and scanner ticks, never while a client reads a snapshot."""
    if policy(db)['mode']=='auto':
        dispatch_pending(db,now())
    sync_alerts(db,actor)


def sync_alerts(db,actor='系统'):
    active=[dict(row) for row in db.execute("SELECT * FROM orders WHERE stage IN ('assigned','transit')")]
    risks,delays=set(),set()
    if active:
        stamp=now()
        planner=Planner(db,stamp)
        attach_forecasts(db,active,'dispatch',stamp,planner)
        previous={tuple(r) for r in db.execute("""SELECT kind,order_id,device FROM incidents
            WHERE kind IN ('reserve','eta_delay') AND closed IS NULL""")}
        for order in active:
            oid=order['id']
            state=order['eta']['state']
            energy=order.get('flight',{}).get('energy')
            # Missing measurements cannot demonstrate recovery.
            low=energy['risk'] if energy else ('reserve',oid,order['device']) in previous
            if low:
                risks.add(oid)
            if state=='delayed' or (state in ('stale','unavailable') and ('eta_delay',oid,order['device']) in previous):
                delays.add(oid)
    sync(db,actor,risks,delays)


def dispatch_pending(db,stamp):
    planner=Planner(db,stamp)
    idle={d['id'] for d in planner.devices if d['available'] and d['telemetry_fresh']}
    if not idle:
        return
    fleet=planner.fleet
    # Preserve the pickup slot of any failed pre-load job before matching new work.
    rows=db.execute("""SELECT * FROM orders WHERE stage='assigned' AND manual_hold=0
                     ORDER BY priority DESC,created,id""").fetchall()
    for order in rows:
        if not idle:
            break
        old=order['device']
        problem=(device_issue(fleet[old],planner.payload(order)) or
                 planner.reserve_issue(order,fleet[old]))
        if not problem:
            continue
        plan=planner.compare(order)
        if not plan['recommended']:
            continue
        choice=selection(plan,plan['recommended'])
        assign(db,order,choice,'系统','自动改派 · '+problem,stamp)
        # Advance the in-memory snapshot before considering another job in this transaction.
        fleet[choice['id']]['order_id']=order['id']
        fleet[choice['id']]['order_ids']=[order['id']]
        idle.remove(choice['id'])
        released=fleet[old]
        released['order_ids'].remove(order['id'])
        released.pop('combined_g',None)
        if released['order_ids']:
            released['order_id']=released['order_ids'][0]
            continue
        released['order_id']=None
        if released['online'] and released['telemetry_fresh'] and not released['blocked']:
            idle.add(old)
    if idle:
        _,pairs=batch_plan(db,planner,stamp)
        for order,choice in pairs:
            assign(db,order,choice,'系统',f'自动派单 · 批量匹配 {len(pairs)} 单',stamp)


def begin_leg(db,oid,stamp,due=None):
    # Reports from an earlier phase must not advance a newly loaded or reassigned job.
    db.execute("""INSERT INTO order_routes(order_id,anchor,due,after_report)
        VALUES(?,?,?,coalesce((SELECT max(id) FROM position_reports WHERE order_id=?),0))
        ON CONFLICT(order_id) DO UPDATE SET anchor=excluded.anchor,
        due=coalesce(order_routes.due,excluded.due),after_report=excluded.after_report""",
        (oid,stamp,due,oid))


def _trip_rows(db, ids):
    """One indexed tail lookup per visible order, in bounded SQL batches.

    Reassignment and loading can occur within the same second. Both the leg's
    report watermark and its time anchor must match, even on an A -> B -> A trip.
    """
    for first in range(0, len(ids), 500):
        batch = ids[first:first + 500]
        marks = ','.join('?' for _ in batch)
        rows = db.execute(f"""
            SELECT o.id,o.product,o.store,o.station,o.device,o.stage,o.changed,
                   p.latitude,p.longitude,p.at
            FROM orders o LEFT JOIN order_routes r ON r.order_id=o.id
            LEFT JOIN position_reports p ON p.id=(
                SELECT point.id FROM position_reports point
                WHERE point.order_id=o.id AND point.device=o.device
                  AND point.id>coalesce(r.after_report,0)
                  AND point.at>=coalesce(nullif(r.anchor,0),o.changed)
                ORDER BY point.id DESC LIMIT 1
            )
            WHERE o.id IN ({marks})""", batch)
        for order in rows:
            fix = None if order['at'] is None else {k:order[k] for k in ('latitude','longitude','at')}
            yield order, fix


def latest_fix(db, oid):
    """The route preview and the workspace must use the same leg."""
    _, fix = next(_trip_rows(db, [oid]))
    return fix


def attach_forecasts(db,orders,role,stamp,planner=None):
    active={o['id']:o for o in orders if o['stage'] in ('assigned','transit')}
    internal=role in ('dispatch','observer')
    if not active and not (internal and any(o['stage']=='queued' for o in orders)):
        return
    planner=planner or Planner(db,stamp)
    if internal:
        for item in orders:
            pref=planner.settings.get(item['id'])
            if pref:
                item['plan']={key:pref[key] for key in ('goal','closed')}
    # Work only on visible active orders. No routes, device reports or power data in customer views.
    for order,fix in _trip_rows(db,list(active)):
        oid=order['id']
        item=active[oid]
        prefs=planner.settings.get(oid,{})
        device=planner.fleet[order['device']]
        loaded=order['stage']=='transit'
        origin=fix if loaded else None
        flight=planner.planned(order,origin)
        observed=fix['at'] if fix else (prefs.get('anchor') or order['changed'])
        stale=not device['online'] or stamp-observed>FRESH
        eta={'state':'stale' if stale else 'unavailable','at':None,'minutes':None}
        if flight:
            pickup=0
            if not loaded:
                position=fix or (device if device['fix_at'] and stamp-device['fix_at']<=FRESH else None)
                if position:
                    pickup=km(position,flight['path'][0])
                    if pickup>10:
                        stale=True
                    elif pickup>.01:
                        flight['path'].insert(0,{k:position[k] for k in ('latitude','longitude')})
                else:
                    stale=True
                flight['seconds']+=120+ceil(pickup*130)
                if 'combined_g' in device:
                    flight['seconds']+=PAIR_LOADING_SECONDS
                flight['km']=round(flight['km']+pickup,3)
            at=observed+flight['seconds']
            due=prefs.get('due') or at
            late=stamp>at or max(stamp,at)>due+60
            if stale:
                eta['state']='stale'
            else:
                eta=dict(state='delayed' if late else 'on_time',at=at,minutes=max(0,ceil((at-stamp)/60)))
            if internal:
                flight['energy']=energy_budget(device,flight,pickup) if not stale else None
                flight['closed']=prefs.get('closed','')
                flight['simulation']=True
                item['flight']=flight
        item['eta']=eta
