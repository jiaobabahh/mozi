"""Apply one order action, its paired delivery, audit entries and reconciliation atomically."""

import secrets
from uuid import uuid4

from .dispatching import (
    Planner,
    assign,
    attach_forecasts,
    begin_leg,
    reconcile,
    selection,
    sync_alerts,
)
from .incidents import support_kinds
from .lifecycle import TRANSITIONS, actions
from .store import log, now
from .workflow import ISSUES, companions, find_order, project_orders, require


def purchase(db, actor, body):
    existing = db.execute(
        'SELECT * FROM orders WHERE customer=? AND request_key=?', (actor['name'], body.request_key)
    ).fetchone()
    if existing:
        require(
            (existing['product'], existing['station'], existing['scheduled'])
            == (body.product, body.station, body.scheduled),
            '重复请求的订单内容发生变化',
        )
        return {'id': existing['id']}
    item = db.execute('SELECT * FROM products WHERE id=?', (body.product,)).fetchone()
    require(
        item and db.execute('SELECT 1 FROM stations WHERE id=?', (body.station,)).fetchone(),
        '请选择有效餐品和取餐站',
        422,
    )
    stamp = now()
    require(body.scheduled is None or body.scheduled > stamp, '预约时间须晚于当前时间', 422)
    oid = 'M' + uuid4().hex[:16].upper()
    db.execute(
        """INSERT INTO orders(id,customer,request_key,product,store,amount,station,scheduled,
               stage,created,changed) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (
            oid,
            actor['name'],
            body.request_key,
            item['id'],
            item['store'],
            item['price'],
            body.station,
            body.scheduled,
            'reserved' if body.scheduled else 'pending',
            stamp,
            stamp,
        ),
    )
    log(db, actor['name'], '预约下单' if body.scheduled else '客户下单', order=oid)
    return {'id': oid}


def change(db, actor, oid, body):
    sync_alerts(db)
    order = find_order(db, actor, oid)
    require(body.version == order['version'], '订单已更新，请刷新', 409)
    action = body.action
    stamp = now()
    require(action in actions(actor, order, stamp), '当前账号或订单状态不允许此操作', 403)
    if action in ('takeover', 'resume'):
        hold = action == 'takeover'
        db.execute('UPDATE orders SET manual_hold=?,version=version+1 WHERE id=?', (hold, oid))
        log(db, actor['name'], TRANSITIONS[action].event, order=oid)
    elif action == 'assign':
        _assign(db, actor, order, body, stamp)
    else:
        _advance(db, actor, order, body, stamp)
    reconcile(db, actor['name'])
    return {'id': oid}


def _assign(db, actor, order, body, stamp):
    plan = Planner(db, stamp).compare(order)
    if body.policy_version is not None or body.recommended:
        require(body.policy_version == plan['policy']['version'], '派单模式已更新，请重新选择')
    if body.recommended:
        require(body.device == plan['recommended'], '推荐已变化，请核对最新设备排名')
    item = selection(plan, body.device)
    assign(db, order, item, actor['name'], '采纳推荐' if body.recommended else '人工选择', stamp)


def _companion(db, actor, oid, body, stamp):
    if body.action not in ('load', 'record_load', 'arrive'):
        return None
    expected = companions(db).get(oid)
    require(
        expected == (body.companion.model_dump() if body.companion else None),
        '合送订单已变化，请重新核对本趟餐品',
    )
    if expected:
        sibling = find_order(db, actor, expected['id'])
        require(body.action in actions(actor, sibling, stamp), '合送任务状态已变化')
        return sibling


def _advance(db, actor, order, body, stamp):
    oid, action = order['id'], body.action
    transition = TRANSITIONS[action]
    stage, label = transition.target or order['stage'], transition.event
    detail = ''
    device, priority, code, reason = (order[k] for k in ('device', 'priority', 'code', 'reason'))
    reported = order['pickup_reported']
    sibling = _companion(db, actor, oid, body, stamp)
    if action in ('collect', 'undo_collect'):
        reported = int(action == 'collect')
        stamp = order['changed']
    if action == 'verify_pickup':
        supplied = body.pickup_code.strip().upper()
        require(
            supplied and supplied.isascii() and code and secrets.compare_digest(supplied, code),
            '取餐码不匹配，请核对订单和取餐码',
            422,
        )
        code = None
    if action == 'resolve_pickup':
        detail = body.reason.strip()
        require(detail, '请先确认餐品已取走，并记录核查依据', 422)
        code = None
    if action == 'reject':
        reason = detail = body.reason.strip()
        require(reason, '请填写拒单原因', 422)
    if action == 'priority':
        # A priority edit must not restart the wait for pickup.
        stamp = order['changed']
        priority = body.priority
        detail = ['普通', '优先', '紧急'][priority]
    if action == 'load':
        planner = Planner(db, stamp)
        current = planner.fleet[device]
        require(current['carrier'] == actor['scope'] and oid in current['order_ids'], '当前配送任务已变化')
        problem = planner.load_issue(order)
        require(not problem, problem)
    if action == 'record_load':
        detail = body.reason.strip()
        require(detail, '请填写接货核实情况及补录原因', 422)
    if action == 'handover':
        code = secrets.token_hex(3).upper()
    if action in ('load', 'record_load'):
        begin_leg(db, oid, stamp)
    if sibling:
        if action != 'arrive':
            begin_leg(db, sibling['id'], stamp)
            # Count co-delivery only after actual pickup, never from a proposed pairing.
            db.executemany(
                'INSERT INTO shared_loads VALUES(?,?)', [(oid, sibling['id']), (sibling['id'], oid)]
            )
        db.execute(
            'UPDATE orders SET stage=?,version=version+1,changed=? WHERE id=?',
            (stage, stamp, sibling['id']),
        )
        log(db, actor['name'], label, detail, sibling['id'])
    db.execute(
        """UPDATE orders SET stage=?,device=?,priority=?,code=?,reason=?,version=version+1,
                changed=?,pickup_reported=? WHERE id=?""",
        (stage, device, priority, code, reason, stamp, reported, oid),
    )
    log(db, actor['name'], label, detail, oid)


MILESTONES = {
    '客户下单': '已下单',
    '预约下单': '预约成功',
    '预约进入接单队列': '已通知商家',
    '重新分配': '已调整配送安排',
    **{rule.event: rule.milestone for rule in TRANSITIONS.values() if rule.milestone},
}


def progress(db, actor, oid):
    order = find_order(db, actor, oid)
    events = db.execute(
        'SELECT at,action FROM events WHERE order_id=? AND issue IS NULL ORDER BY id', (oid,)
    )
    milestones = [
        {'at': e['at'], 'label': MILESTONES[e['action']]} for e in events if e['action'] in MILESTONES
    ]
    cases = [
        dict(row, label=ISSUES[row['kind']])
        for row in db.execute(
            """SELECT i.id,i.kind,i.opened,i.closed,s.message,s.reply FROM order_support s
            JOIN incidents i ON i.id=s.issue WHERE s.order_id=? ORDER BY i.id DESC""",
            (oid,),
        )
    ]
    options = [] if any(c['closed'] is None for c in cases) else support_kinds(order['stage'])
    stamp = now()
    projected = project_orders(db, actor, [order], stamp)
    attach_forecasts(db, projected, 'customer', stamp)
    return {'order': projected[0], 'milestones': milestones, 'support': cases, 'support_kinds': options}


def history(db, oid):
    require(db.execute('SELECT 1 FROM orders WHERE id=?', (oid,)).fetchone(), '找不到该订单', 404)
    return [
        dict(row)
        for row in db.execute(
            'SELECT actor,action,detail,at FROM events WHERE order_id=? ORDER BY id', (oid,)
        )
    ]
