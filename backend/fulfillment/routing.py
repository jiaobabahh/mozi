"""Synthetic local corridors for comparing dispatch scenarios, never for vehicle control."""
from heapq import heappop, heappush
from math import asin, ceil, cos, radians, sin, sqrt

# Lateral offset, model seconds/km, battery percentage points/km before parcel adjustment.
LANES={'direct':(0,130,3.2),'express':(.135,85,4.2),'eco':(-.11,160,2.3)}
GOALS=('distance','time','energy')
RESERVE=10


def km(a,b):
    lat1,lat2=radians(a['latitude']),radians(b['latitude'])
    lon=radians(b['longitude']-a['longitude'])
    chord=sin((lat2-lat1)/2)**2+cos(lat1)*cos(lat2)*sin(lon/2)**2
    return 12742*asin(sqrt(min(1,chord)))


def network(a,b,closed):
    # The trial graph is rebuilt from the current origin, at three progress cuts.
    points={'start':a,'end':b}
    links={'start':[],'end':[]}
    dx=b['longitude']-a['longitude']
    dy=b['latitude']-a['latitude']
    scale=cos(radians((a['latitude']+b['latitude'])/2))
    def connect(u,v,lane):
        length=km(points[u],points[v])
        _,pace,drain=LANES[lane]
        links[u].append((v,(length,length*pace,length*drain),lane))
    for lane,(offset,_,_) in LANES.items():
        if lane==closed:
            continue
        prior='start'
        for i in (1,2,3):
            key=lane+str(i)
            shift=offset*(1 if i==2 else .75)
            points[key]=dict(longitude=a['longitude']+dx*i/4-shift*dy/scale,
                             latitude=a['latitude']+dy*i/4+shift*dx*scale)
            links[key]=[]
            connect(prior,key,lane)
            prior=key
        connect(prior,'end',lane)
    # A change of corridor is possible only at the middle cut.
    mid=[name+'2' for name in LANES if name!=closed]
    for u in mid:
        for v in mid:
            if u!=v:
                connect(u,v,u[:-1])
    return points,links


def shortest(graph,goal,astar):
    points,links=graph
    index=GOALS.index(goal)
    # Straight-line lower bound times the smallest unit cost is admissible for each objective.
    factor=(1 if index==0 else min(lane[index] for lane in LANES.values())) if astar else 0
    queue=[(0,0,'start')]
    costs={'start':0}
    previous={}
    expanded=0
    while queue:
        _,cost,u=heappop(queue)
        if cost>costs[u]:
            continue
        expanded+=1
        if u=='end':
            break
        for v,metrics,lane in links[u]:
            trial=cost+metrics[index]
            if trial<costs.get(v,float('inf')):
                previous[v]=(u,metrics,lane)
                costs[v]=trial
                heappush(queue,(trial+factor*km(points[v],points['end']),trial,v))
    path=[points['end']]
    totals=[0,0,0]
    lanes=[]
    key='end'
    while key!='start':
        key,metrics,lane=previous[key]
        path.append(points[key])
        lanes.append(lane)
        totals=[x+y for x,y in zip(totals,metrics)]
    stats=dict(expanded=expanded,cost=round(costs['end'],6))
    return stats,path[::-1],totals,lanes[-1]


def route(a,b,weight,goal='time',closed='',compare=False):
    # Restrict geometry to the small local area supported by the trial map.
    if not a or not b or abs(a['longitude']-b['longitude'])>180 or km(a,b)>10:
        return None
    graph=network(a,b,closed)
    if any(abs(p['latitude'])>85.0511 or abs(p['longitude'])>180 for p in graph[0].values()):
        return None
    stats,path,(length,duration,drain),lane=shortest(graph,goal,True)
    result=dict(goal=goal,lane=lane,km=round(length,3),seconds=ceil(duration)+45,
                cost_pct=round(2+drain*(1+weight/5000),1) if weight else None,
                path=[{k:round(p[k],7) for k in ('latitude','longitude')} for p in path])
    if compare:
        result.update(astar=stats,dijkstra=shortest(graph,goal,False)[0])
    return result


def remaining_range(d):
    if not d['telemetry_fresh']:
        return None
    return round(max(0,d['battery']-RESERVE-2)/LANES['direct'][2],1)


def energy_budget(d,planned,pickup=0):
    """Estimates are separated from measured battery; never write estimates to telemetry."""
    if not d['telemetry_fresh'] or not planned or planned['cost_pct'] is None:
        return None
    cost=round(planned['cost_pct']+pickup*3,1)
    left=round(d['battery']-cost,1)
    return dict(cost_pct=cost,arrival_pct=max(0,left),risk=left<RESERVE,reserve=RESERVE,
                range_km=remaining_range(d))
