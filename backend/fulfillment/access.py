"""Resolve identities and issue scoped sessions inside the caller's transaction."""

import secrets
from uuid import uuid4

from .store import digest, now
from .workflow import require


def identify(db, auth, roles=None, *, access_code_only=False):
    scheme, _, key = auth.partition(' ')
    require(scheme == 'Bearer' and key, '请使用有效的账号访问码', 401)
    if key.startswith('ws.'):
        require(not access_code_only, '请输入账号访问码', 401)
        row = db.execute(
            """SELECT a.name,a.role,a.scope,a.digest FROM web_sessions w
            JOIN actors a ON a.digest=w.actor_digest WHERE w.digest=? AND w.expires>?
            AND NOT EXISTS (SELECT 1 FROM suspended_actors WHERE actor=a.name)""",
            (digest(key), now()),
        ).fetchone()
    else:
        row = db.execute(
            """SELECT name,role,scope,digest FROM actors WHERE digest=?
                          AND NOT EXISTS (SELECT 1 FROM suspended_actors WHERE actor=actors.name)""",
            (digest(key),),
        ).fetchone()
    require(row is not None, '访问码无效或会话已过期，请重新登录', 401)
    require(roles is None or row['role'] in roles, '此账号没有该入口的权限', 403)
    return row


PORTALS = {
    'customer': ('customer',),
    'partner': ('merchant', 'station', 'carrier'),
    'dispatch': ('dispatch', 'observer'),
}


def destination(actor):
    portal = next(name for name, roles in PORTALS.items() if actor['role'] in roles)
    return {'portal': portal, 'name': actor['name']}


def issue_session(db, actor):
    session = 'ws.' + secrets.token_urlsafe(32)
    db.execute('DELETE FROM web_sessions WHERE expires<=?', (now(),))
    db.execute(
        'INSERT INTO web_sessions VALUES(?,?,?)', (digest(session), actor['digest'], now() + 8 * 3600)
    )
    return dict(destination(actor), session=session)


def revoke_session(db, authorization):
    scheme, _, key = authorization.partition(' ')
    if scheme == 'Bearer':
        db.execute('DELETE FROM web_sessions WHERE digest=?', (digest(key),))


def wechat_session(db, subject):
    binding = db.execute('SELECT actor FROM wechat_identities WHERE subject=?', (subject,)).fetchone()
    if binding:
        name = binding['actor']
    else:
        name = '微信顾客' + uuid4().hex[:12]
        db.execute(
            "INSERT INTO actors(name,role,scope,digest) VALUES(?,'customer','',?)",
            (name, digest(secrets.token_urlsafe(32))),
        )
        db.execute('INSERT INTO wechat_identities VALUES(?,?)', (subject, name))
    actor = db.execute(
        """SELECT name,role,digest FROM actors WHERE name=? AND role='customer'
                      AND NOT EXISTS (SELECT 1 FROM suspended_actors WHERE actor=actors.name)""",
        (name,),
    ).fetchone()
    require(actor, '该顾客账号暂不可用', 403)
    return issue_session(db, actor)
