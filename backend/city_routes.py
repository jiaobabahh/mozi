"""Quote and reprice flights over the shared network without mutating reservations."""
from collections import Counter
from math import dist

from algorithms.city_delivery import CHARGE_PER_SECOND, DRAIN_PER_KM, RESERVE, SERVICE_SECONDS
from backend import trip_coordination as trips
from backend.charging_queue import earliest_charging_start, station_charging_reservations
from backend.fulfillment.dispatching import PAIR_LOADING_SECONDS
from backend.fulfillment.routing import LANES, RESERVE as BUSINESS_RESERVE
from backend.fulfillment.workflow import MIN_BATTERY


def business(run):
    return run.continuous['source']=='orders'


def reserve(run):
    return BUSINESS_RESERVE if business(run) else RESERVE


def _legs(run, drone, members, rules):
    graph = run.airways
    closed = {rule['closed'] for rule in rules if rule['closed']}
    if len(closed)>1:
        raise ValueError('两单的通道限制不同')
    banned = next(iter(closed),'')
    payload = sum(m['payload_kg'] for m in members)
    legs = []
    if not rules[0]['loaded']:
        loading = 120 + PAIR_LOADING_SECONDS*(len(members)-1) if business(run) else SERVICE_SECONDS
        legs.append(dict(kind='pickup', target=graph.node(members[0]['pickup_local']),
                         service=loading, payload=0., goal='distance', banned=banned))
    for index,(order,rule) in enumerate(zip(members,rules,strict=True)):
        target = graph.node(order['dropoff_local'])
        if index and target==legs[-1]['target'] and rule['station']==rules[0]['station']:
            legs[-1]['orders'].append(order['id'])
        else:
            legs.append(dict(kind='dropoff',target=target,orders=[order['id']],payload=payload,
                             goal=rule['goal'] if business(run) else 'distance',banned=banned,
                             service=45 if business(run) else SERVICE_SECONDS))
        payload -= order['payload_kg']
    legs.append(dict(kind='return',target=graph.node(drone['home']),payload=0.,
                     service=0,goal='distance',banned=banned))
    return legs


def extend(run, drone, legs, path, closures):
    """Continue at an existing junction; an incoming edge belongs to its endpoint.

    next_leg changes only at a service completion. That invariant also handles
    re-routing while loading, handing over, or already flying back empty.
    """
    graph = run.airways
    for index in range(path[-1]['next_leg'],len(legs)):
        leg, node = legs[index],path[-1]['node']
        links = graph.path(node,leg['target'],drone['alt'],closures,leg['goal'],leg['banned'])
        for target, edge_id in links:
            prev = path[-1]
            edge = graph.edges[edge_id]
            meters = edge['distance_m']
            if business(run):
                _, pace, rate = LANES[edge['lane']]
                if leg['payload']:
                    rate *= 1+leg['payload']/5
                else:
                    pace,rate = 130,3
                duration = meters*pace/1000
            else:
                duration,rate = meters/drone['speed'],DRAIN_PER_KM
            path.append(dict(time=prev['time']+duration,battery=prev['battery']-meters*rate/1000,
                             node=target,edge_id=edge_id,next_leg=index,
                             **run.frame.to_geo(graph.points[target],drone['alt'])))
        if leg['service']:
            prev = path[-1]
            fixed = 2 if business(run) and leg['kind']=='dropoff' else 0
            path.append(dict(time=prev['time']+leg['service'],battery=prev['battery']-fixed,
                             node=leg['target'],next_leg=index+1,service=True,
                             **run.frame.to_geo(graph.points[leg['target']],drone['alt'])))


def summarize(run, job):
    """Update absolute milestones and distance from this precise, possibly spliced path."""
    path, legs = job['timeline'],job['city_legs']
    receipts = {p['id']:p for p in trips.parcels(job)}
    lengths = [0.]*len(legs)
    if job['loaded']:
        job.update(pickup_at=job['start'],depart_at=job['start'])
    for a,b in zip(path,path[1:]):
        if not b.get('service'):
            lengths[a['next_leg']] += dist(run._geo_to_local(a),run._geo_to_local(b))
            continue
        leg = legs[b['next_leg']-1]
        if leg['kind']=='pickup':
            job.update(pickup_at=a['time'],depart_at=b['time'])
        else:
            for key in leg['orders']:
                receipts[key].update(handoff_at=a['time'],delivered_at=b['time'],battery_at_delivery=b['battery'])
    if job.get('manifest'):
        final = job['manifest'][-1]
        job.update({k:final[k] for k in ('handoff_at','delivered_at','battery_at_delivery','dropoff')})
    if business(run) and sum(lengths[:-1])>10000.001:
        raise ValueError('取送航程超过 10 km 试用范围')
    direct = 0.
    start = run._geo_to_local(path[0])
    for leg in legs:
        end = run.airways.points[leg['target']]
        direct += dist(start,end)
        start = end
    job.update(return_at=path[-1]['time'],battery_after=path[-1]['battery'],distance_m=sum(lengths),
               pickup_m=0. if job['loaded'] else lengths[0], delivery_distance_m=sum(lengths[:-1]),
               detour_m=max(0.,sum(lengths)-direct))
    if job['battery_after']+1e-8 < reserve(run):
        raise ValueError('城市航程无法保留返航电量')


