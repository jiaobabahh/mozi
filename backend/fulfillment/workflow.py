from fastapi import HTTPException

from .store import log, now
from .batch import QUEUE_WARN

STAGES = {
    'reserved':'已预约','pending':'等待商家接单','preparing':'商家已接单，正在备餐',
    'queued':'餐品已备好，等待分配配送','assigned':'已安排配送，等待接货',
    'transit':'配送中','arrived':'已到站，等待站点交接','ready':'可以取餐啦',
    'collected':'已取餐','rejected':'商家已拒单','cancelled':'已取消订单'}
ISSUES = {
    'equipment':'设备状态不适合接货',
    'reserve':'预计到站余电不足，请核实',
    'queue_time':'待派时间预警','eta_delay':'预计到站延误',
    'accept':'长时间未接单','fleet':'无可用运力','capacity':'站点容量已满',
    'offline':'设备离线','position':'位置长时间未更新','handover':'到站后交接超时',
    'load':'接货超时','pickup':'取餐核验超时','refund':'退款申请','complaint':'订单申诉'}
SUPPORT_KINDS = ('refund','complaint')
ROLES = {'customer':'客户','merchant':'商家','carrier':'配送方','station':'取餐站',
         'dispatch':'调度','observer':'运维'}
FRESH = 300
MIN_BATTERY = 20  # Local dispatch demo policy, not a flight range estimate.
PICKUP_TIMEOUT = 1800
ACTIVE = ('assigned','transit','arrived')

def require(condition, message, status=409):
    if not condition:
        raise HTTPException(status,message)

def online(row, stamp):
    return bool(row['enabled'] and row['heartbeat'] and stamp-row['heartbeat'] <= FRESH)

def manually_offline(row):
    # A new device has never reported. An explicit offline report records a heartbeat.
    return not row['enabled'] and row['heartbeat'] is not None

def power_block(device):
    if device['charging']:
        return '正在充电'
    if device['battery'] is not None and device['battery']<MIN_BATTERY:
        return f'电量低于 {MIN_BATTERY}%'
    return ''

def device_issue(device,weight):
    if not device['online']:
        return '设备离线'
    if device['blocked']:
        return device['blocked']
    if weight and device['max_payload_g'] is not None and device['max_payload_g']<weight:
        return '最大载荷不足'
    return ''

def resources(db, stamp):
    busy = {}
    weights={}
    for device,oid,grams in db.execute("""SELECT device,o.id,w.grams FROM orders o
            LEFT JOIN parcel_weights w ON o.product=w.product
            WHERE stage IN ('assigned','transit','arrived') ORDER BY o.id"""):
        busy.setdefault(device,[]).append(oid)
        weights[oid]=grams
    devices = []
    for row in db.execute("""SELECT d.*,s.latitude,s.longitude,s.fix_at,s.battery,
            s.max_payload_g,s.charging,s.telemetry_at,q.station charge_station,q.admitted
            FROM devices d LEFT JOIN device_status s ON s.device=d.id
            LEFT JOIN charge_requests q ON q.device=d.id ORDER BY d.id"""):
        device = dict(row)
        if device['charging'] is not None:
            device['charging']=bool(device['charging'])
        device['manually_offline'] = manually_offline(row)
        device['online'] = online(row,stamp)
        device['order_ids'] = busy.get(row['id'],[])
        device['order_id'] = device['order_ids'][0] if device['order_ids'] else None
        if len(device['order_ids'])>1:
            parcels=[weights[oid] for oid in device['order_ids']]
            device['combined_g']=sum(parcels) if all(parcels) else None
        device['blocked'] = power_block(device)
        if device['charge_station']:
            device['blocked'] = '已预约充电位' if device['admitted'] is not None else '充电排队中'
        else:
            del device['charge_station'],device['admitted']
        device['telemetry_fresh']=bool(device['telemetry_at'] and stamp-device['telemetry_at']<=FRESH)
        device['available'] = device['online'] and not device['order_id'] and not device['blocked']
        devices.append(device)
    stations = [dict(row) for row in db.execute("""SELECT s.*,count(o.id) AS load FROM stations s
        LEFT JOIN orders o ON o.station=s.id AND o.stage IN ('assigned','transit','arrived','ready')
        GROUP BY s.id ORDER BY s.id""")]
    return devices, stations

