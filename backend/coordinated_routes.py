"""Read-only, two-parcel candidates for a single continuous delivery trip.

The caller compares both visiting orders. A candidate has one flight timeline,
one charging reservation and two independently timed delivery receipts.
"""
from collections import Counter
from math import dist, isfinite

from algorithms.city_delivery import CHARGE_PER_SECOND, DRAIN_PER_KM, RESERVE, SERVICE_SECONDS
from backend.charging_queue import earliest_charging_start, station_charging_reservations
from backend.continuous_routes import route as business_leg
from backend.fulfillment.dispatching import PAIR_LOADING_SECONDS
from backend.fulfillment.routing import GOALS, RESERVE as BUSINESS_RESERVE
from backend.fulfillment.workflow import MIN_BATTERY
from backend.trip_coordination import active, occupied


def _check_slots(run, rules, first, second):
    needed = Counter(rules[o['id']]['station'] for o in (first, second))
    # As for solo trips, interrupted flights only retain slots for held parcels.
    if any(run.continuous['free'][site] < count + occupied(run, site) for site, count in needed.items()):
        raise ValueError('合送需要为每份餐品保留一个取餐位')


def _business_trip(run, drone, origin, orders, rules, weight):
    """Price against a full battery; reserve charging only once for the entire trip."""
    first, second = orders
    a, b = [rules[o['id']] for o in orders]
    if any(rule['goal'] not in GOALS for rule in (a, b)):
        raise ValueError('航线偏好无效')
    closures = {r['closed'] for r in (a, b) if r['closed']}
    if len(closures) > 1:
        raise ValueError('两单关闭的通道不同，不能安全合并')
    closed = next(iter(closures), '')
    same = a['station'] == b['station']
    if same and dist(first['dropoff_local'], second['dropoff_local']) > 0.01:
        raise ValueError('同一取餐站的坐标不一致')
    # A synthetic return point at stop 1 trims just the empty return leg from
    # that quote. Only the last quote includes a flight to the actual base.
    lead = drone if same else dict(drone, home=first['dropoff_local'])
    leg1 = business_leg(run, lead, dict(first, payload_kg=weight), 0, 100, origin,
                        False, a['goal'], closed, 0, [])
    legs = [leg1]
    if not same:
        leg2 = business_leg(run, drone, second, 0, 100, first['dropoff_local'],
                            True, b['goal'], closed, 0, [])
        if leg1['delivery_distance_m'] + leg2['delivery_distance_m'] > 10000:
            raise ValueError('拼单取送总航段超过 10 km 试用范围')
        legs.append(leg2)

    # Each leg has its own payload and energy budget. Hold the displayed
    # battery constant through pickup and handoffs, and pin each endpoint.
    path, stops = [], []
    elapsed = spent = 0.
    for index, leg in enumerate(legs):
        cost = round(100 - leg['battery_at_delivery'], 1)
        approach_cost = round(leg['pickup_m'] * 0.003, 1)
        empty_cost = round(leg['battery_at_delivery'] - leg['battery_after'], 1)
        # The next leg starts at the previous leg's final waypoint.
        for point in leg['timeline'][1 if index else 0:]:
            t = point['time']
            if t <= leg['pickup_at']:
                used = approach_cost * t / max(1, leg['pickup_at'])
            elif t <= leg['depart_at']:
                used = approach_cost
            elif t < leg['handoff_at']:
                ratio = (t - leg['depart_at']) / (leg['handoff_at'] - leg['depart_at'])
                used = approach_cost + (cost - approach_cost) * ratio
            elif t <= leg['delivered_at']:
                used = cost
            else:
                used = cost + empty_cost * (t - leg['delivered_at']) / (leg['return_at'] - leg['delivered_at'])
            extra = PAIR_LOADING_SECONDS if index == 0 and t >= leg['depart_at'] else 0
            path.append(dict(point, time=elapsed + t + extra, battery=100 - spent - used))
        shift = elapsed + (PAIR_LOADING_SECONDS if index == 0 else 0)
        stops.append(dict(dropoff=leg['dropoff'], handoff_at=shift + leg['handoff_at'],
                          delivered_at=shift + leg['delivered_at'], battery_at_delivery=round(100-spent-cost, 1)))
        elapsed = shift + leg['return_at']
        spent = round(spent + 100 - leg['battery_after'], 1)
    if same:
        stops.append(stops[0].copy())
    return dict(pickup=leg1['pickup'], pickup_m=leg1['pickup_m'], pickup_at=leg1['pickup_at'],
                depart_at=leg1['depart_at'] + PAIR_LOADING_SECONDS, lane=leg1['lane'], loaded=False,
                delivery_distance_m=sum(l['delivery_distance_m'] for l in legs),
                distance_m=sum(l['distance_m'] for l in legs), detour_m=sum(l['detour_m'] for l in legs),
                timeline=path, return_at=elapsed), stops, spent


