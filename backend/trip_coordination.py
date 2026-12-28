"""Trip-level planning in the synthetic rolling simulator.

A manifest shares a physical trajectory, charger, and return. Individual order
views are projections, never duplicate resource reservations.
"""
import math

from algorithms.trajectory_conflicts import _clip

MAX_HOLD = 180
PAD_GAP = 20
HORIZONTAL = 30
VERTICAL = 15


def validate_checkpoint(run, data, fleet):
    """Do not restore dangling cargo, duplicate legs or unsupported fault targets."""
    if any(f['kind'] != 'DRONE_FAILURE' or f['drone_id'] not in fleet or f.get('order_id')
           for f in run.faults):
        raise ValueError('协同调度故障须指定本次运行的设备')
    orders = {o['id']:o for o in run.orders}
    assigned, attempts = set(), set()
    for job in run.jobs:
        stops = parcels(job)
        ids = {p['id'] for p in stops}
        if (job['attempt_id'] in attempts or job['drone_id'] not in fleet or not ids <= orders.keys()
                or not ids <= data.tasks.keys() or not stops or job['id'] != stops[0]['id']):
            raise ValueError('协同航程的任务或设备不一致')
        attempts.add(job['attempt_id'])
        if 'manifest' in job:
            if len(ids) != 2 or len(stops) != 2:
                raise ValueError('合送航程需要两笔不同订单')
            a,b = stops
            shared = (a['handoff_at']==b['handoff_at'] and a['delivered_at']==b['delivered_at']
                      and a['dropoff']==b['dropoff'])
            if (not job['depart_at'] <= a['handoff_at'] <= a['delivered_at'] <= b['delivered_at']
                    == job['delivered_at'] <= job['return_at']
                    or not shared and a['delivered_at'] > b['handoff_at']
                    or b['handoff_at']>b['delivered_at']
                    or any(p['deadline_at'] != orders[p['id']]['deadline_at'] for p in stops)
                    or any(data.tasks[key].bound for key in ids)
                    or data.tasks[a['id']].merchant != data.tasks[b['id']].merchant):
                raise ValueError('合送交付顺序、货物归属或时限不一致')
        if 'cancelled_at' in job:
            if not set(job['preserved']) <= set(job['held']) <= ids:
                raise ValueError('中断航程的已交付记录不一致')
            ids = set(job['held'])
        if assigned & ids:
            raise ValueError('同一订单不能同时占用多个协同航程')
        assigned.update(ids)


def parcels(job):
    return job.get('manifest') or (job,)


def active(run):
    return [j for j in run.jobs if 'cancelled_at' not in j]


def by_order(run):
    if not run.coordinated:
        return {j['id']:j for j in run.jobs}
    result = {}
    for job in run.jobs:
        for stop in parcels(job):
            if 'cancelled_at' not in job or stop['id'] in job['preserved']:
                result[stop['id']] = job if stop is job else {**job, **stop}
    return result


def occupied(run, station):
    rules = run.continuous['tasks']
    return sum(rules[p['id']]['station']==station and not rules[p['id']]['bound']
               for j in run.jobs for p in parcels(j)
               if 'cancelled_at' not in j or p['id'] in j['held'])


def at_stop(job, at):
    for stop in parcels(job):
        if stop['delivered_at'] > at:
            return stop
    return parcels(job)[-1]


def battery(job, at):
    path = job['timeline']
    for a,b in zip(path,path[1:]):
        if at <= b['time']:
            ratio = (at-a['time']) / max(1e-9,b['time']-a['time'])
            return a['battery'] + max(0,min(1,ratio))*(b['battery']-a['battery'])
    return job['battery_after']


def _geometry(run, job):
    def local(point):
        return (*run._geo_to_local(point),point['alt'])
    line = [(p['time'],local(p)) for p in job['timeline']]
    pads = [(job['return_at'],job['return_at'],line[-1][1][:2])]
    if not job.get('loaded'):
        pads.extend([(job['start'],job['start'],line[0][1][:2]),
                     (job['pickup_at'],job['depart_at'],local(job['pickup'])[:2])])
    for p in parcels(job):
        pads.append((p.get('handoff_at',p['delivered_at']-30),p['delivered_at'],local(p['dropoff'])[:2]))
    return pads,[(a,b) for a,b in zip(line,line[1:]) if b[0]>a[0]]


