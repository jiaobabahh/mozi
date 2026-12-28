"""Read-only remaining-leg estimates for the dispatch desk and linked SkyMind runs."""

from math import ceil

from .charging import energy_snapshot
from .dispatching import Planner, latest_fix, reserve_block
from .lifecycle import FRESH, TRANSITIONS
from .routing import GOALS, LANES, energy_budget, km, route
from .workflow import STAGES, MIN_BATTERY, device_issue


def _coords(point):
    return {k: point[k] for k in ('longitude', 'latitude')}


def _leg(position, loaded, flight, pickup):
    """Preserve dispatch's corridor, pickup cost, 120s handling and 45s delivery."""
    points = flight['path']
    pickup_at = ceil(pickup * 130)
    depart_at = 0 if loaded else pickup_at + 120
    path, times = [_coords(position)], [0]
    if pickup_at:
        path.append(points[0])
        times.append(pickup_at)
    if depart_at:
        path.append(points[0])
        times.append(depart_at)
    distances = [km(a, b) for a, b in zip(points, points[1:])]
    total = sum(distances)
    traveled = 0
    seconds = depart_at + flight['seconds']
    for point, distance in zip(points[1:], distances):
        if distance > 0:
            traveled += distance
            path.append(point)
            times.append(depart_at + (flight['seconds'] - 45) * traveled / total)
    path.append(points[-1])
    times.append(seconds)
    return dict(path=path, times=times, pickup_at=pickup_at, depart_at=depart_at,
                seconds=seconds, lane=flight['lane'], distance_m=round((pickup + flight['km']) * 1000),
                pickup_m=round(pickup * 1000))


def manual_leg(row, goal, closed, battery):
    """Carry the route dialog's one-way flight and starting battery into the simulator."""
    item = dict(device='SIM-01', action='continue', eligible=False)
    if goal not in GOALS or (closed and closed not in LANES):
        return dict(item, reason='请选择有效航线和通道状态')
    if not row.get('grams') or not 0 < row['grams'] <= 3000:
        return dict(item, reason='包裹重量须为 1–3000 克，自选航线模拟设备最大载荷 3 kg')
    if battery is None or not 0 <= battery <= 100:
        return dict(item, reason='请核对模拟起始电量')
    flight = route(row['pickup'], row['dropoff'], row['grams'], goal, closed)
    if not flight:
        return dict(item, reason='需要有效取送点，且两点距离不得超过 10 km')
    budget = energy_budget(dict(battery=battery, telemetry_fresh=True), flight)
    reason = reserve_block(budget)
    return dict(item, **_leg(row['pickup'], True, flight, 0),
                battery_after=budget['arrival_pct'], reason=reason, eligible=not reason)


def _candidate(planner, row, device, flight, fix, choice):
    bound = device['id'] == row['device']
    action = 'continue' if bound else 'reassign' if row['device'] else 'assign'
    item = dict(device=device['id'], action=action, eligible=False)
    loaded = row['stage'] == 'transit'
    # An occupied unit may only continue its own leg. For a new assignment or
    # replacement, use the same locked comparison as a real dispatch decision.
    issue = device_issue(device, row['grams'])
    # Keep the verified origin of a low-battery incumbent. A single-leg
    # preview remains blocked, while continuous simulation can check whether
    # the loaded vehicle can return or the unladen one can charge at base.
    low = (bound and device['online'] and not device['charging'] and not device.get('charge_station')
           and device['battery'] is not None and device['battery'] < MIN_BATTERY
           and device['max_payload_g'] is not None and row['grams'] <= device['max_payload_g'])
    if not issue and not bound and not choice['selectable'] and not choice.get('energy'):
        issue = choice['reason']
    if issue and not low:
        return dict(item, reason=issue)
    if not device['telemetry_fresh'] or None in (device['battery'], device['max_payload_g']):
        return dict(item, reason='缺少完整设备状态或状态已过期，请重新上报')
    position = fix if bound and fix else device
    at = position.get('at', position.get('fix_at'))
    if not at or planner.stamp - at > FRESH or None in (position['latitude'], position['longitude']):
        return dict(item, reason='设备位置缺失或过期，请重新上报')
    # Use unrounded catalog coordinates for the same distance and timing as
    # Planner.compare. The display polyline rounds each point to seven decimals.
    start = position if loaded else planner.points[('store', row['store'])]
    target = planner.points[('station', row['station'])]
    pickup = 0 if loaded else km(position, start)
    if pickup + km(start, target) > 10:
        return dict(item, reason='超过 10 km 试用范围，请人工核实')
    budget = energy_budget(device, flight, pickup)
    issue = issue or reserve_block(budget)
    if not bound and not choice['selectable']:
        issue = choice['reason']
    return dict(item, **_leg(position, loaded, flight, pickup),
                battery_after=budget['arrival_pct'], reason=issue, eligible=not issue)


def _full(station):
    return station['load'] >= station['capacity']


