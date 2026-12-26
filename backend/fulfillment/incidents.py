"""Incident history, customer support and idempotent follow-up notes."""

from .store import log, now
from .views import describe_issue, incident_select
from .workflow import ISSUES, SUPPORT_KINDS, find_order, require


def history(db, issue):
    row = db.execute(incident_select() + 'FROM incidents WHERE id=?', (issue,)).fetchone()
    require(row, '找不到该异常', 404)
    events = db.execute(
        """SELECT actor,action,detail,at FROM events WHERE issue=? OR
                      id IN (SELECT review FROM advisor_signals WHERE issue=?) ORDER BY id""",
        (issue, issue),
    )
    return dict(describe_issue(row), history=[dict(e) for e in events])


def support_kinds(stage):
    if stage in ('pending', 'reserved', 'cancelled'):
        return []
    return ['complaint'] if stage == 'rejected' else list(SUPPORT_KINDS)


def open_support(db, actor, oid, body, message):
    order = find_order(db, actor, oid)
    existing = db.execute(
        """SELECT s.issue,s.message,i.kind FROM order_support s JOIN incidents i ON i.id=s.issue
                           WHERE s.order_id=? AND s.request_key=?""",
        (oid, body.request_key),
    ).fetchone()
    if existing:
        require(existing['kind'] == body.kind and existing['message'] == message, '重复提交的内容发生变化')
        return {'id': existing['issue']}
    require(body.kind in support_kinds(order['stage']), '当前订单不支持此申请')
    pending = db.execute(
        """SELECT 1 FROM order_support s JOIN incidents i ON i.id=s.issue
                          WHERE s.order_id=? AND i.closed IS NULL""",
        (oid,),
    ).fetchone()
    require(not pending, '已有待处理的申请，请刷新查看进展')
    issue = db.execute(
        """INSERT INTO incidents(kind,order_id,owner,status,opened)
                        VALUES(?,?,'调度值班','待处理',?)""",
        (body.kind, oid, now()),
    ).lastrowid
    db.execute(
        'INSERT INTO order_support(issue,order_id,request_key,message) VALUES(?,?,?,?)',
        (issue, oid, body.request_key, message),
    )
    log(db, actor['name'], '顾客提交' + ISSUES[body.kind], message, oid, issue)
    return {'id': issue}


def answer_support(db, actor, issue, body):
    reply = body.reply.strip()
    require(reply, '请填写给顾客的答复', 422)
    case = db.execute('SELECT order_id,reply FROM order_support WHERE issue=?', (issue,)).fetchone()
    require(case, '找不到该售后申请', 404)
    if case['reply']:
        require(case['reply'] == reply, '申请已有答复，请刷新查看')
        return {'id': issue}
    db.execute('UPDATE order_support SET reply=? WHERE issue=?', (reply, issue))
    db.execute(
        "UPDATE incidents SET owner=?,status='已关闭',closed=? WHERE id=?", (actor['name'], now(), issue)
    )
    log(db, actor['name'], '答复顾客', reply, case['order_id'], issue)
    return {'id': issue}


def note(db, actor, issue, body):
    row = db.execute('SELECT * FROM incidents WHERE id=?', (issue,)).fetchone()
    require(row, '找不到该异常', 404)
    detail = body.note.strip()
    require(detail, '请输入处理说明', 422)
    if body.request_key:
        saved = db.execute(
            """SELECT e.detail FROM note_receipts r JOIN events e ON e.id=r.event_id
                            WHERE r.issue=? AND r.actor=? AND r.request_key=?""",
            (issue, actor['name'], body.request_key),
        ).fetchone()
        if saved:
            require(saved['detail'] == detail, '该次提交的处理说明已变更，请重新确认')
            return {'id': issue}
    require(row['closed'] is None, '异常已关闭')
    db.execute(
        """UPDATE incidents SET owner=?,
        status=CASE WHEN status='待处理' THEN '处理中' ELSE status END WHERE id=?""",
        (actor['name'], issue),
    )
    event = log(db, actor['name'], '跟进异常', detail, row['order_id'], issue)
    if body.request_key:
        db.execute(
            'INSERT INTO note_receipts(issue,actor,request_key,event_id) VALUES(?,?,?,?)',
            (issue, actor['name'], body.request_key, event),
        )
    return {'id': issue}
