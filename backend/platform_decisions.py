"""Freeze one feasible dispatch wave. No invented return legs or charging releases."""
from collections import Counter
from math import ceil

from fastapi import HTTPException
from algorithms.city_delivery import LocalFrame
from backend.delivery_scenarios import ScenarioDocument
from backend.fulfillment.store import digest


def device_ref(name):
    return digest('mozi-device/' + name) if name else None


def manual(row, proposal, minutes):
    from backend.fulfillment.forecast import manual_leg

    candidate = manual_leg(row, proposal.goal, proposal.closed, proposal.battery)
    return dict(devices=[dict(id='SIM-01', battery=proposal.battery, max_payload_g=3000)],
                stations=[dict(id=row['station'], capacity=1, load=0)],
                tasks=[dict(id=row['id'], stage='route', device=None, station=row['station'],
                            goal=proposal.goal, closed=proposal.closed, priority=0,
                            remaining_seconds=60*minutes, reason=candidate['reason'],
                            candidates=[candidate], alternatives=[])])


def allocate(state, method):
    """Subset DP: one current leg/device. Never assume that a station frees up.

    Rows are ordered by business commitments, priority, age and ID, not UI order.
    For each subset keep only its best matching after processing a device. Future
    feasibility depends only on the subset and remaining devices. At most 2**8 states.
    """
    tasks = state['tasks']
    free = {s['id']: max(0, s['capacity']-s['load']) for s in state['stations']}
    edges = {}
    for i, task in enumerate(tasks):
        if task['reason']:
            continue
        for edge in task['candidates']:
            if edge['eligible'] and task.get('trial_device',edge['device'])==edge['device']:
                edges.setdefault(edge['device'], []).append((i, edge))

    def cost(pairs):
        # Preserve existing assignments unless changing them avoids a late leg.
        late = sum(e['seconds'] > tasks[i]['remaining_seconds'] for i, e in pairs.items())
        changes = sum(e['action']=='reassign' for e in pairs.values())
        distance = sum(e['distance_m'] for e in pairs.values())
        seconds = sum(e['seconds'] for e in pairs.values())
        if method == 'nearest':
            score = sum(e['pickup_m'] for e in pairs.values()), seconds, distance
        elif method == 'distance_eta':
            score = seconds, distance
        else:
            score = distance, seconds
        return (late, changes, *score, sorted((i,e['device']) for i,e in pairs.items()))

    best = {0:{}}
    for device in sorted(edges):
        following = best.copy()
        for mask, chosen in best.items():
            used = Counter(tasks[i]['station'] for i in chosen if not tasks[i]['device'])
            for i, edge in edges[device]:
                if mask & (1 << i):
                    continue
                station = tasks[i]['station']
                if not tasks[i]['device'] and used[station] >= free[station]:
                    continue
                key = mask | (1 << i)
                candidate = {**chosen, i:edge}
                if key not in following or cost(candidate) < cost(following[key]):
                    following[key] = candidate
        best = following

    def rank(chosen):
        return (-sum(bool(tasks[i]['device']) for i in chosen),
                -sum(tasks[i]['priority']==2 for i in chosen),
                -sum(tasks[i]['priority']==1 for i in chosen),
                -len(chosen), tuple(sorted(chosen)), cost(chosen))

    return min(best.values(), key=rank)


def compile_wave(rows, state, method, custom=False):
    chosen = allocate(state, method)
    devices = {d['id']: d for d in state['devices']}
    aliases = {name:f'SIM-{i:02}' for i,name in enumerate(sorted(devices),1)}
    points = [row[k] for row in rows for k in ('pickup','dropoff')]
    points.extend(p for c in chosen.values() for p in c['path'])

    def center(name):
        values = [p[name] for p in points]
        return (min(values)+max(values))/2

    frame = LocalFrame(center('longitude'), center('latitude'))
    east,north = frame.scales()

    def xy(point):
        return [(point['longitude']-frame.lon)*east, (point['latitude']-frame.lat)*north]

    stations, drones, orders, decisions = {}, [], [], []
    for i,(row,t) in enumerate(zip(rows, state['tasks'], strict=True)):
        candidate = chosen.get(i)
        target = row['station']
        if target not in stations:
            name = f'站点-{len(stations)+1}'
            x,y = xy(row['dropoff'])
            slots = next(s.get('charging_slots',1) for s in state['stations'] if s['id']==target)
            stations[target] = dict(id=name,name=name,x=x,y=y,charging_slots=max(1,slots))
        remaining = t['remaining_seconds']
        dispatch = dict(remaining_seconds=remaining)
        reason = t['reason']
        if candidate:
            device = devices[candidate['device']]
            alias = aliases[device['id']]
            drones.append(dict(id=alias,station_id=stations[target]['id'],
                               capacity_kg=device['max_payload_g']/1000,battery_percent=device['battery']))
            dispatch.update(reason='',drone_id=alias,path=[xy(p) for p in candidate['path']],
                            **{k:candidate[k] for k in ('times','pickup_at','depart_at','battery_after','distance_m')})
        else:
            reason = reason or '本轮可用设备或取餐位已优先分给其他任务'
            # Never leak order IDs, device IDs or merchant names in a portable run.
            dispatch['reason'] = '当前业务条件不允许派出，详见调度快照' if not custom else reason
        task = f'任务-{i+1:02}'
        decisions.append(dict(task=task, reason=reason, device=candidate['device'] if candidate else None,
                              action=candidate['action'] if candidate else None,
                              seconds=candidate['seconds'] if candidate else None,
                              late_by=max(0,candidate['seconds']-remaining) if candidate else None,
                              alias=dispatch.get('drone_id')))
        orders.append(dict(id=task, pickup=xy(row['pickup']),dropoff=xy(row['dropoff']),
                           payload_kg=row['grams']/1000, dispatch=dispatch,
                           deadline_minutes=max(1,min(1440,ceil(remaining/60)))))
    try:
        document = ScenarioDocument(name='MOZI 调度推演', city_name='自选航线' if custom else '调度快照',
                                   center=dict(lon=frame.lon,lat=frame.lat),stations=list(stations.values()),
                                   drones=drones,orders=orders,obstacles=[])
    except ValueError as exc:
        raise HTTPException(422,'设备或航线超出可推演范围，请核对位置、载荷和站点') from exc
    return document, decisions


def receipt(state, decisions):
    """Anonymous evidence for historical review, independent of future telemetry."""
    return [dict(task=d['task'], snapshot_stage=t['stage'], goal=t['goal'], closed=t['closed'],
                 remaining_seconds=t['remaining_seconds'], device_ref=device_ref(t['device']),
                 assigned_ref=device_ref(d['device']), action=d['action'], alias=d['alias'],
                 seconds=d['seconds'], late_by=d['late_by'])
            for t,d in zip(state['tasks'],decisions,strict=True)]
