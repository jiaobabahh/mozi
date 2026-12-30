"""Independent ledger checks for completed sample flights without faults or closures."""
from collections import Counter, defaultdict
from math import dist, isclose

from algorithms.city_delivery import CHARGE_PER_SECOND, DRAIN_PER_KM, RESERVE, SERVICE_SECONDS
from backend import trip_coordination as trips


_EPS = 1e-6


def _same(a, b):
    return isclose(a, b, abs_tol=_EPS, rel_tol=0)


def _orders(run, errors):
    inputs = {item['order_id']: item for item in run.rolling['inputs']}
    orders = {o['id']: o for o in run.orders}
    receipts = [(j, p) for j in run.jobs for p in trips.parcels(j)]
    delivered = {p['id'] for _, p in receipts}
    rejected = {o['id'] for o in run.orders if o['dispatch_status'] == 'REJECTED'}
    assigned = {o['id'] for o in run.orders if o['dispatch_status'] == 'ASSIGNED'}
    if (len(inputs) != len(run.rolling['inputs']) or len(orders) != len(run.orders)
            or inputs.keys() != orders.keys()):
        errors.append('输入或到达订单有重复、遗漏')
    if (len(delivered) != len(receipts) or assigned != delivered
            or {o['id'] for o in run.orders if o['accepted']} != delivered
            or delivered & rejected or delivered | rejected != inputs.keys()):
        errors.append('交付、拒绝与输入订单不守恒')

    events = defaultdict(dict)
    counts = defaultdict(Counter)
    for event in run.events:
        kind, key = event['kind'], event['order_id']
        counts[kind][key] += 1
        events[kind][key] = event['time']
    expected = {
        'ORDER_SUBMITTED': inputs.keys(), 'ORDER_ARRIVED': inputs.keys(),
        'ASSIGNED': delivered, 'DELIVERED': delivered, 'REJECTED': rejected,
        'RETURNED': [j['id'] for j in run.jobs],
    }
    for kind, keys in expected.items():
        if counts[kind] != Counter(keys):
            errors.append(f'{kind} 事件重复或缺失')
    for key, source in inputs.items():
        at = source['release_at']
        if (key not in orders or not _same(orders[key]['created_at'], at)
                or not _same(orders[key]['deadline_at'], source['deadline_at'])
                or not _same(events['ORDER_ARRIVED'].get(key, -1), at)):
            errors.append(f'{key} 到达或截止时间不符')
        if key in rejected and not at <= events['REJECTED'].get(key, -1) <= run.elapsed:
            errors.append(f'{key} 拒绝时间不符')
    for job, stop in receipts:
        key = stop['id']
        if key not in inputs or key not in orders:
            errors.append(f'{key} 无对应订单')
            continue
        source, order = inputs[key], orders[key]
        if (order.get('drone_id') != job['drone_id'] or order.get('trip_id') != job['id']
                or not _same(order.get('assigned_at', -1), job['assigned_at'])
                or not _same(events['ASSIGNED'].get(key, -1), job['assigned_at'])
                or not _same(events['DELIVERED'].get(key, -1), stop['delivered_at'])
                or not _same(stop['deadline_at'], source['deadline_at'])
                or not _same(stop['created_at'], source['release_at'])
                or not _same(stop['payload_kg'], source['payload_kg'])
                or not source['release_at'] <= job['assigned_at'] <= stop['delivered_at']
                or stop['delivered_at'] > source['deadline_at'] + _EPS):
            errors.append(f'{key} 派单、交付或截止时间不符')
        if (dist(run._geo_to_local(job['pickup']), source['pickup']) > _EPS
                or dist(run._geo_to_local(stop['dropoff']), source['dropoff']) > _EPS):
            errors.append(f'{key} 取送点不符')
    for job in run.jobs:
        if not _same(events['RETURNED'].get(job['id'], -1), job['return_at']):
            errors.append(f"{job['id']} 返站时间不符")


