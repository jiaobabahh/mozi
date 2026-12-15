"""Read-only operational reporting. Calendar days and hour bins use Beijing time."""
from .geography import geography
from .routing import route
from .workflow import require, resources

DAY=86400
ARCHIVE_SIZE=6


def midnight(stamp):
    return stamp-(stamp+8*3600)%DAY


def operations(db,stamp,days,station,page,*,example_geo=None):
    devices,stations=resources(db,stamp)
    require(not station or any(s['id']==station for s in stations),'找不到取餐站',422)
    start=midnight(stamp)-(days-1)*DAY
    stores=[r[0] for r in db.execute('SELECT DISTINCT store FROM products')]
    geo=example_geo or geography(stores,stations)
    points={(p['field'],p['name']):p for p in geo['sites']}
    # Keep the map at network scale when a station is selected.
    counts=dict(db.execute('SELECT station,count(*) FROM orders WHERE created BETWEEN ? AND ? GROUP BY station',
                           (start,stamp)))
    sites=[dict(s,orders=counts.get(s['id'],0),point=points.get(('station',s['id']))) for s in stations]
    sites.sort(key=lambda s:(-s['orders'],s['id']))
    where='o.created BETWEEN ? AND ?'+(' AND o.station=?' if station else '')
    args=(start,stamp,station) if station else (start,stamp)
    hours=[0]*24
    for hour,count in db.execute(f"""SELECT ((o.created+28800)%86400)/3600,count(*) FROM orders o
                                    WHERE {where} GROUP BY 1""",args):
        hours[hour]=count
    summary=outcomes(db,where,args,points)
    archive=history(db,where,args,page)
    return dict(scenario='live',days=days,start=start,station=station,tiles=geo['tiles'],demo=geo['demo'],
                sites=sites,hours=hours,summary=summary,forecast=forecast(db,stamp,devices,sites),**archive)


