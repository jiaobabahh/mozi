"""Carrier reports and bounded, leg-aware dispatch track reads."""

from .charging import confirm_charge
from .dispatching import reconcile
from .store import now
from .workflow import find_order, manually_offline, require


def positions(db, actor, oid):
    find_order(db, actor, oid)
    rows = db.execute(
        """SELECT device,latitude,longitude,altitude_m,at,
                       (SELECT max(after_report) FROM track_breaks b
                        WHERE b.order_id=p.order_id AND b.after_report<p.id) AS leg
                       FROM position_reports p WHERE order_id=? ORDER BY id DESC LIMIT 200""",
        (oid,),
    ).fetchall()
    return [dict(r) for r in reversed(rows)]


def report(db, actor, device, body):
    row = db.execute('SELECT * FROM devices WHERE id=? AND carrier=?', (device, actor['scope'])).fetchone()
    require(row, '找不到该设备', 404)
    stamp = now()
    telemetry = body.action == 'telemetry'
    status = (body.battery, body.max_payload_g, body.charging)
    if telemetry:
        require(
            None not in status and body.latitude is not None and body.longitude is not None,
            '请完整填写坐标、电量、最大载荷和充电状态',
            422,
        )
    else:
        require(all(v is None for v in status), '设备状态请使用完整状态上报', 422)
    if body.action in ('position', 'heartbeat', 'telemetry'):
        require(not manually_offline(row), '设备已主动下线，请先明确执行设备上线')
    if any(v is not None for v in (body.longitude, body.latitude, body.altitude_m)):
        require(
            body.action in ('position', 'telemetry')
            and body.longitude is not None
            and body.latitude is not None,
            '位置上报须同时填写经度和纬度',
            422,
        )
        tasks = [
            r[0]
            for r in db.execute(
                """SELECT id FROM orders WHERE device=?
                 AND stage IN ('assigned','transit','arrived')""",
                (device,),
            )
        ]
        require(
            body.order_id in tasks or (telemetry and not tasks and body.order_id is None),
            '设备关联订单已变化，请刷新后再上报',
        )
        require(body.altitude_m is None or tasks, '离地高度仅随当前配送任务的坐标记录', 422)
        for oid in tasks:
            db.execute(
                'INSERT INTO position_reports(order_id,device,latitude,longitude,at,altitude_m) VALUES(?,?,?,?,?,?)',
                (oid, device, body.latitude, body.longitude, stamp, body.altitude_m),
            )
        db.execute(
            """INSERT INTO device_status(device,latitude,longitude,fix_at) VALUES(?,?,?,?)
                    ON CONFLICT(device) DO UPDATE SET latitude=excluded.latitude,
                    longitude=excluded.longitude,fix_at=excluded.fix_at""",
            (device, body.latitude, body.longitude, stamp),
        )
        if telemetry:
            db.execute(
                """UPDATE device_status SET battery=?,max_payload_g=?,charging=?,telemetry_at=?
                        WHERE device=?""",
                (*status, stamp, device),
            )
            confirm_charge(db, device, body.battery, body.charging, stamp)
    if body.action == 'offline':
        db.execute('UPDATE device_status SET telemetry_at=NULL WHERE device=?', (device,))
    db.execute(
        'UPDATE devices SET enabled=?, heartbeat=?, position_at=? WHERE id=?',
        (
            int(body.action != 'offline'),
            stamp,
            stamp if body.action in ('position', 'telemetry') else row['position_at'],
            device,
        ),
    )
    reconcile(db, actor['name'])
    return {'id': device}