def _block(row, planner, fix):
    if row['stage'] not in ('queued', 'assigned', 'transit'):
        return STAGES[row['stage']] + '，尚未进入待派队列'
    if row['manual_hold'] and row['stage'] == 'queued':
        return '已由人工接管，须在调度台复核'
    if not row['grams']:
        return '缺少餐品重量'
    if not row['device'] and _full(planner.stations[row['station']]):
        return '取餐站已满，需等待站位释放'
    if row['stage'] in ('assigned', 'transit'):
        bound = planner.fleet.get(row['device'])
        if not bound:
            return '原设备不存在，需人工核实'
        if len(bound['order_ids']) > 1:
            return '合送任务不能拆成独立航程，请在调度台核对整趟任务'
    if row['stage'] == 'transit' and (not fix or planner.stamp - fix['at'] > FRESH):
        return '接货后尚无本航段的有效位置，请先上报当前位置'
    return ''


def _alternatives(row, planner, charge_queue):
    """No forecast releases a charging or pickup slot, or cancels an order."""
    stage = row['stage']
    can_cancel = stage in TRANSITIONS['cancel'].sources
    cancel = dict(action='cancel', eligible=can_cancel, seconds=None,
                  reason='仅顾客可取消，取消后不再配送' if can_cancel else '当前阶段不允许直接取消')
    wait = dict(action='wait', eligible=stage != 'transit', seconds=None,
                reason='等待新的资源或状态上报，预计到站时间未知')
    if stage == 'transit':
        wait['reason'] = '已接货，请核对当前航段，不能暂停业务配送'
    elif stage in ('pending', 'preparing'):
        wait['reason'] = '等待商家备餐完成，尚无可用的备餐时长'
    elif row['manual_hold']:
        wait['reason'] = '等待调度员复核'
    elif not row['device'] and _full(planner.stations[row['station']]):
        wait['reason'] = '等待站点核验释放站位，具体时间未知'
    else:
        matches = []
        for device in planner.devices:
            reservation = charge_queue.get(device['id'])
            if (reservation and not reservation['overdue'] and device['online']
                    and device['telemetry_fresh'] and not device['order_id']
                    and device['max_payload_g'] and device['max_payload_g'] >= (row['grams'] or 0)):
                matches.append((reservation['finish'], device['id']))
        if matches:
            finish, device = min(matches)
            wait.update(seconds=finish - planner.stamp, device=device,
                        reason=f'{device} 预计充电结束后仍须确认释放并重新派单，所示时间仅为等待充电时长')
    return [wait, cancel]


def _task(db, planner, row, deadline_minutes, charge_queue):
    pref = planner.settings.get(row['id'], {})
    saved = dict(goal=pref.get('goal', 'time'), closed=pref.get('closed', ''))
    proposal = row.get('proposal')
    if proposal:
        # Planner holds a local copy of order_routes for this transaction only.
        pref = planner.settings[row['id']] = dict(pref, goal=proposal['goal'], closed=proposal['closed'])
    due = pref.get('due')
    due_source = 'route'
    if due is None:
        due_source = 'scheduled' if row.get('scheduled') else 'created'
        due = max(row['created'], row.get('scheduled') or 0) + deadline_minutes * 60
    fix = latest_fix(db, row['id']) if row['device'] else None
    reason = _block(row, planner, fix)
    loaded = row['stage'] == 'transit'
    candidates = []
    if not reason:
        flight = planner.planned(row, fix if loaded else None)
        if not flight:
            reason = '当前航段超出 10 km 试用范围或缺少有效坐标'
        else:
            choices = {} if loaded else {d['id']: d for d in planner.compare(row)['devices']}
            for device in planner.devices:
                if (loaded or row['manual_hold']) and device['id'] != row['device']:
                    continue
                candidates.append(_candidate(planner, row, device, flight, fix, choices.get(device['id'])))
            if not any(c['eligible'] for c in candidates):
                reason = '、'.join(dict.fromkeys(c['reason'] for c in candidates)) or '尚未登记配送设备'
    return dict(id=row['id'], stage=row['stage'], device=row['device'], station=row['station'],
                priority=row['priority'], manual_hold=bool(row['manual_hold']),
                saved_goal=saved['goal'], saved_closed=saved['closed'], proposal=proposal,
                goal=pref.get('goal', 'time'), closed=pref.get('closed', ''),
                due=due, due_source=due_source, remaining_seconds=due - planner.stamp,
                reason=reason, candidates=candidates, alternatives=_alternatives(row, planner, charge_queue))


def forecast(db, rows, stamp, deadline_minutes):
    """One consistent read transaction; callers allocate the shared devices and slots."""
    planner = Planner(db, stamp)
    sites = {site['id']: site for site in energy_snapshot(db, stamp)['sites']}
    queue = {entry['device']: entry for site in sites.values() for entry in site['queue']}
    stations = []
    for station in planner.stations.values():
        site = sites.get(station['id'], {})
        stations.append(dict(id=station['id'], capacity=station['capacity'], load=station['load'],
                             charging_slots=site.get('slots', 0), charging_used=site.get('used', 0),
                             charging_waiting=site.get('waiting', 0)))
    fields = ('id', 'online', 'battery', 'max_payload_g', 'charging', 'telemetry_at', 'heartbeat',
              'telemetry_fresh', 'latitude', 'longitude', 'fix_at', 'blocked', 'charge_station')
    devices = [dict({k: d.get(k) for k in fields}, busy=bool(d['order_id'])) for d in planner.devices]
    tasks = [_task(db, planner, row, deadline_minutes, queue) for row in rows]
    return dict(tasks=tasks, stations=stations, devices=devices)