def forecast(db,stamp,devices,sites):
    """Next four 15-minute windows. Scheduled orders replace, never train, booked demand."""
    start=stamp-stamp%60
    first=db.execute('SELECT min(created) FROM orders').fetchone()[0]
    samples=min(7,max(0,(start-first)//DAY)) if first is not None else 0
    history={s['id']:[0]*4 for s in sites}
    for day in range(1,samples+1):
        at=start-day*DAY
        for name,index,n in db.execute("""SELECT station,(created-?)/900,count(*) FROM orders
                WHERE created>=? AND created<? AND scheduled IS NULL AND stage NOT IN ('cancelled','rejected')
                GROUP BY 1,2""",(at,at,at+3600)):
            history[name][index]+=n
    pending={s['id']:[0]*4 for s in sites}
    waiting={}
    for name,index,n in db.execute("""SELECT station,
            CASE WHEN stage='reserved' AND scheduled>? THEN (scheduled-?)/900 ELSE -1 END,count(*)
            FROM orders WHERE stage IN ('pending','preparing','queued') OR (stage='reserved' AND scheduled<?)
            GROUP BY 1,2""",(stamp,start,start+3600)):
        if index<0:
            waiting[name]=n
        else:
            pending[name][index]=n
    backlog=sum(waiting.values())
    available=sum(d['available'] and d['telemetry_fresh'] for d in devices)
    slots=[]
    for site in sites:
        site.update(demand=[],backlog=waiting.get(site['id'],0))
    for i in range(4):
        # Round once for the entire network. Largest remainders distribute whole jobs.
        base=samples or 1
        predicted=(sum(h[i] for h in history.values())+base//2)//base
        shares={name:h[i]//base for name,h in history.items()}
        ranked=sorted(shares,key=lambda name:(-(history[name][i]%base),name))
        for name in ranked[:predicted-sum(shares.values())]:
            shares[name]+=1
        reserved=sum(h[i] for h in pending.values())
        for site in sites:
            name=site['id']
            site['demand'].append(shares[name]+pending[name][i])
        # Size extra shifts to clear each window on time. Do not count busy aircraft as free.
        need=predicted+reserved+(backlog if i==0 else 0)
        slots.append(dict(at=start+900*i,predicted=predicted,reserved=reserved,need=need,gap=max(0,need-available)))
    return dict(samples=samples,available=available,backlog=backlog,slots=slots)


def outcomes(db,where,args,points):
    # Aggregate by lane inputs. Rebuild each distinct modeled delivery leg only once.
    query=f"""WITH lifecycle AS (
        SELECT o.id,o.store,o.station,o.stage,r.goal,r.closed,r.due,
            CASE WHEN pair.order_id IS NULL THEN w.grams ELSE w.grams+other.grams END grams,
            CASE WHEN pair.order_id IS NULL THEN 1 ELSE 2 END parcels,
            min(e.at) FILTER (WHERE e.action='配送到站') arrived,
            min(e.at) FILTER (WHERE e.action IN ('配送方接货','调度补录接货')) loaded
        FROM orders o INDEXED BY orders_created LEFT JOIN order_routes r ON r.order_id=o.id
        LEFT JOIN parcel_weights w ON w.product=o.product
        LEFT JOIN shared_loads pair ON pair.order_id=o.id
        LEFT JOIN orders peer ON peer.id=pair.companion
        LEFT JOIN parcel_weights other ON other.product=peer.product
        LEFT JOIN events e ON e.order_id=o.id AND e.action IN ('配送到站','配送方接货','调度补录接货')
        WHERE {where} GROUP BY o.id)
        SELECT store,station,grams,goal,closed,parcels,count(*) total,count(arrived) arrivals,
            count(*) FILTER (WHERE stage IN ('cancelled','rejected')) cancelled,
            count(*) FILTER (WHERE arrived>=loaded) durations,
            sum(arrived-loaded) FILTER (WHERE arrived>=loaded) seconds,
            count(due) FILTER (WHERE arrived IS NOT NULL) timed,
            count(*) FILTER (WHERE arrived<=due+60) on_time
        FROM lifecycle GROUP BY store,station,grams,goal,closed,parcels"""
    stats=dict(orders=0,cancelled=0,arrived=0,durations=0,timed=0,on_time=0,modeled=0)
    duration=energy=0
    for row in db.execute(query,args):
        stats['orders']+=row['total']
        stats['arrived']+=row['arrivals']
        for key in ('cancelled','durations','timed','on_time'):
            stats[key]+=row[key]
        duration+=row['seconds'] or 0
        if row['arrivals'] and row['grams'] and row['goal']:
            leg=route(points.get(('store',row['store'])),points.get(('station',row['station'])),
                      row['grams'],row['goal'],row['closed'])
            if leg:
                energy+=row['arrivals']*leg['cost_pct']/row['parcels']
                stats['modeled']+=row['arrivals']
    return dict(stats,seconds=round(duration/stats['durations']) if stats['durations'] else None,
                energy=round(energy/stats['modeled'],1) if stats['modeled'] else None)


def history(db,where,args,page):
    eligible=f"""FROM orders o INDEXED BY orders_created WHERE {where} AND o.stage IN ('arrived','ready','collected')
                 AND EXISTS (SELECT 1 FROM position_reports p WHERE p.order_id=o.id)"""
    total=db.execute('SELECT count(*) '+eligible,args).fetchone()[0]
    page=min(page,max(1,(total+ARCHIVE_SIZE-1)//ARCHIVE_SIZE))
    # Only count reports and look up arrival times for the selected page.
    rows=db.execute(f"""WITH visible AS MATERIALIZED (
        SELECT o.id,o.device,o.store,o.station,o.created {eligible}
        ORDER BY o.created DESC,o.id LIMIT ? OFFSET ?)
        SELECT o.*,
        (SELECT count(*) FROM position_reports p WHERE p.order_id=o.id) points,
        (SELECT min(at) FROM events e INDEXED BY events_order WHERE e.order_id=o.id AND e.action='配送到站') arrived
        FROM visible o ORDER BY o.created DESC,o.id""",(*args,ARCHIVE_SIZE,(page-1)*ARCHIVE_SIZE))
    return dict(archive=[dict(row) for row in rows],total=total,page=page,page_size=ARCHIVE_SIZE)
