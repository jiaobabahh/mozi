"""Round trips over MOZI's fulfillment corridors for the rolling simulator."""
from math import ceil, dist

from algorithms.city_delivery import CHARGE_PER_SECOND
from backend.charging_queue import earliest_charging_start
from backend.fulfillment.forecast import _leg
from backend.fulfillment.routing import GOALS, LANES, RESERVE, energy_budget, km, route as corridor
from backend.fulfillment.workflow import MIN_BATTERY


def _empty_path(a, b, closed):
    """Empty legs use dispatch's pickup pace and drain, including any detour."""
    distance = km(a, b)
    if distance > 10:
        raise ValueError('空载航段超过 10 km 试用范围')
    if closed != 'direct' or not distance:
        return [a, b], distance
    # Both time and drain scale with distance for an empty aircraft.
    plan = corridor(a, b, 0, 'distance', closed)
    if not plan:
        raise ValueError('空载航段无可用通道')
    points = [a, *plan['path'][1:-1], b]
    return points, sum(km(p, q) for p, q in zip(points, points[1:]))


def _intermediate(points, distance, seconds):
    traveled = 0
    for p, q in zip(points, points[1:-1]):
        segment = km(p, q)
        traveled += segment
        if segment and traveled < distance:
            yield q, seconds * traveled / distance


def route(run, drone, order, ready, battery, origin, loaded, goal, closed, slots, reservations):
    """Evaluate one candidate without writing a reservation or changing the run.

    All times are absolute simulation seconds. Delivery retains the business
    corridor's loading and handoff rules. A drone becomes reusable at home.
    """
    if goal not in GOALS or closed and closed not in LANES:
        raise ValueError('航线偏好或通道设置无效')
    if not 0 < order['payload_kg'] <= drone['capacity']:
        raise ValueError('载重不足或重量无效')
    if not 0 <= battery <= 100:
        raise ValueError('设备电量无效')

    def geographic(xy):
        point = run.frame.to_geo(xy)
        return dict(longitude=point['lon'], latitude=point['lat'])

    def position(point):
        return dict(lon=point['longitude'], lat=point['latitude'], alt=drone['alt'])

    start_point = geographic(origin)
    pickup = start_point if loaded else geographic(order['pickup_local'])
    target, home = geographic(order['dropoff_local']), geographic(drone['home'])
    approach, pickup_km = _empty_path(start_point, pickup, closed)
    flight = corridor(pickup, target, order['payload_kg'] * 1000, goal, closed)
    if not flight or pickup_km + km(pickup, target) > 10:
        raise ValueError('前往取货及配送航段超过 10 km 试用范围')
    # The desk rounds polylines for display. Keep exact endpoints where
    # adjacent legs join so that no motion occurs while handling the parcel.
    flight['path'] = [pickup, *flight['path'][1:-1], target] if pickup != target else [pickup, target]
    leg = _leg(start_point, loaded, flight, pickup_km)
    back, return_km = _empty_path(target, home, closed)
    return_cost = round(return_km * 3, 1)
    budget = energy_budget(dict(battery=battery, telemetry_fresh=True), flight, pickup_km)
    required = round(budget['cost_pct'] + return_cost + RESERVE, 1)
    if required > 100:
        raise ValueError(f'满电也无法保留返站余电 {RESERVE}%')
    charge_start, charge_seconds = ready, 0
    if battery < required or (not loaded and battery < MIN_BATTERY):
        if loaded or dist(origin, drone['home']) > 5:
            reason = (f'无法保留返站余电 {RESERVE}%' if battery < required
                      else f'电量低于出发门槛 {MIN_BATTERY}%')
            raise ValueError(reason + '，仅可在基地接货前充电')
        if slots < 1:
            raise ValueError('电量不足且基地无可用充电位')
        charge_seconds = (100 - battery) / CHARGE_PER_SECOND
        charge_start = earliest_charging_start(ready, charge_seconds, reservations, slots)
        budget = energy_budget(dict(battery=100, telemetry_fresh=True), flight, pickup_km)

    start = charge_start + charge_seconds
    delivered = start + leg['seconds']
    return_seconds = ceil(return_km * 130)
    timeline = [dict(time=start, **position(start_point))]
    for p, offset in _intermediate(approach, pickup_km, leg['pickup_at']):
        timeline.append(dict(time=start + offset, **position(p)))
    for p, offset in zip(leg['path'][1:], leg['times'][1:], strict=True):
        timeline.append(dict(time=start + offset, **position(p)))
    # Pin the last flight waypoint to the same clock as the milestone,
    # eliminating floating-point drift from proportional segment durations.
    if pickup != target:
        timeline[-2]['time'] = delivered - 45
    if return_km:
        for p, offset in _intermediate(back, return_km, return_seconds):
            timeline.append(dict(time=delivered + offset, **position(p)))
        timeline.append(dict(time=delivered + return_seconds, **position(home)))
    distance = leg['distance_m'] + round(return_km * 1000)
    direct = km(start_point, pickup) + km(pickup, target) + km(target, home)
    return dict(drone_id=drone['id'], start=start, charge_start=charge_start,
                charge_seconds=charge_seconds, pickup_at=start + leg['pickup_at'],
                depart_at=start + leg['depart_at'], handoff_at=delivered - 45,
                delivered_at=delivered, return_at=delivered + return_seconds,
                battery_before=100 if charge_seconds else battery, battery_at_charge=battery,
                battery_at_delivery=budget['arrival_pct'], battery_after=round(budget['arrival_pct'] - return_cost, 1),
                distance_m=distance, detour_m=max(0, distance - round(direct * 1000)),
                delivery_distance_m=leg['distance_m'], pickup_m=leg['pickup_m'],
                pickup=position(pickup), dropoff=position(target),
                loaded=loaded, lane=leg['lane'], timeline=timeline)
