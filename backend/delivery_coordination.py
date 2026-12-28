"""Opt-in joint decisions on the existing rolling clock, never a second scheduler."""
import copy
import math

from backend import trip_coordination as trips
from backend.coordinated_routes import pair_route
from backend.delivery_continuous import business_route, stamp_battery
from backend.delivery_policy import select_candidate


def _solo_distance(run, drone, order):
    """Additional distance for a separate trip from base, excluding timing."""
    if run.continuous['source'] == 'orders':
        return business_route(run,drone,order,run.elapsed,100,True)['distance_m']
    from backend.delivery_rolling import route
    return route(run,drone,order,run.elapsed,100)['distance_m']


def partner(run, order, rest, feasible):
    rules = run.continuous['tasks']
    lead = rules[order['id']]
    if lead['bound'] or lead['block']:
        return None
    fleet = {d['id']:d for d in run.scene['drones']}
    for other in rest:
        peer = rules[other['id']]
        if (other['dispatch_status']!='WAITING' or peer['bound'] or peer['block']
                or math.dist(order['pickup_local'],other['pickup_local'])>1
                or math.dist(order['dropoff_local'],other['dropoff_local'])>2500):
            continue
        if lead['merchant'] != peer['merchant'] or (run.continuous['source']=='orders' and not lead['merchant']):
            continue
        choices = []
        for _,_,alias,single in feasible:
            drone = fleet[alias]
            if order['payload_kg']+other['payload_kg'] > drone['capacity']+1e-10:
                continue
            tail = next((j for j in reversed(run.jobs) if j['drone_id']==alias and 'cancelled_at' not in j),None)
            try:
                baseline = single['distance_m']+_solo_distance(run,drone,other)
            except ValueError:
                continue
            sequences = [(order,other)]
            if order['priority']==other['priority']:
                sequences.append((other,order))
            for first,second in sequences:
                try:
                    job = pair_route(run, drone, first, second, run.elapsed, single['battery_at_charge'], tail)
                    job['drone_id'] = alias
                    if job['distance_m'] >= baseline:
                        continue
                    trips.separate(run,job)
                    if any(p['delivered_at']>p['deadline_at'] for p in job['manifest']):
                        continue
                    job.update(id=first['id'],created_at=first['created_at'],
                               deadline_at=second['deadline_at'],saved_m=baseline-job['distance_m'])
                    score = job['pickup_m'] if run.method=='nearest' else job['distance_m']
                    choices.append((score,job['delivered_at'],alias,job))
                except ValueError:
                    continue
        if choices:
            return other,select_candidate(choices,run.method,run.distance_tolerance)[3]
    return None


def assign(run, order, rest, feasible, decision):
    pairing = partner(run,order,rest,feasible)
    if pairing:
        other,job = pairing
        members = {o['id']:o for o in (order,other)}
    else:
        job = select_candidate(feasible,run.method,run.distance_tolerance)[3]
        job.update(id=order['id'],created_at=order['created_at'],deadline_at=order['deadline_at'],
                   payload_kg=order['payload_kg'])
        stamp_battery(run,job)
        members = {order['id']:order}
    commit_trip(run, job, members, decision)


