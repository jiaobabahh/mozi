"""Validate and apply decisions against the snapshot locked by the caller."""

import secrets

from .batch import batch_plan
from .charging import change_charge
from .dispatching import MODE_NAMES, Planner, latest_fix, policy, reconcile
from .routing import GOALS, RESERVE, energy_budget, km, route
from .store import log, now
from .workflow import companions, find_order, require


def set_policy(db, actor, body):
    current = policy(db)
    require(current['version'] == body.version, '派单模式已更新，请刷新')
    if body.mode != current['mode']:
        db.execute('UPDATE dispatch_policy SET mode=?,version=version+1 WHERE id=1', (body.mode,))
        log(db, actor['name'], '派单模式', MODE_NAMES[current['mode']] + ' → ' + MODE_NAMES[body.mode])
        reconcile(db, actor['name'])
    return policy(db)


def decisions(db):
    return [
        dict(r)
        for r in db.execute("""SELECT order_id,actor,action,detail,at FROM events
            WHERE action IN ('派单模式','分配任务','重新分配','人工接管','恢复调度',
                '调整模拟航线','预约充电','充电达标','取消充电预约','调整充电位','批准处置','驳回建议','全局调度')
            ORDER BY id DESC LIMIT 30""")
    ]


def commit_batch(db, actor, body, *, assign):
    stamp = now()
    planner = Planner(db, stamp)
    require(planner.policy['mode'] == 'recommend', '请在智能推荐模式下确认方案')
    plan, pairs = batch_plan(db, planner, stamp)
    require(
        plan['token'] and secrets.compare_digest(plan['token'], body.token),
        '批量方案已变化，请重新核对订单、设备和站位',
    )
    for order, item in pairs:
        assign(db, order, item, actor['name'], f'批量确认 {len(pairs)} 单', stamp)
    reconcile(db, actor['name'])
    return dict(count=len(pairs))


def manage_charge(db, actor, body):
    stamp = now()
    result = change_charge(db, actor['name'], body, Planner(db, stamp), stamp)
    reconcile(db, actor['name'])
    return result


def preview_route(db, actor, *, store, station, closed, oid):
    planner = Planner(db, now())
    fix = None
    weight = 500
    if oid:
        order = find_order(db, actor, oid)
        require(order['stage'] in ('queued', 'assigned', 'transit'), '当前订单已结束航线规划')
        store, station = order['store'], order['station']
        weight = planner.payload(order)
        if order['stage'] == 'transit':
            fix = latest_fix(db, oid)
    start = fix or planner.points.get(('store', store))
    end = planner.points.get(('station', station))
    options = [route(start, end, weight, g, closed, True) for g in GOALS]
    require(all(options), '需要已配置的本地配送点，且两点距离不超过 10 km')
    if oid and order['device']:
        device = planner.fleet[order['device']]
        if device['online'] and device['telemetry_fresh']:
            pickup = km(device, start) if order['stage'] == 'assigned' else 0
            for opt in options:
                opt['energy'] = energy_budget(device, opt, pickup)
    return dict(
        simulation=True,
        alternatives=options,
        closed=closed,
        weight_g=weight,
        reserve=RESERVE,
        version=order['version'] if oid else None,
        from_fix=bool(fix),
        fix_at=fix['at'] if fix else None,
    )


def choose_route(db, actor, oid, body):
    order = find_order(db, actor, oid)
    require(
        order['version'] == body.version and order['stage'] in ('queued', 'assigned', 'transit'),
        '订单已更新，请重新预览',
    )
    require(oid not in companions(db), '合送期间不允许单独调整航线')
    planner = Planner(db, now())
    fix = latest_fix(db, oid) if order['stage'] == 'transit' else None
    require(planner.planned(order, fix), '当前点位无法生成模拟航线')
    db.execute(
        """INSERT INTO order_routes(order_id,goal,closed) VALUES(?,?,?)
                ON CONFLICT(order_id) DO UPDATE SET goal=excluded.goal,closed=excluded.closed""",
        (oid, body.goal, body.closed),
    )
    db.execute('UPDATE orders SET version=version+1 WHERE id=?', (oid,))
    label = {'time': '最快', 'distance': '最短', 'energy': '节能'}[body.goal]
    closure = {'': '全部开放', 'direct': '直连关闭', 'eco': '经济线关闭', 'express': '快线关闭'}[
        body.closed
    ]
    log(db, actor['name'], '调整模拟航线', label + ' · ' + closure, oid)
    reconcile(db, actor['name'])
    return {'id': oid}


def candidates(db, actor, oid):
    order = find_order(db, actor, oid)
    require(order['stage'] in ('queued', 'assigned'), '订单不在待派或待接货阶段')
    return Planner(db, now()).compare(order)
