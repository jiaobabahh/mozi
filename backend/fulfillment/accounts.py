"""Manage staff from the database host. No role assignment endpoint is exposed."""
import argparse
import os
import secrets
from pathlib import Path

from .store import digest, initialize, now, transaction

SCOPES = {
    'merchant': 'SELECT 1 FROM products WHERE store=?',
    'carrier': 'SELECT 1 FROM devices WHERE carrier=?',
    'station': 'SELECT 1 FROM stations WHERE id=?',
}
STAFF = (*SCOPES,'dispatch','observer')


def validate(db, role, scope):
    if role not in STAFF:
        raise ValueError('仅可设置工作人员角色')
    if role in SCOPES:
        if not db.execute(SCOPES[role],(scope,)).fetchone():
            raise ValueError('请指定已登记的门店、配送方或取餐站')
    elif scope:
        raise ValueError('调度和观察员不使用门店、配送方或站点范围')


def provision(name, role, scope='', output=None):
    if not name.strip() or name!=name.strip() or not name.isprintable() or len(name)>60:
        raise ValueError('请使用有效的账号名称')
    key=secrets.token_urlsafe(32)
    with transaction() as db:
        validate(db,role,scope)
        if db.execute('SELECT 1 FROM actors WHERE name=?',(name,)).fetchone():
            raise ValueError('账号名称已使用')
        db.execute('INSERT INTO actors(name,role,scope,digest) VALUES(?,?,?,?)',(name,role,scope,digest(key)))
        if output is not None:
            with open(output,'x',encoding='utf8',opener=lambda p,f:os.open(p,f,0o600)) as file:
                file.write(key)
    return key


def set_access(name, operation, role=None, scope=''):
    with transaction() as db:
        actor=db.execute('SELECT role,digest FROM actors WHERE name=?',(name,)).fetchone()
        if not actor:
            raise ValueError('账号不存在')
        if operation=='suspend':
            db.execute('INSERT OR IGNORE INTO suspended_actors VALUES(?,?)',(name,now()))
        elif operation=='enable':
            db.execute('DELETE FROM suspended_actors WHERE actor=?',(name,))
        elif operation=='assign':
            if actor['role'] not in STAFF:
                raise ValueError('顾客身份不能转为工作人员')
            validate(db,role,scope)
            db.execute('UPDATE actors SET role=?,scope=? WHERE name=?',(role,scope,name))
        else:
            raise ValueError('无效操作')
        db.execute('DELETE FROM web_sessions WHERE actor_digest=?',(actor['digest'],))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='op',required=True)
    commands.add_parser('list')
    for op in ('create','assign','suspend','enable'):
        command=commands.add_parser(op)
        command.add_argument('name')
        if op in ('create','assign'):
            command.add_argument('--role',choices=STAFF,required=True)
            command.add_argument('--scope',default='')
        if op=='create':
            command.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    initialize()
    try:
        if args.op=='list':
            with transaction(write=False) as db:
                for row in db.execute("""SELECT a.name,a.role,a.scope,s.suspended_at FROM actors a
                          LEFT JOIN suspended_actors s ON a.name=s.actor ORDER BY a.role,a.name"""):
                    print(row['name'],row['role'],row['scope'],'已停用' if row['suspended_at'] else '正常')
        elif args.op=='create':
            provision(args.name,args.role,args.scope,args.output)
            print('已创建账号，访问码已写入指定的新文件，请单独保管。')
        else:
            set_access(args.name,args.op,getattr(args,'role',None),getattr(args,'scope',''))
            print('账号已更新，相关会话已失效。')
    except (OSError,ValueError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