def commit_trip(run, job, members, decision):
    """Commit one physical leg and its independent order receipts exactly once."""
    order = members[job['id']]
    pairing = bool(job.get('manifest'))
    drone = job['drone_id']
    n = 1+sum(j['drone_id']==drone for j in run.jobs)
    job.update(assigned_at=run.elapsed,round=n,priority=order['priority'],attempt_id=f"trip-{len(run.jobs)+1}")
    run.jobs.append(job)
    notes = [f'{drone} 第 {n} 趟']
    if pairing:
        notes.append(f"两单合送，较分趟少飞 {job['saved_m']/1000:.2f} km")
        run._event('POOLED',f"{drone} 合送 {'、'.join(members)}",job['id'],orders=list(members))
    if job['charge_start']>run.elapsed:
        run._event('CHARGE_WAITING',f'{drone} 等待充电位',job['id'])
    if job.get('separation_seconds'):
        text = f"{job['separation_reason']}，错峰 {job['separation_seconds']} 秒"
        notes.append(text)
        run._event('STAGGERED',f'{drone} {text}',job['id'],seconds=job['separation_seconds'])
    if job.get('review_reason'):
        notes.append(job['review_reason'])
        run._event('SEPARATION_REVIEW',job['review_reason'],job['id'])
    for stop in trips.parcels(job):
        parcel = members[stop['id']]
        prior = parcel.pop('interrupted_by',None)
        text = ' · '.join(notes+[f"预计 {stop['delivered_at']/60:.1f} 分送达，{job['return_at']/60:.1f} 分返站"])
        if stop['delivered_at']>stop['deadline_at']:
            text += '，原任务预计超时'
        if prior:
            text = f'{prior} 故障，改派至 '+text
            parcel['reassigned_from'] = prior
            run._event('REASSIGNED',text,parcel['id'],drone_id=drone)
        parcel.update(accepted=True,dispatch_status='ASSIGNED',drone_id=drone,assigned_at=run.elapsed,
                      trip_id=job['id'],explanation=text,dispatch_explanation=text)
        # Candidate evidence refers to the selected physical trip. The second
        # parcel cannot inherit a solo quote for a different destination.
        evidence = dict(trigger=decision['trigger'],decision_at=run.elapsed,outcome='ASSIGNED',
                        drone_id=drone,trip_id=job['id'],orders=list(members),start_at=job['start'])
        if pairing:
            parcel['candidates'] = [dict(drone_id=drone,eligible=True,distance_m=job['distance_m'],
                                         delivered_at=stop['delivered_at'],wait_seconds=job['start']-parcel['created_at'],
                                         reason='同店合送，逐单核对时限与站位')]
        evidence['candidates'] = copy.deepcopy(parcel['candidates'])
        run._event('DISPATCH_DECISION',text,parcel['id'],decision=evidence)
        run._event('ASSIGNED',text,parcel['id'])
        run.revision += 1


def manual(run, order, reason):
    order.update(accepted=True,dispatch_status='ASSIGNED',outcome='FAILED',failed_at=run.elapsed,
                 manual_review=True,explanation=reason)
    run._event('ORDER_FAILED',reason,order['id'])


def interrupt(run, fault):
    """A failed vehicle stays offline. Only uncollected cargo may move to another one."""
    alias = fault['drone_id']
    job = next((j for j in run.jobs if j['drone_id']==alias and 'cancelled_at' not in j
                and j['assigned_at']<=run.elapsed<j['return_at']),None)
    if not job:
        run._skip_fault(fault,'该机当前没有执行或准备中的任务')
        return
    drone = next(d for d in run.scene['drones'] if d['id']==alias)
    state = run._drone_snapshot(drone)
    flying = run.elapsed > job['start'] or (job['attempt_id'],'DEPARTED') in run._emitted or job.get('loaded')
    duration = 30 if flying else 0
    fault.update(status='TRIGGERED',processed_at=run.elapsed,affected_order_id=job['id'],affected_drone_id=alias)
    run.emergencies[alias] = dict(fault_id=fault['id'],order_id=job['id'],at=run.elapsed,
        until=run.elapsed+duration,position=state['position'],battery=state['battery'],resolved=False,grounded=not flying)
    job.update(cancelled_at=run.elapsed,flight_ended_at=run.elapsed+duration,fault_id=fault['id'],preserved=[],held=[])
    run._event('FAULT_TRIGGERED',f'{alias} 模拟故障，停用并逐单核对货物归属',job['id'],drone_id=alias,fault_id=fault['id'])
    orders = {o['id']:o for o in run.orders}
    for stop in trips.parcels(job):
        key = stop['id']
        order = orders[key]
        rule = run.continuous['tasks'][key]
        if any(e['kind']=='DELIVERED' and e['order_id']==key for e in run.events):
            job['preserved'].append(key)
            job['held'].append(key)
            continue
        if rule['bound'] or job.get('loaded') or run.elapsed>=job['pickup_at']:
            job['held'].append(key)
            manual(run,order,'原设备已承接或已进入交接，货物归属需要人工核实')
            continue
        order.update(accepted=False,dispatch_status='WAITING',interrupted_by=alias,
                     explanation='取货前设备故障，重新匹配可用设备')
        for field in ('drone_id','trip_id','assigned_at'):
            order.pop(field,None)
        run._event('REQUEUED',order['explanation'],key)
    run.revision += 1