def _trace(run, job, drone, origin, errors):
    graph, path = run.airways, job['timeline']
    key = job['id']
    points = [run._geo_to_local(p) for p in path]
    if (dist(points[0], origin) > _EPS or dist(points[-1], drone['home']) > _EPS
            or not _same(path[0]['time'], job['start']) or not _same(path[-1]['time'], job['return_at'])):
        errors.append(f'{key} 起降点或起降时刻不符')
    for p, xy in zip(path, points):
        if (p['node'] not in graph.points or dist(xy, graph.points[p['node']]) > _EPS
                or p['alt'] != drone['alt']):
            errors.append(f'{key} 航点偏离原图或高度层')
            break
    # A shared handoff can discharge two receipts in one service interval.
    services = [(job['pickup_at'], job['depart_at'], run._geo_to_local(job['pickup']))]
    for stop in trips.parcels(job):
        service = (stop['handoff_at'], stop['delivered_at'], run._geo_to_local(stop['dropoff']))
        if service != services[-1]:
            services.append(service)
    meters = 0.
    for a, b, x, y in zip(path, path[1:], points, points[1:]):
        length = dist(x, y)
        meters += length
        edge = graph.edges.get(b.get('edge_id'))
        if b.get('service'):
            expected = services.pop(0) if services else None
            invalid = (expected is None or length > _EPS or 'edge_id' in b
                       or not _same(b['time'] - a['time'], SERVICE_SECONDS)
                       or not _same(a['time'], expected[0]) or not _same(b['time'], expected[1])
                       or dist(y, expected[2]) > _EPS)
        else:
            invalid = (not edge or {a['node'], b['node']} != {edge['a'], edge['b']}
                       or b['alt'] < edge['min_alt'] or not _same(length, edge['distance_m'])
                       or not _same(b['time'] - a['time'], length / drone['speed']))
        if invalid or b['time'] < a['time'] or any(block.crosses(x, y) for block in run.scene['blocks']):
            errors.append(f'{key} 航段非法或穿越障碍')
            break
        if not _same(b['battery'], a['battery'] - length * DRAIN_PER_KM / 1000):
            errors.append(f'{key} 航段耗电不符')
            break
    if services:
        errors.append(f'{key} 轨迹未完成取送')
    if not _same(meters, job['distance_m']):
        errors.append(f'{key} 航程不符')
    if (not _same(path[0]['battery'], job['battery_before'])
            or not _same(path[-1]['battery'], job['battery_after'])
            or not RESERVE - _EPS <= job['battery_after'] <= job['battery_before'] <= 100 + _EPS):
        errors.append(f'{key} 起降电量或返航余量异常')


def _fleet(run, errors):
    fleet = {d['id']: d for d in run.scene['drones']}
    last = {}
    charging = defaultdict(list)
    for job in run.jobs:
        key, who = job['id'], job['drone_id']
        if who not in fleet or not job['timeline']:
            errors.append(f'{key} 设备或轨迹缺失')
            continue
        drone = fleet[who]
        ready, battery, number = last.get(who, (0., drone['battery'], 0))
        begin, duration = job['charge_start'], job['charge_seconds']
        delay = job.get('separation_seconds', 0)
        stops = trips.parcels(job)
        times = [ready, job['assigned_at'], begin, begin + duration, job['start'],
                 job['pickup_at'], job['depart_at'], *(p['delivered_at'] for p in stops),
                 job['return_at'], run.elapsed]
        if (job['round'] != number + 1 or any(not a <= b + _EPS for a, b in zip(times, times[1:]))
                or not _same(begin + duration + delay, job['start'])
                or delay not in range(0, trips.MAX_HOLD + 1, 5) or job.get('review_reason')):
            errors.append(f'{key} 机次时序或错峰异常')
        if (duration < 0 or not _same(job['battery_at_charge'], battery)
                or not _same(job['battery_before'], battery + duration * CHARGE_PER_SECOND)):
            errors.append(f'{key} 机次电量不连续')
        if duration > 0:
            charging[drone['station_id']].extend([(begin, 1), (begin + duration, -1)])
        if sum(p['payload_kg'] for p in stops) > drone['capacity'] + _EPS:
            errors.append(f'{key} 机次超载')
        origin = drone['home'] if number else run.continuous['origins'][who]
        _trace(run, job, drone, origin, errors)
        last[who] = job['return_at'], job['battery_after'], number + 1
    for station, events in charging.items():
        used = 0
        for _, change in sorted(events):  # [start, end), simultaneous releases first
            used += change
            if used > run.continuous['slots'][station]:
                errors.append(f'{station} 充电位超订')
                break


def _separation(run, errors):
    # Sweep completed trajectories by actual departure. Check the final clock
    # after all shifts, not the pre-shift candidate. Keep the full flight path.
    active = []
    for job in sorted(run.jobs, key=lambda j: j['start']):
        if not job['timeline']:
            continue
        geometry = trips._geometry(run, job)
        active = [(other, path) for other, path in active
                  if other['return_at'] + trips.PAD_GAP > job['start']]
        for other, path in active:
            if job['drone_id'] != other['drone_id']:
                conflict = trips._conflict(geometry, path, 0)
                # Pad spacing is strict. Recheck without pads if a nominally
                # legal 20 s gap lost a few ulps. Keep flight thresholds exact.
                if conflict and not any(b > c - trips.PAD_GAP + _EPS and a < d + trips.PAD_GAP - _EPS
                                        and dist(p, q) < 10
                                        for a, b, p in geometry[0] for c, d, q in path[0]):
                    conflict = trips._conflict(([], geometry[1]), ([], path[1]), 0)
                if conflict:
                    errors.append(f"{job['id']} / {other['id']} {conflict}")
        active.append((job, geometry))


def audit(run) -> list[str]:
    """Inspect a completed, fault-free urban sample without changing its state."""
    errors = []
    if (run.state != 'STOPPED' or run.end_reason != 'COMPLETED'
            or run.pending_order_count or run.rolling['pending']):
        errors.append('未自然结束或仍有未释放订单')
    for check in (_orders, _fleet, _separation):
        try:
            check(run, errors)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            errors.append(f'{check.__name__} 数据不完整：{exc}')
    return errors
