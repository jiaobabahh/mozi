"""Snapshot queries. Queue, order archive and incident archive share the same actor scope."""
from .workflow import ISSUES, ORDER_FROM, ORDER_SELECT, project_orders, scope

PAGE_SIZE = 10
PREVIEW_SIZE = 3
PARTNER_TABS = {
    'merchant': [
        ('pending','待接单',('pending',)), ('preparing','备餐中',('preparing',)),
        ('queued','待配送',('queued',)), ('out','已派出',('assigned','transit','arrived','ready')),
        ('reserved','预约',('reserved',)), ('finished','历史',('collected','rejected','cancelled')),
    ],
    'station': [
        ('arrived','待交接',('arrived',)), ('ready','待核验',('ready',)),
        ('incoming','在途',('assigned','transit')), ('finished','历史',('collected',)),
    ],
    'carrier': [('all','当前任务',('assigned','transit','arrived'))],
}
FINISHED = "o.stage IN ('collected','rejected','cancelled')"
PHASES = {
    'all':'1', 'current':f'NOT ({FINISHED})', 'finished':FINISHED,
    'active':"o.stage IN ('assigned','transit','arrived')",
    'backlog':"o.stage IN ('pending','preparing','queued')",
    'queued':"o.stage='queued'", 'ready':"o.stage='ready'",
    'pending':"o.stage='pending'", 'preparing':"o.stage='preparing'", 'reserved':"o.stage='reserved'",
    'arrived':"o.stage='arrived'", 'incoming':"o.stage IN ('assigned','transit')",
    'out':"o.stage IN ('assigned','transit','arrived','ready')",
}


def page_slice(total, page):
    current = min(page, max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE))
    return current, (current - 1) * PAGE_SIZE


def daily_view(db, stamp):
    # The local trial reports calendar days in China Standard Time.
    start=stamp-(stamp+8*3600)%86400
    hours=1+(stamp-start)//3600
    placed=[0]*hours
    picked=[0]*hours
    for hour,count in db.execute("""SELECT (created-?)/3600,count(*) FROM orders
            WHERE created BETWEEN ? AND ? GROUP BY 1""",(start,start,stamp)):
        placed[hour]=count
    for hour,count in db.execute("""SELECT (changed-?)/3600,count(*) FROM orders
            WHERE stage='collected' AND changed BETWEEN ? AND ? GROUP BY 1""",(start,start,stamp)):
        picked[hour]=count
    cancelled=db.execute("""SELECT count(*) FROM orders WHERE stage='cancelled'
                           AND changed BETWEEN ? AND ?""",(start,stamp)).fetchone()[0]
    delivery=db.execute("""SELECT avg(arrival.at-load.at) FROM events arrival JOIN events load
        ON arrival.order_id=load.order_id AND load.action IN ('配送方接货','调度补录接货')
        WHERE arrival.action='配送到站' AND arrival.at BETWEEN ? AND ? AND arrival.at>=load.at""",(start,stamp)).fetchone()[0]
    pending=db.execute("""SELECT count(*) FROM incidents WHERE kind IN ('complaint','refund')
                          AND closed IS NULL""").fetchone()[0]
    return dict(collected=sum(picked),cancelled=cancelled,placed_by_hour=placed,picked_by_hour=picked,
                delivery_seconds=delivery,support_open=pending)


def active_tracks(db):
    # Indexed tail per active job. Never include a device's previous assignments or the archive.
    tracks={}
    rows=db.execute(f"""SELECT p.order_id,p.device,p.latitude,p.longitude,p.at,
        (SELECT max(after_report) FROM track_breaks WHERE order_id=o.id) AS leg
        FROM orders o JOIN position_reports p ON p.id IN (
          SELECT r.id FROM position_reports r WHERE r.order_id=o.id AND r.device=o.device
          AND r.id>coalesce((SELECT max(after_report) FROM track_breaks WHERE order_id=o.id),0)
          ORDER BY r.id DESC LIMIT 32
        ) WHERE {PHASES['active']} ORDER BY p.id""")
    for row in rows:
        point=dict(row)
        oid=point.pop('order_id')
        tracks.setdefault(oid,[]).append(point)
    return tracks


def dispatch_overview(db, actor):
    # Detail rows only for the three queue previews and devices currently on a trip.
    routes=[dict(r) for r in db.execute("""SELECT store,station,count(*) AS waiting FROM orders
        WHERE stage='queued' GROUP BY store,station ORDER BY store,station""")]
    queued=sum(r['waiting'] for r in routes)
    waiting=db.execute("SELECT count(*) FROM orders WHERE stage IN ('pending','preparing')").fetchone()[0]
    rows=db.execute(f"""{ORDER_SELECT} WHERE o.stage='queued'
                        ORDER BY o.priority DESC,o.created,o.id LIMIT ?""",(PREVIEW_SIZE,)).fetchall()
    rows.extend(db.execute(f"{ORDER_SELECT} WHERE {PHASES['active']} ORDER BY o.id"))
    return dict(orders=project_orders(db,actor,rows), tracks=active_tracks(db), routes=routes, backlog=queued+waiting,
                queued_count=queued, page=1, page_size=PAGE_SIZE)