def sync(db, actor='系统', reserve_risks=(), delays=()):
    stamp = now()
    for row in db.execute("SELECT id FROM orders WHERE stage='reserved' AND scheduled<=?",(stamp,)).fetchall():
        db.execute("UPDATE orders SET stage='pending',changed=?,version=version+1 WHERE id=?",(stamp,row['id']))
        log(db,'系统','预约进入接单队列',order=row['id'])
    devices, stations = resources(db,stamp)
    free = [d for d in devices if d['available']]
    payload_limit=max((d['max_payload_g'] if d['max_payload_g'] is not None else float('inf')
                       for d in free),default=0)
    full = {s['id'] for s in stations if s['load']>=s['capacity']}
    current = set()
    for d in devices:
        if not d['online']:
            for oid in d['order_ids'] or [None]:
                current.add(('offline',oid,d['id']))
    device_map = {d['id']:d for d in devices}
    weights=dict(db.execute('SELECT product,grams FROM parcel_weights'))
    queued=set()
    for o in db.execute("SELECT * FROM orders WHERE stage IN ('pending','queued','assigned','transit','arrived','ready')"):
        def flag(kind, device=None):
            current.add((kind,o['id'],device))
        if o['stage']=='pending' and stamp-o['changed']>=600:
            flag('accept')
        if o['id'] in reserve_risks:
            flag('reserve',o['device'])
        if o['id'] in delays:
            flag('eta_delay',o['device'])
        if o['stage']=='assigned' and stamp-o['changed']>=600:
            flag('load')
        if o['stage']=='assigned':
            current_device=device_map[o['device']]
            grams=current_device.get('combined_g',weights.get(o['product']))
            if current_device['online'] and (device_issue(current_device,grams)
                    or ('combined_g' in current_device and (not grams or not current_device['telemetry_fresh']))):
                flag('equipment',o['device'])
        if o['stage']=='ready' and stamp-o['changed']>=PICKUP_TIMEOUT:
            flag('pickup')
        if o['stage']=='queued':
            queued.add(o['id'])
            if stamp-o['changed']>=QUEUE_WARN:
                flag('queue_time')
            if not free or weights.get(o['product'],0)>payload_limit:
                flag('fleet')
            if o['station'] in full:
                flag('capacity')
        if o['stage']=='transit' and stamp-max(device_map[o['device']]['position_at'] or 0,o['changed'])>FRESH:
            flag('position',o['device'])
        if o['stage']=='arrived' and stamp-o['changed']>=600:
            flag('handover')
    for issue in db.execute('SELECT * FROM incidents WHERE closed IS NULL').fetchall():
        if issue['kind'] in SUPPORT_KINDS:
            continue
        key = (issue['kind'],issue['order_id'],issue['device'])
        if key in current:
            current.remove(key)
            if issue['status']=='等待分配':
                db.execute("UPDATE incidents SET status='处理中' WHERE id=?",(issue['id'],))
                log(db,actor,'资源再次不足',ISSUES[issue['kind']],issue['order_id'],issue['id'])
        elif issue['kind'] in ('fleet','capacity') and issue['order_id'] in queued:
            if issue['status']!='等待分配':
                db.execute("UPDATE incidents SET status='等待分配' WHERE id=?",(issue['id'],))
                log(db,actor,'资源已恢复','等待调度分配',issue['order_id'],issue['id'])
        else:
            db.execute("UPDATE incidents SET status='已关闭',closed=? WHERE id=?",(stamp,issue['id']))
            log(db,actor,'异常关闭','触发条件已解除',issue['order_id'],issue['id'])
    for kind, order, dev in sorted(current,key=str):
        issue = db.execute("""INSERT INTO incidents(kind,order_id,device,owner,status,opened)
            VALUES(?,?,?,'调度值班','待处理',?)""",(kind,order,dev,stamp)).lastrowid
        log(db,'系统','发现异常',ISSUES[kind],order,issue)

def scope(actor):
    return {
        'customer':('o.customer=?',[actor['name']]), 'merchant':('o.store=?',[actor['scope']]),
        'carrier':("dev.carrier=? AND stage IN ('assigned','transit','arrived')",[actor['scope']]),
        'station':("station=? AND stage IN ('assigned','transit','arrived','ready','collected')",[actor['scope']]),
        'dispatch':('1',[]),'observer':('1',[])
    }[actor['role']]

ORDER_FROM = """FROM orders o JOIN products p ON p.id=o.product
                LEFT JOIN devices dev ON dev.id=o.device"""
ORDER_SELECT = "SELECT o.*,p.name AS item,dev.carrier,dev.enabled,dev.heartbeat " + ORDER_FROM

def find_order(db, actor, oid):
    where,args=scope(actor)
    row=db.execute(f'{ORDER_SELECT} WHERE {where} AND o.id=?', [*args,oid]).fetchone()
    require(row,'找不到该订单',404)
    return row

