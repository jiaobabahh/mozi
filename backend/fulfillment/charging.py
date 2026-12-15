"""Local slot reservations. Only a fresh report or a dispatcher can release a slot."""
from math import ceil

from ..charging_queue import earliest_charging_start
from .routing import RESERVE, km
from .store import log
from .workflow import require

TARGET=80
LOW_POWER=30


def duration(battery):
    # Model one percentage point per minute, with a minimum of one minute.
    return max(1,TARGET-(battery or 0))*60


def charge_sites(db):
    return [dict(r) for r in db.execute("""SELECT s.station id,s.slots,count(r.admitted) used,
        count(r.id)-count(r.admitted) waiting FROM charge_sites s
        LEFT JOIN charge_requests r ON s.station=r.station GROUP BY s.station ORDER BY s.station""")]


def energy_snapshot(db,stamp):
    sites={s['id']:dict(s,queue=[]) for s in charge_sites(db)}
    windows={name:[] for name in sites}
    for row in db.execute("""SELECT q.device,q.station,q.admitted,d.battery,d.telemetry_at,d.charging
            FROM charge_requests q LEFT JOIN device_status d ON d.device=q.device
            ORDER BY q.admitted IS NULL,q.id"""):
        site=sites[row['station']]
        booked=windows[site['id']]
        seconds=duration(row['battery'])
        start=row['admitted']
        if start is None:
            start=earliest_charging_start(stamp,seconds,booked,site['slots'])
            finish=start+seconds
        else:
            finish=max(start,row['telemetry_at'] or 0)+seconds
        # Unconfirmed overruns hold the physical slot. Forecasts are advisory only.
        booked.append((start,max(stamp+60,finish)))
        site['queue'].append(dict(device=row['device'],admitted=row['admitted'],start=start,
            finish=finish,charging=bool(row['charging']),overdue=finish<=stamp))
    return dict(version=revision(db),sites=list(sites.values()),target=TARGET)


def revision(db):
    return db.execute('SELECT version FROM charge_revision').fetchone()[0]


def promote(db,station,stamp):
    db.execute("""UPDATE charge_requests SET admitted=? WHERE id IN (
        SELECT id FROM charge_requests WHERE station=? AND admitted IS NULL ORDER BY id
        LIMIT (SELECT slots-count(q.admitted) FROM charge_sites s LEFT JOIN charge_requests q
        ON s.station=q.station WHERE s.station=? GROUP BY s.station))""",(stamp,station,station))
    db.execute('UPDATE charge_revision SET version=version+1')


def best_station(db,device,points,stamp):
    require(device['online'] and device['telemetry_fresh'],'智能安排需要设备在线并上报最新状态')
    choices=[]
    for site in energy_snapshot(db,stamp)['sites']:
        point=points.get(('station',site['id']))
        if not point or km(device,point)>10:
            continue
        arrival=stamp+ceil(km(device,point)*130)
        windows=[(r['start'],max(stamp+60,r['finish'])) for r in site['queue']]
        start=earliest_charging_start(arrival,duration(device['battery']),windows,site['slots'])
        choices.append((start,arrival,site['id']))
    require(choices,'附近没有已配置坐标的充电站，请手动选择')
    return min(choices)[2]


def plan_charges(snapshot,planner,used):
    """Schedule idle low-power units together. Existing and newly proposed bookings
    share each site's windows. An estimate never releases an actual reservation."""
    stamp=planner.stamp
    windows={s['id']:[(q['start'],max(stamp+60,q['finish'])) for q in s['queue']]
             for s in snapshot['sites']}
    idle=[d for d in planner.devices if d['id'] not in used and not d['order_id']
          and d['online'] and d['telemetry_fresh'] and not d.get('charge_station')
          and not d['charging'] and d['battery']<LOW_POWER]
    proposals=[]
    for d in sorted(idle,key=lambda d:(d['battery'],d['id'])):
        choices=[]
        for site in snapshot['sites']:
            name=site['id']
            point=planner.points.get(('station',name))
            if not point:
                continue
            distance=km(d,point)
            if distance>10 or d['battery']-distance*3<RESERVE:
                continue
            ready=stamp+ceil(distance*130)
            start=earliest_charging_start(ready,duration(d['battery']),windows[name],site['slots'])
            choices.append((start,ready,name))
        if not choices:
            continue
        start,ready,name=min(choices)
        finish=start+duration(d['battery'])
        # The queue admits in request order, even before the device physically plugs in.
        windows[name].append((start,finish))
        proposals.append(dict(device=d['id'],battery=d['battery'],station=name,
                              travel=ready-stamp,wait=start-ready,seconds=finish-stamp))
    return proposals


def enqueue(db,actor,device,station,stamp):
    db.execute('INSERT INTO charge_requests(device,station,created) VALUES(?,?,?)',
               (device,station,stamp))
    log(db,actor,'预约充电',f'{device} · {station}')
    promote(db,station,stamp)
    return dict(station=station,version=revision(db))


def change_charge(db,actor,body,planner,stamp):
    require(body.version==revision(db),'充电排队情况已更新，请刷新重试')
    station=body.station
    if body.action=='capacity':
        site=next((s for s in charge_sites(db) if s['id']==station),None)
        require(site and body.slots is not None,'请选择站点和充电位数量',422)
        require(body.slots>=site['used'],'充电位数量不能少于已占用数量')
        db.execute('UPDATE charge_sites SET slots=? WHERE station=?',(body.slots,station))
        log(db,actor,'调整充电位',f'{station} · {body.slots} 位')
    else:
        d=planner.fleet.get(body.device)
        require(d,'找不到设备',404)
        if body.action=='enqueue':
            require(not d['order_id'] and not d.get('charge_station'),'设备正执行任务或已预约')
            station=station or best_station(db,d,planner.points,stamp)
            require(db.execute('SELECT 1 FROM charge_sites WHERE station=?',(station,)).fetchone(),
                    '找不到充电站',404)
            return enqueue(db,actor,body.device,station,stamp)
        else:
            station=d.get('charge_station')
            require(station and not d['charging'],'请核对预约，充电中的设备需先上报结束充电')
            db.execute('DELETE FROM charge_requests WHERE device=?',(body.device,))
            log(db,actor,'取消充电预约',f'{body.device} · {station}')
    promote(db,station,stamp)
    return dict(station=station,version=revision(db))


def confirm_charge(db,device,battery,charging,stamp):
    if charging or battery<TARGET:
        return
    row=db.execute('SELECT station FROM charge_requests WHERE device=?',(device,)).fetchone()
    if row:
        db.execute('DELETE FROM charge_requests WHERE device=?',(device,))
        promote(db,row['station'],stamp)
        log(db,'系统','充电达标',f"{device} · {row['station']} · {battery}%")