def _sample_trip(run, drone, origin, orders):
    """Use the same planner, flight speed, drain and service model as DeliveryRun._route."""
    pickup = tuple(orders[0]['pickup_local'])
    targets = [tuple(o['dropoff_local']) for o in orders]
    same = targets[0] == targets[1]
    points = [tuple(origin), pickup, *targets[:1 if same else 2], tuple(drone['home'])]

    def geo(p):
        return run.frame.to_geo(p, drone['alt'])

    path = [dict(time=0., battery=100., **geo(origin))]
    stops = []
    clock = distance = direct = 0.
    for i, (start, end) in enumerate(zip(points, points[1:])):
        direct += dist(start, end)
        leg = run.planner.path(start, end)
        for p, q in zip(leg, leg[1:]):
            meters = dist(p, q)
            if meters:
                distance += meters
                clock += meters / drone['speed']
                path.append(dict(time=clock, battery=100 - distance * DRAIN_PER_KM / 1000, **geo(q)))
        if i == len(points) - 2:
            break
        arrival = clock
        clock += SERVICE_SECONDS + (PAIR_LOADING_SECONDS if i == 0 else 0)
        path.append(dict(path[-1], time=clock))
        if i == 0:
            job = dict(pickup=geo(pickup), pickup_m=distance, pickup_at=arrival, depart_at=clock)
        else:
            stops.append(dict(dropoff=geo(end), handoff_at=arrival, delivered_at=clock,
                              battery_at_delivery=path[-1]['battery']))
            job['delivery_distance_m'] = distance
    if same:
        stops.append(stops[0].copy())
    job.update(distance_m=distance, detour_m=max(0, distance-direct), timeline=path, return_at=clock)
    return job, stops, distance * DRAIN_PER_KM / 1000


def pair_route(run, drone, first, second, ready, battery, tail):
    """Candidate in requested delivery order. No queue, station or order mutation."""
    orders = (first, second)
    config = run.continuous
    rules = config['tasks']
    business = config['source'] == 'orders'
    if first['id'] == second['id'] or any(o.get('dispatch_status', 'WAITING') != 'WAITING' for o in orders):
        raise ValueError('仅可合并两笔不同的待派订单')
    if not isfinite(ready) or ready < 0 or not 0 <= battery <= 100:
        raise ValueError('设备可用时间或电量无效')
    if tail and ready < tail['return_at']:
        raise ValueError('上趟尚未返站，无法连续合送')
    if any(o['created_at'] > ready for o in orders):
        raise ValueError('尚未到达的订单不能提前合送')
    for order in orders:
        rule = rules[order['id']]
        if rule['bound'] or rule['loaded'] or rule['block']:
            raise ValueError('已有归属、已接货或受限订单不能合送')
    if not tail and any(rule['bound'] == drone['id'] for rule in rules.values()):
        raise ValueError('原任务保留设备，不能另行合送')
    if dist(first['pickup_local'], second['pickup_local']) > 1:
        raise ValueError('合送需要同一取货点')
    if dist(first['dropoff_local'], second['dropoff_local']) > 2500:
        raise ValueError('合送两站相距超过 2.5 km')
    weight = round(sum(o['payload_kg'] for o in orders), 12)
    if any(o['payload_kg'] <= 0 for o in orders) or not 0 < weight <= drone['capacity']:
        raise ValueError('合送总重量超过设备载重或重量无效')
    origin = drone['home'] if tail else config['origins'][drone['id']]
    if business:
        _check_slots(run, rules, first, second)
        job, stops, spent = _business_trip(run, drone, origin, orders, rules, weight)
        required = max(MIN_BATTERY, round(spent + BUSINESS_RESERVE, 1))
    else:
        job, stops, spent = _sample_trip(run, drone, origin, orders)
        required = spent + RESERVE
    if required > 100:
        raise ValueError('满电也无法保留合送返站储备')
    charge_start, charge = ready, 0.
    if battery < required:
        if dist(origin, drone['home']) > 5:
            raise ValueError('合送电量不足，设备尚未到达充电基地')
        base = drone['station_id']
        slots = config['slots'][base]
        if slots < 1:
            raise ValueError('合送电量不足且基地无可用充电位')
        intervals = station_charging_reservations(active(run), run.scene['drones'], base)
        charge = (100-battery) / CHARGE_PER_SECOND
        charge_start = earliest_charging_start(ready, charge, intervals, slots)
    start = charge_start + charge
    before = 100 if charge else battery

    def remaining(value):
        # Fulfillment quotes consumption in tenths. Retain exact measured
        # charge on the apron, then pin flight waypoints to that same scale.
        if not business or value == 100:
            return before - (100 - value)
        return min(before, round(before - round(100 - value, 1), 1))

    for order, stop in zip(orders, stops, strict=True):
        stop.update(id=order['id'], payload_kg=order['payload_kg'], deadline_at=order['deadline_at'],
                    created_at=order['created_at'], delivered_at=start + stop['delivered_at'],
                    handoff_at=start + stop['handoff_at'], battery_at_delivery=remaining(stop['battery_at_delivery']))
        if stop['delivered_at'] > stop['deadline_at']:
            raise ValueError('合送不能满足每笔订单的送达时限')
    for point in job['timeline']:
        point.update(time=start + point['time'], battery=remaining(point['battery']))
    for k in ('pickup_at', 'depart_at', 'return_at'):
        job[k] += start
    final = stops[-1]
    job.update(drone_id=drone['id'], start=start, charge_start=charge_start, charge_seconds=charge, battery_at_charge=battery,
               battery_before=before, battery_after=remaining(100-spent),
               payload_kg=weight, manifest=stops,
               **{k:final[k] for k in ('dropoff','handoff_at','delivered_at','battery_at_delivery')})
    job['timeline'][-1]['battery'] = job['battery_after']
    return job
