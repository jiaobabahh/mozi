"""Bind a single fleet-wide decision to the existing rolling ledger."""
from backend import trip_coordination as trips
from backend.city_optimizer import optimize
from backend.city_routes import candidate
from backend.delivery_coordination import commit_trip, manual


def dispatch_wave(run, queue, reasons):
    def build(drone, members, *, base=None):
        return candidate(run,drone,members,base=base)

    jobs,stats = optimize(run,queue,build)
    totals = run.rolling['airways']['optimization']
    trigger = sorted(set(reasons))
    if not jobs and stats['limited']:
        # A capped search can omit the only feasible vehicle. Always make
        # progress before rejecting an entire wave with a large idle fleet.
        for order in queue:
            for drone in run.scene['drones']:
                stats['evaluated'] += 1
                try:
                    jobs.append(build(drone,[order]))
                except ValueError:
                    continue
                stats.update(assigned=1,distance_m=jobs[0]['distance_m'])
                break
            if jobs:
                break
    if stats['evaluated'] or jobs:
        totals['waves'] += 1
        for key,value in stats.items():
            if key=='limited':
                totals[key] |= value
            else:
                totals[key] += value
        run._event('GLOBAL_DISPATCH',
                   f"全局派出 {stats['assigned']} 单，同轮逐单派出 {stats['greedy_assigned']} 单",
                   optimization=dict(stats),trigger=trigger)
        run.revision += 1
    waiting = {o['id']:o for o in queue}
    for job in jobs:
        members = {p['id']:waiting.pop(p['id']) for p in trips.parcels(job)}
        for p in trips.parcels(job):
            members[p['id']]['candidates'] = [dict(drone_id=job['drone_id'],eligible=True,
                distance_m=job['distance_m'],delivered_at=p['delivered_at'],
                wait_seconds=job['start']-p['created_at'],reason='全局组合选中，已核对航段、时限与共享资源')]
        commit_trip(run,job,members,dict(trigger=trigger))
    active = {j['drone_id'] for j in trips.active(run) if j['return_at']>run.elapsed}
    for order in waiting.values():
        rule = run.continuous['tasks'][order['id']]
        may_wait = (active and not rule['block'] and (not rule['bound'] or rule['bound'] in active)
                    and order['deadline_at']>run.elapsed)
        if may_wait:
            text,kind = '等待设备返站，下一轮全局匹配','DISPATCH_WAITING'
        else:
            errors = set()
            for drone in run.scene['drones']:
                try:
                    build(drone,[order])
                except ValueError as exc:
                    errors.add(str(exc))
            text = '未派出：' + (rule['block'] or '；'.join(sorted(errors)) or '没有符合要求的航网组合')
            if order.get('interrupted_by'):
                manual(run,order,'取货前故障后无可用替代设备，请人工复核。'+text)
                run.revision += 1
                continue
            order['dispatch_status'],kind = 'REJECTED','REJECTED'
        order.update(explanation=text,dispatch_explanation=text)
        run._event(kind,text,order['id'])
        run.revision += 1
