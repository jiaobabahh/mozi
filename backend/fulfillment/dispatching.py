"""Order dispatch decisions. Never sends commands to physical equipment."""
from math import asin, cos, radians, sin, sqrt

from .geography import geography
from .store import log, now
from .workflow import device_issue, require, resources, sync

MODE_NAMES={'recommend':'智能推荐','manual':'手动派单','auto':'全自动'}


def policy(db):
    return dict(db.execute('SELECT mode,version FROM dispatch_policy WHERE id=1').fetchone())


def km(a,b):
    lat1,lat2=radians(a['latitude']),radians(b['latitude'])
    lon=radians(b['longitude']-a['longitude'])
    chord=sin((lat2-lat1)/2)**2+cos(lat1)*cos(lat2)*sin(lon/2)**2
    return 12742*asin(sqrt(min(1,chord)))


class Planner:
    """One resource snapshot per transaction, shared by comparison and assignment."""
    def __init__(self,db,stamp,snapshot=None):
        self.policy=policy(db)
        self.devices,stations=snapshot or resources(db,stamp)
        self.stations={s['id']:s for s in stations}
        self.weights=dict(db.execute('SELECT product,grams FROM parcel_weights'))
        stores=[r[0] for r in db.execute('SELECT DISTINCT store FROM products')]
        geo=geography(stores,stations)
        self.demo=geo['demo']
        self.points={(p['field'],p['name']):p for p in geo['sites']}

    def compare(self,order):
        station=self.stations[order['station']]
        full=not order['device'] and station['load']>=station['capacity']
        origin=self.points.get(('store',order['store']))
        target=self.points.get(('station',order['station']))
        weight=self.weights.get(order['product'])
        choices=[]
        for d in self.devices:
            item={k:d[k] for k in ('id','carrier','battery','charging','max_payload_g','telemetry_at')}
            block=device_issue(d,weight) or ('执行其他任务' if d['order_id'] else '')
            if d['id']==order['device']:
                block='当前绑定设备'
            elif full:
                block='站点已满'
            item.update(selectable=not block,score=None,pickup_km=None)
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
                if distance+km(origin,target)>10:
                    reason='超过 10 km 试用范围，请人工核实'
                else:
                    # Round the displayed components first so the audit breakdown adds up.
                    near=round(50*(1-distance/10),1)
                    power=round(d['battery']*.30,1)
                    payload=round(20*(1-weight/d['max_payload_g']),1)
                    item['score']=round(near+power+payload,1)
                    reason=f'距离 {near:.1f} · 电量 {power:.1f} · 载荷余量 {payload:.1f}'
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
    score='' if item['score'] is None else f"{item['score']:.1f} 分 · "
    detail=f"{source} · {previous or '待分配'} → {item['id']} · {score}{item['reason']}"
    log(db,actor,'重新分配' if previous else '分配任务',detail,order['id'])


def reconcile(db,actor='系统'):
    """Execute only on writes and scanner ticks, never while a client reads a snapshot."""
    if policy(db)['mode']=='auto':
        dispatch_pending(db,now())
    sync(db,actor)


def dispatch_pending(db,stamp):
    planner=Planner(db,stamp)
    idle={d['id'] for d in planner.devices if d['available'] and d['telemetry_fresh']}
    if not idle:
        return
    fleet={d['id']:d for d in planner.devices}
    # Reserve replacements first. New tasks use the same queue order as the dispatcher.
    rows=db.execute("""SELECT * FROM orders WHERE stage IN ('queued','assigned') AND manual_hold=0
                     ORDER BY stage='assigned' DESC,priority DESC,created,id""").fetchall()
    for order in rows:
        if not idle:
            break
        old=order['device']
        if old:
            problem=device_issue(fleet[old],planner.weights.get(order['product']))
            if not problem:
                continue
            source='自动改派 · '+problem
        else:
            station=planner.stations[order['station']]
            if station['load']>=station['capacity']:
                continue
            source='自动派单'
        plan=planner.compare(order)
        if not plan['recommended']:
            continue
        choice=selection(plan,plan['recommended'])
        assign(db,order,choice,'系统',source,stamp)
        # Advance the in-memory snapshot before considering another job in this transaction.
        fleet[choice['id']]['order_id']=order['id']
        idle.remove(choice['id'])
        if old:
            # An undersized device may still serve a lighter parcel in this pass.
            released=fleet[old]
            released['order_id']=None
            if released['online'] and released['telemetry_fresh'] and not released['blocked']:
                idle.add(old)
        else:
            planner.stations[order['station']]['load']+=1
