"""Order and device matching under pickup capacity constraints."""
import json
from heapq import heappop, heappush

from .store import digest

QUEUE_WARN=480
QUEUE_LIMIT=600


def queue_order(stamp):
    # Earlier readiness wins ties. One priority level is worth five minutes.
    return (f"o.manual_hold, (o.priority*300-o.changed + "
            f"CASE WHEN o.changed<={int(stamp)-QUEUE_WARN} THEN 180 ELSE 0 END) DESC,"
            "o.changed,o.created,o.id")


def optimize(rows,free):
    """Min-cost maximum flow. Rerouting an earlier pair can free a scarce device."""
    graph=[]
    def node():
        graph.append([])
        return len(graph)-1

    def connect(u,v,capacity,cost):
        # Residual edges refer to each other by index. Costs are integers (tenths of a point).
        edge=[v,len(graph[v]),capacity,cost]
        graph[u].append(edge)
        graph[v].append([u,len(graph[u])-1,0,-cost])
        return edge

    source,sink=node(),node()
    stations={name:node() for name in free}
    fleet={name:node() for name in sorted({item['id'] for _,options in rows for item in options})}
    for name,index in stations.items():
        connect(source,index,free[name],0)
    for index in fleet.values():
        connect(index,sink,1,0)
    arcs=[]
    # First serve as many jobs as possible, then minimize the sum of queue ranks,
    # then maximize the total adjusted score. This factor dominates any score difference.
    factor=1200*len(fleet)+1
    for rank,(order,options) in enumerate(rows):
        job=node()
        connect(stations[order['station']],job,1,rank*factor)
        for item in options:
            edge=connect(job,fleet[item['id']],1,1000-round(item['score']*10))
            arcs.append((edge,order,item))

    # Nonnegative reduced costs allow Dijkstra even after adding reverse edges.
    potential=[0]*len(graph)
    while True:
        distance=[float('inf')]*len(graph)
        previous=[None]*len(graph)
        distance[source]=0
        queue=[(0,source)]
        while queue:
            cost,u=heappop(queue)
            if cost!=distance[u]:
                continue
            for i,(v,_,capacity,price) in enumerate(graph[u]):
                if not capacity:
                    continue
                new=cost+price+potential[u]-potential[v]
                if new<distance[v]:
                    distance[v]=new
                    previous[v]=(u,i)
                    heappush(queue,(new,v))
        if previous[sink] is None:
            break
        for index,d in enumerate(distance):
            if d!=float('inf'):
                potential[index]+=d
        v=sink
        while v!=source:
            u,i=previous[v]
            edge=graph[u][i]
            edge[2]-=1
            graph[v][edge[1]][2]+=1
            v=u
    return [(order,item) for edge,order,item in arcs if edge[2]==0]


def sequential_matches(rows,free):
    slots=free.copy()
    taken=set()
    pairs=[]
    for order,options in rows:
        if not slots[order['station']]:
            continue
        for item in options:
            if item['id'] not in taken:
                slots[order['station']]-=1
                taken.add(item['id'])
                pairs.append((order,item))
                break
    return pairs


def batch_plan(db,planner,stamp,*,candidates=None):
    """Compute once for preview, transaction revalidation or automatic assignment."""
    free={key:max(0,s['capacity']-s['load']) for key,s in planner.stations.items()}
    waiting={key:0 for key in free}
    held=total=late=warning=0
    rows,preview=[],[]
    groups={}
    enabled=planner.policy['mode']!='manual'
    sql="SELECT o.* FROM orders o WHERE o.stage='queued' ORDER BY "+queue_order(stamp)
    for order in db.execute(sql):
        total+=1
        age=max(0,stamp-order['changed'])
        late+=int(age>=QUEUE_LIMIT)
        warning+=int(QUEUE_WARN<=age<QUEUE_LIMIT)
        station=order['station']
        if order['manual_hold']:
            held+=1
            continue
        waiting[station]+=1
        pref=planner.settings.get(order['id'],{})
        key=(order['product'],order['store'],station,pref.get('goal','time'),pref.get('closed',''))
        if key not in groups:
            options=[]
            if not enabled:
                reason='手动模式，请逐单分配'
            elif not free[station]:
                reason='取餐位已满，等待核验释放'
            else:
                compared=planner.compare(order)['devices']
                options=[item for item in compared if item['score'] is not None]
                reason='、'.join(list(dict.fromkeys(item['reason'] for item in compared))[:2]) or '尚未登记设备'
                if options:
                    reason='运力或取餐位优先用于其他订单'
            groups[key]=[options,reason,0]
        options,reason,count=groups[key]
        # Equivalent orders share all eligible edges. Later copies cannot beat earlier
        # copies, and no group can use more than its station or eligible fleet allows.
        if count<min(free[station],len(options)*(2 if candidates is not None else 1)):
            if candidates is not None:
                candidates.append((order,options))
            if count<len(options):
                rows.append((order,options))
            groups[key][2]+=1
        if len(preview)<len(planner.devices)+5:
            preview.append(dict(order_id=order['id'],station=station,store=order['store'],reason=reason,
                                minutes=age//60,priority=order['priority']))

    pairs=optimize(rows,free) if rows else []
    matches=[]
    eligible={row['id']:len(options) for row,options in rows}
    picked=set()
    for order,item in pairs:
        picked.add(order['id'])
        matches.append(dict(order_id=order['id'],version=order['version'],store=order['store'],
            station=order['station'],device=item['id'],priority=order['priority'],
            minutes=max(0,stamp-order['changed'])//60,score=item['score'],seconds=item['seconds'],
            arrival=item['energy']['arrival_pct'],recent=item['recent'],reason=item['reason'],
            eligible=eligible[order['id']],weight_g=planner.weights[order['product']],
            payload_g=item['max_payload_g']))
    # Exclude ticking ages; include the plan, versions, slot counts and dispatch mode.
    snapshot=[planner.policy,free,held,waiting,[{k:v for k,v in m.items() if k!='minutes'} for m in matches]]
    token=digest(json.dumps(snapshot,sort_keys=True)) if matches and planner.policy['mode']=='recommend' else None
    fleet=[dict(id=d['id'],recent=planner.recent.get(d['id'],0),battery=d['battery'],
                state='离线' if not d['online'] else '执行中' if d['order_id'] else d['blocked'] or
                ('可用' if d['telemetry_fresh'] else '待上报')) for d in planner.devices]
    return dict(matches=matches,total=total,held=held,waiting=waiting,late=late,warning=warning,
                unmatched=[p for p in preview if p['order_id'] not in picked][:5],
                sequential=len(sequential_matches(rows,free)),token=token,fleet=fleet),pairs