def _point(segment, at):
    (ta,a),(tb,b) = segment
    f = (at-ta)/(tb-ta)
    return tuple(x + (y-x)*f for x,y in zip(a,b))


def _conflict(own, other, delay):
    # Every launch, collection, delivery and return is an independent pad
    # operation. A co-located pad is exclusive even at different cruise heights.
    for a,b,p in own[0]:
        for c,d,q in other[0]:
            if b+delay > c-PAD_GAP and a+delay < d+PAD_GAP and math.dist(p,q)<10:
                return '相邻起降或交接时隙'
    if own[1] and other[1]:
        # Most city flights use distinct, constant cruise layers. This bound
        # cannot skip a climb or descent that crosses another layer.
        def heights(segments):
            return [point[1][2] for segment in segments for point in segment]
        first,second = heights(own[1]), heights(other[1])
        if min(first)>max(second)+VERTICAL or min(second)>max(first)+VERTICAL:
            return ''
    for one in own[1]:
        for two in other[1]:
            begin = max(one[0][0]+delay,two[0][0])
            end = min(one[1][0]+delay,two[1][0])
            if begin > end:
                continue
            def relative(t):
                return tuple(x-y for x,y in zip(_point(one,t-delay),_point(two,t)))
            # Exact relative-motion intersection over the entire common
            # interval, including crossings between the two sample times.
            if _clip(relative(begin),relative(end),HORIZONTAL,VERTICAL) is not None:
                return '航段接近'
    return ''


def separate(run, job):
    """Wait before departure only. Charging ends on its original clock."""
    others = [_geometry(run,j) for j in active(run)
              if j['drone_id']!=job['drone_id'] and j['return_at']+PAD_GAP>job['start']]
    if not others:
        return
    own = _geometry(run,job)
    triggers = set()
    for delay in range(0,MAX_HOLD+1,5):
        reasons = {reason for other in others if (reason:=_conflict(own,other,delay))}
        if not reasons:
            break
        if job.get('loaded'):
            # In-flight commitments cannot be shifted on the ground.
            job['review_reason'] = '在途任务存在接近风险，请人工复核'
            return
        triggers.update(reasons)
    else:
        raise ValueError('三分钟内没有可用的错峰起飞时隙')
    if not delay:
        return
    job.update(separation_seconds=delay,separation_reason='、'.join(sorted(triggers)))
    shift(job,delay)


def shift(job, delay):
    """Translate a complete flight without moving its charging reservation."""
    for key in ('start','pickup_at','depart_at','delivered_at','handoff_at','return_at'):
        if key in job:
            job[key] += delay
    for item in job.get('manifest',[]):
        item['handoff_at'] += delay
        item['delivered_at'] += delay
    for p in job['timeline']:
        p['time'] += delay


def totals(jobs):
    pairs = [j for j in jobs if j.get('manifest')]
    return dict(trips=len(jobs), pooled_trips=len(pairs), pooled_orders=sum(len(j['manifest']) for j in pairs),
                saved_m=round(sum(j.get('saved_m',0) for j in pairs),1),
                staggered_trips=sum(bool(j.get('separation_seconds')) for j in jobs),
                delay_seconds=sum(j.get('separation_seconds',0) for j in jobs),
                unresolved=sum(bool(j.get('review_reason')) for j in jobs))


def summary(run):
    km_m = empty = energy = busy = 0.
    for job in run.jobs:
        end = min(run.elapsed,job.get('cancelled_at',job['return_at']))
        if end <= job['start']:
            continue
        busy += end - job['start']
        _,traveled = run._flight(job,end)
        km_m += traveled
        _,pickup = run._flight(job,min(end,job['pickup_at']))
        _,sent = run._flight(job,min(end,job['delivered_at']))
        empty += pickup + max(0,traveled-sent)
        energy += max(0,job['battery_before']-battery(job,end))
    total = len(run.scene['drones'])*run.elapsed
    return dict(**totals(active(run)),flown_m=round(km_m,1),empty_m=round(empty,1),
                energy_pct=round(energy,1), utilization_pct=round(busy*100/total,1) if total else 0,
                reassigned=sum(bool(o.get('reassigned_from')) for o in run.orders),
                manual=sum(bool(o.get('manual_review')) for o in run.orders))