def order_view(db, actor, portal, screen, phase, page, q, oid, store, station):
    where, args = scope(actor)
    counts = {}
    if portal == 'partner':
        counts = dict(db.execute(f'SELECT o.stage,count(*) {ORDER_FROM} WHERE {where} GROUP BY o.stage',args))
    archive = sum(counts.get(stage,0) for stage in ('collected','rejected','cancelled'))
    if portal == 'dispatch' and screen == 'incidents':
        return dict(orders=[],total=0,page=1,page_size=PAGE_SIZE)
    if portal == 'dispatch' and screen != 'tasks':
        phase = 'active' if screen == 'resources' else 'current'
    inbox = portal=='partner' and screen=='tasks'
    extra = {}
    if inbox:
        groups=PARTNER_TABS[actor['role']]
        tabs=[dict(id=key,title=title,count=sum(counts.get(s,0) for s in stages))
              for key,title,stages in groups]
        if phase=='current' or (phase=='all' and actor['role']!='carrier'):
            phase=next((t['id'] for t in tabs if t['count'] and t['id']!='finished'),tabs[0]['id'])
        stages=next((stages for key,_,stages in groups if key==phase),())
        where+=' AND o.stage IN ('+','.join('?' for _ in stages)+')' if stages else ' AND 0'
        args.extend(stages)
        extra=dict(tab=phase,tabs=tabs)
    else:
        if portal == 'partner' and phase == 'all':
            phase = 'current'
        where += ' AND ' + PHASES[phase]
    if portal == 'dispatch' and screen == 'tasks':
        for column,value in [('o.id',oid),('o.store',store),('o.station',station)]:
            if value:
                where += f' AND {column}=?'
                args.append(value)
        if q:
            fields = ('o.id','o.store','o.station','o.device','p.name','dev.carrier')
            where += ' AND (' + ' OR '.join(f'instr(lower({c}),lower(?))' for c in fields) + ')'
            args.extend([q]*len(fields))
    if portal == 'customer' or phase == 'finished':
        sort='o.changed DESC,o.rowid DESC'
    else:
        sort=f'{FINISHED},o.priority DESC,o.created,o.id'
    query = f'{ORDER_SELECT} WHERE {where} ORDER BY {sort}'
    paged = portal == 'customer' or screen == 'tasks' or phase == 'finished'
    if paged:
        total = (sum(counts.get(s,0) for s in stages) if inbox else
                 db.execute(f'SELECT count(*) {ORDER_FROM} WHERE {where}',args).fetchone()[0])
        page, offset = page_slice(total,page)
        query += ' LIMIT ? OFFSET ?'
        args.extend([PAGE_SIZE,offset])
    rows = db.execute(query,args).fetchall()
    return dict(orders=project_orders(db,actor,rows),total=total if paged else len(rows),
                page=page if paged else 1,page_size=PAGE_SIZE,archive_count=archive,stage_counts=counts,**extra)


def incident_view(db, screen, status, page, q, compact=False):
    if compact and screen=='overview':
        opened,pending=db.execute("""SELECT count(*),count(*) FILTER (WHERE status='待处理')
                                     FROM incidents WHERE closed IS NULL""").fetchone()
        rows=db.execute('SELECT * FROM incidents WHERE closed IS NULL ORDER BY id DESC LIMIT ?',(PREVIEW_SIZE,))
        return dict(incidents=[dict(r,label=ISSUES[r['kind']]) for r in rows],open_count=opened,unhandled_count=pending)
    opened = db.execute('SELECT count(*) FROM incidents WHERE closed IS NULL').fetchone()[0]
    where, args = 'closed IS NULL', []
    if compact and screen=='resources':
        where+=' AND device IS NOT NULL'
    if screen == 'incidents':
        if status == 'closed':
            where = 'closed IS NOT NULL'
        elif status == 'all':
            where = '1'
        elif status == 'support':
            where += " AND kind IN ('complaint','refund')"
        elif status != 'open':
            where += ' AND status=?'
            args.append(status)
        if q:
            fields = ('order_id','device','owner')
            predicates = [f'instr(lower({c}),lower(?))' for c in fields]
            args.extend([q]*len(fields))
            for kind,label in ISSUES.items():
                if q in label:
                    predicates.append('kind=?')
                    args.append(kind)
            for kind,label in [('fleet','运力已恢复，等待分配'),('capacity','站点已有余位，等待分配')]:
                if q in label:
                    predicates.append("(status='等待分配' AND kind=?)")
                    args.append(kind)
            where += ' AND ('+' OR '.join(predicates)+')'
    sql = f'FROM incidents WHERE {where}'
    query = 'SELECT * '+sql+' ORDER BY closed IS NULL DESC,id DESC'
    total = opened
    if screen == 'incidents':
        total = db.execute('SELECT count(*) '+sql,args).fetchone()[0]
        page, offset = page_slice(total,page)
        query += ' LIMIT ? OFFSET ?'
        args.extend([PAGE_SIZE,offset])
    elif screen == 'tasks':
        return dict(incidents=[],open_count=opened,incident_total=opened)
    rows = [dict(r,label=ISSUES[r['kind']]) for r in db.execute(query,args)]
    return dict(incidents=rows,incident_total=total,incident_page=page,open_count=opened)