def quote(run, drone, members, origin, battery):
    """Build an unreserved flight starting at zero, charged only if required."""
    graph = run.airways
    rules = [run.continuous['tasks'][o['id']] for o in members]
    loaded = rules[0]['loaded']
    legs = _legs(run,drone,members,rules)
    def geo(p):
        return run.frame.to_geo(p,drone['alt'])
    path = [dict(time=0.,battery=100.,node=graph.node(origin),next_leg=0,**geo(origin))]
    extend(run,drone,legs,path,run.rolling['airways']['closed'])
    needed = 100-path[-1]['battery']+reserve(run)
    if business(run) and not loaded:
        needed = max(needed,MIN_BATTERY)
    if needed>100+1e-8:
        raise ValueError('城市航程满电仍无法保留返航电量')
    charge = 0.
    if battery+1e-8 < needed:
        if loaded or dist(origin,drone['home'])>5:
            raise ValueError('电量不足，设备未在基地或已取货')
        charge = (100-battery)/CHARGE_PER_SECOND
    else:
        for p in path:
            p['battery'] -= 100-battery
    stops = [dict(id=o['id'],created_at=o['created_at'],deadline_at=o['deadline_at'],
                  dropoff=geo(o['dropoff_local']),payload_kg=o['payload_kg']) for o in members]
    job = dict(stops[0],drone_id=drone['id'],timeline=path,start=0.,charge_start=0.,charge_seconds=charge,
               battery_at_charge=battery,battery_before=path[0]['battery'],loaded=loaded,city_legs=legs,
               pickup=geo(origin if loaded else members[0]['pickup_local']),assigned_at=run.elapsed,
               priority=members[0]['priority'])
    if len(stops)>1:
        job.update(manifest=stops,deadline_at=stops[-1]['deadline_at'],
                   payload_kg=sum(p['payload_kg'] for p in stops))
    first = next((p['edge_id'] for p in path if p.get('edge_id') and legs[p['next_leg']]['payload']),None)
    job['lane'] = graph.edges[first]['lane'] if first else ''
    summarize(run,job)
    return job


def _validate(run, drone, members, tail):
    rules = [run.continuous['tasks'][o['id']] for o in members]
    if drone['id'] in run.emergencies or tail and tail['return_at']>run.elapsed:
        raise ValueError('设备故障或尚未返站')
    if sum(o['payload_kg'] for o in members)>drone['capacity']+1e-9:
        raise ValueError('载重不足')
    for rule in rules:
        if rule['block']:
            raise ValueError(rule['block'])
        if rule['bound'] and (rule['bound']!=drone['id'] or len(members)>1):
            raise ValueError('须保留原设备及货物归属')
    if not tail and not rules[0]['bound'] and any(
            t['bound']==drone['id'] for t in run.continuous['tasks'].values()):
        raise ValueError('原任务保留设备')
    if business(run):
        needed = Counter(t['station'] for t in rules if not t['bound'])
        for key,n in needed.items():
            if trips.occupied(run,key)+n > run.continuous['free'][key]:
                raise ValueError('取餐位已满，等待业务核验')
    if len(members)==2:
        first,second = members
        if (first['id']==second['id'] or rules[0]['merchant']!=rules[1]['merchant']
                or business(run) and not rules[0]['merchant']
                or dist(first['pickup_local'],second['pickup_local'])>1
                or dist(first['dropoff_local'],second['dropoff_local'])>2500
                or first['priority']<second['priority']):
            raise ValueError('两单不可合送')


def candidate(run, drone, members, *, base=None):
    tail = next((j for j in reversed(run.jobs) if j['drone_id']==drone['id'] and 'cancelled_at' not in j),None)
    _validate(run,drone,members,tail)
    if base is None:
        origin = drone['home'] if tail else run.continuous['origins'][drone['id']]
        battery = tail['battery_after'] if tail else drone['battery']
        job = quote(run,drone,members,origin,battery)
        if len(members)==2:
            first = quote(run,drone,members[:1],origin,battery)
            second = quote(run,drone,members[1:],drone['home'],100.)
            job['saved_m'] = first['distance_m']+second['distance_m']-job['distance_m']
            if job['saved_m']<=0:
                raise ValueError('合送没有里程收益')
    else:
        # The optimizer can reuse geometry but must acquire resources again.
        job = dict(base,timeline=[dict(p) for p in base['timeline']])
        if 'manifest' in base:
            job['manifest'] = [dict(p) for p in base['manifest']]
        for key in ('separation_seconds','separation_reason','review_reason'):
            job.pop(key,None)
    charge_start = run.elapsed
    if job['charge_seconds']:
        site = drone['station_id']
        occupied = station_charging_reservations(trips.active(run),run.scene['drones'],site)
        slots = run.continuous['slots'][site]
        if not slots:
            raise ValueError('基地无可用充电位')
        charge_start = earliest_charging_start(run.elapsed,job['charge_seconds'],occupied,slots)
    job['charge_start'] = charge_start
    trips.shift(job,charge_start+job['charge_seconds']-job['start'])
    trips.separate(run,job)
    for parcel in trips.parcels(job):
        rule = run.continuous['tasks'][parcel['id']]
        if not rule['bound'] and parcel['delivered_at']>parcel['deadline_at']:
            raise ValueError('航网配送预计超时')
    return job