def actions(actor, order):
    stage = order['stage']
    if actor['role']=='customer' and stage in ('reserved','pending'):
        return ['cancel']
    if stage=='ready' and actor['role']=='customer':
        return ['undo_collect' if order['pickup_reported'] else 'collect']
    if stage=='ready' and actor['role']=='dispatch' and now()-order['changed']>=PICKUP_TIMEOUT:
        return ['resolve_pickup']
    if actor['role']=='dispatch' and stage in ('queued','assigned'):
        choices=['assign','priority','resume' if order['manual_hold'] else 'takeover']
        if stage=='assigned' and not online(order,now()):
            choices.append('record_load')
        return choices
    return {
        ('merchant','pending'):['accept','reject'],('merchant','preparing'):['ready'],
        ('carrier','assigned'):['load'],('carrier','transit'):['arrive'],
        ('station','arrived'):['handover'],('station','ready'):['verify_pickup'],
    }.get((actor['role'],stage),[])

def companions(db):
    """A shared trip is the pair currently bound to one device before arrival."""
    pairs={}
    for row in db.execute("""SELECT a.id parent,b.id,b.version FROM orders a JOIN orders b
            ON a.device=b.device AND a.stage=b.stage AND a.id<>b.id
            WHERE a.stage IN ('assigned','transit')"""):
        pairs[row['parent']]=dict(id=row['id'],version=row['version'])
    return pairs

def project_orders(db, actor, rows):
    by_order={}
    # Bound the number of SQLite parameters even on an exceptionally busy shift.
    for first in range(0,len(rows),500):
        ids=[o['id'] for o in rows[first:first+500]]
        marks=','.join('?' for _ in ids)
        for issue in db.execute(f"""SELECT order_id,kind,status FROM incidents
                WHERE closed IS NULL AND order_id IN ({marks}) ORDER BY id""",ids):
            if issue['kind'] in SUPPORT_KINDS and actor['role'] not in ('dispatch','observer'):
                continue
            message='资源已恢复，等待分配' if issue['status']=='等待分配' else ISSUES[issue['kind']]
            by_order.setdefault(issue['order_id'],[]).append(message)
    result=[project(actor,o,by_order.get(o['id'],[])) for o in rows]
    if actor['role'] in ('dispatch','observer','carrier') and any(o['stage'] in ('assigned','transit') for o in rows):
        shared=companions(db)
        for item in result:
            if item['id'] in shared:
                item['companion']=shared[item['id']]
    return result

def project(actor, o, issues):
    stage, role = o['stage'], actor['role']
    carrier = o['carrier'] or '配送方'
    owner, successor = {
        'reserved':('预约队列',o['store']),'pending':(o['store'],o['store']),
        'preparing':(o['store'],'调度值班'),'queued':('调度值班','配送方'),
        'assigned':(carrier,o['station']),'transit':(carrier,o['station']),
        'arrived':(o['station'],'客户'),'ready':(o['station'],'核验取餐码'),
        'rejected':(o['store'],'已结束'),'collected':('客户','已结束'),
        'cancelled':('客户','已结束')}[stage]
    hint = ''
    if issues:
        hint = ('调度正在安排运力，请留意订单更新' if '无可用运力' in issues else
                '工作人员正在跟进，进度会在这里更新') if role=='customer' else '、'.join(issues)
    result = {k:o[k] for k in ('id','stage','item','store','station','amount','scheduled','version','changed')}
    result.update(label=STAGES[stage],hint=hint,reason=o['reason'],actions=actions(actor,o))
    if role=='carrier' and stage=='assigned' and not online(o,now()):
        result.update(actions=[],hint='设备离线，请先恢复在线，已接货请联系调度补录')
    elif role=='carrier' and stage=='assigned' and ISSUES['equipment'] in issues:
        result.update(actions=[],hint='当前电量、充电状态或载荷不符合要求，请更新设备状态或联系调度改派')
    if stage=='ready':
        result['pickup_reported']=bool(o['pickup_reported'])
        if role=='customer':
            result['pickup_code']=o['code']
        if o['pickup_reported']:
            result['label']='已反馈领取，等待站点核验'
    if role!='customer':
        result.update(owner=owner, successor=successor)
    if role in ('dispatch','observer','carrier'):
        result.update(device=o['device'],priority=o['priority'])
    if role in ('dispatch','observer') and stage in ('queued','assigned'):
        result['manual_hold']=bool(o['manual_hold'])
        if stage=='queued':
            result['product']=o['product']
    return result
