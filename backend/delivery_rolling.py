"""Event-driven, FIFO waiting orders over the existing route and policy functions.

Only used by explicit rolling runs. Legacy reserved runs never enter this module.
All event priorities use simulation time and the persisted input sequence.
"""
import copy
import math

from backend.charging_queue import station_charging_reservations
from backend.delivery_policy import select_candidate


def new_state():
    return {'version': 1, 'inputs': [], 'commands': {}, 'pending': [], 'dirty': False}


def submit(run, pickup, dropoff, payload, deadline_seconds, request_id=None, order_id=None,
           release_at=None, deadline_at=None, priority=0, template_id=None, *, batch=False):
    content = {'pickup': list(pickup), 'dropoff': list(dropoff), 'payload_kg': payload,
               'deadline_seconds': deadline_seconds, 'order_id': order_id,
               'release_at': release_at, 'deadline_at': deadline_at}
    if run.continuous:
        content['priority'] = priority
        if template_id is not None:
            content['template_id'] = template_id
    commands = run.rolling['commands']
    if request_id and request_id in commands:
        previous = commands[request_id]
        if previous['content'] != content:
            raise ValueError('同一请求编号不能用于不同订单参数')
        return previous['order_id']
    if not batch:
        run.sync()
    if run.state == 'STOPPED':
        raise ValueError('运行已结束，不能登记订单')
    if len(run.rolling['inputs']) >= 200:
        raise ValueError('每次滚动运行最多登记 200 单')
    for point in (pickup, dropoff):
        if len(point) != 2 or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(v) and abs(v) <= 10000 for v in point):
            raise ValueError('取送点必须在城市中心东西、南北各 10 公里范围内')
    if not math.isfinite(payload) or not 0 < payload <= 100 or not math.isfinite(deadline_seconds) or not 60 <= deadline_seconds <= 86400:
        raise ValueError('载荷或配送时限无效')
    at = run.elapsed if release_at is None else release_at
    deadline = at + deadline_seconds if deadline_at is None else deadline_at
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (at, deadline)):
        raise ValueError('释放时刻和截止时刻必须为有限仿真秒')
    if not run.elapsed <= at <= 100000000 or not 0 <= deadline <= 100086400:
        raise ValueError('释放时刻早于当前仿真时间或时刻超出范围')
    sequence = len(run.rolling['inputs']) + 1
    order_id = order_id if order_id is not None else f'订单-{sequence:03d}'
    if not isinstance(order_id, str) or not 1 <= len(order_id) <= 64 or any(e['order_id'] == order_id for e in run.rolling['inputs']):
        raise ValueError('订单编号无效或已存在')
    event = {'sequence': sequence, 'submitted_at': run.elapsed, 'release_at': float(at), 'deadline_at': float(deadline),
             'order_id': order_id, 'request_id': request_id, **{k: copy.deepcopy(content[k]) for k in
                ('pickup', 'dropoff', 'payload_kg', 'deadline_seconds')}}
    if run.continuous:
        from backend.delivery_continuous import register_input
        if run.city_network:
            run.airways.connect(pickup,'pickup')
            run.airways.connect(dropoff,'dropoff')
        register_input(run, event, priority, template_id)
        event['priority'] = run.continuous['tasks'][order_id]['priority']
    run.rolling['inputs'].append(event)
    run.rolling['pending'].append(sequence)
    if request_id:
        commands[request_id] = {'content': copy.deepcopy(content), 'order_id': order_id}
    run.pending_order_count = len(run.rolling['pending'])
    run.revision += 1
    run._event('ORDER_SUBMITTED', f'{order_id}：已登记，仿真 {at:.1f} 秒到达；输入顺序 {sequence}', order_id,
               input=copy.deepcopy(event))
    run.rolling['dirty'] = True
    if batch:
        return order_id
    if run.state == 'RUNNING':
        advance(run, run.elapsed)
    run.recording.capture(run)
    return order_id


def waiting(run):
    if run.continuous:
        from backend.delivery_continuous import rank
        return sorted((o for o in run.orders if o.get('dispatch_status') == 'WAITING'),
                      key=lambda o: rank(run, o))
    return sorted((o for o in run.orders if o.get('dispatch_status') == 'WAITING'),
                  key=lambda o: (o['created_at'], o['arrival_sequence'], o['id']))


def route(run, drone, order, ready, battery):
    slots = run.scene.get('station_charging_slots', {}).get(drone.get('station_id'))
    options = {}
    if slots is not None:
        options = {'charging_slots': slots, 'charging_reservations': station_charging_reservations(
            [j for j in run.jobs if 'cancelled_at' not in j], run.scene['drones'], drone.get('station_id'))}
    return run._route(drone, tuple(order['pickup_local']), tuple(order['dropoff_local']), ready, battery, **options)


def dispatch(run, reasons):
    """One dispatch boundary, either joint fleet allocation or per-order selection."""
    queue = waiting(run)
    if run.city_network and queue:
        from backend.city_dispatch import dispatch_wave
        return dispatch_wave(run, queue, reasons)
    for i,order in enumerate(queue):
        if order['dispatch_status']!='WAITING':
            continue  # Already collected into a joint trip by this dispatch pass.
        candidates, feasible, may_wait = [], [], False
        for drone in run.scene['drones']:
            candidate = {'drone_id': drone['id'], 'eligible': False}
            try:
                if drone['id'] in run.emergencies:
                    raise ValueError('模拟故障停用，不能接单')
                if run.recovery is not None and any(a['order_id'] == order['id'] and a['drone_id'] == drone['id']
                        and a['status'] == 'FAILED' for a in run.recovery['attempts']):
                    raise ValueError('本单曾在该机尝试失败，恢复须由其他飞机接手')
                if order['payload_kg'] > drone['capacity']:
                    raise ValueError('载重不足')
                tail = next((j for j in reversed(run.jobs) if j['drone_id'] == drone['id'] and 'cancelled_at' not in j), None)
                busy = bool(tail and tail['return_at'] > run.elapsed)
                ready = max(run.elapsed, tail['return_at'] if tail else 0)
                battery = tail['battery_after'] if tail else drone['battery']
                if run.continuous and run.continuous['source'] == 'orders':
                    from backend.delivery_continuous import business_route
                    job = business_route(run, drone, order, ready, battery, tail)
                else:
                    job = route(run, drone, order, ready, battery)
                if run.coordinated:
                    from backend.trip_coordination import separate
                    separate(run,job)
                candidate.update(distance_m=job['distance_m'], delivered_at=job['delivered_at'],
                                 wait_seconds=job['start'] - order['created_at'])
                committed = run.continuous and run.continuous['tasks'][order['id']]['bound']
                if not committed and (job['delivered_at'] > order['deadline_at'] or order['deadline_at'] <= run.elapsed):
                    raise ValueError('截止时刻已过或最早可行送达也超时')
                if busy:
                    may_wait = True
                    candidate['reason'] = '忙碌或返站中，等待释放后重新评估'
                else:
                    candidate.update(eligible=True, reason='空闲且载重、电量、航线、时限均满足')
                    score = job.get('pickup_m', math.dist(drone['home'], order['pickup_local'])) if run.method == 'nearest' else job['distance_m']
                    feasible.append((score, job['delivered_at'], drone['id'], job))
            except ValueError as error:
                candidate['reason'] = str(error)
            candidates.append(candidate)
        order['candidates'] = candidates
        decision = {'trigger': sorted(set(reasons)), 'candidates': copy.deepcopy(candidates), 'decision_at': run.elapsed}
        if run.coordinated and feasible:
            from backend.delivery_coordination import assign
            assign(run,order,queue[i+1:],feasible,decision)
            continue
        if feasible:
            job = select_candidate(feasible, run.method, run.distance_tolerance)[3]
            if run.method == 'distance_eta':
                minimum = min(c[0] for c in feasible)
                limit = minimum * (1 + run.distance_tolerance)
                order['policy'] = {'method': run.method, 'distance_tolerance': run.distance_tolerance,
                                   'minimum_distance_m': minimum, 'distance_limit_m': limit}
                for c in candidates:
                    c['within_distance_limit'] = c['eligible'] and c['distance_m'] <= limit
                decision['candidates'] = copy.deepcopy(candidates)
            job.update(id=order['id'], created_at=order['created_at'], deadline_at=order['deadline_at'], payload_kg=order['payload_kg'])
            if run.recovery is not None:
                from backend.delivery_recovery import assigned
                run.jobs[:] = [j for j in run.jobs if j['id'] != order['id']]
                assigned(run, order, job)
            if run.continuous:
                from backend.delivery_continuous import stamp_battery
                stamp_battery(run, job)
                job['round'] = 1 + sum(j['drone_id'] == job['drone_id'] for j in run.jobs)
                job['priority'] = order['priority']
                job['assigned_at'] = run.elapsed
                if job['charge_start'] > run.elapsed:
                    run._event('CHARGE_WAITING', f"{job['drone_id']} 等待充电位，预计 {job['charge_start']-run.elapsed:.0f} 秒", order['id'])
                label = ['普通', '优先', '加急'][order['priority']]
                text = (f"{label}单 · {job['drone_id']} 第 {job['round']} 趟，"
                        f"预计仿真 {job['delivered_at']/60:.1f} 分送达、{job['return_at']/60:.1f} 分返站，"
                        f"返站余电 {job['battery_after']:.1f}%")
                if job['delivered_at'] > order['deadline_at']:
                    text += '，原任务预计超时'
            else:
                text = f"选择 {job['drone_id']}：空闲可行候选按 {run.method} 决策；到达后 {(job['start'] - order['created_at']):.1f} 秒开始执行"
            run.jobs.append(job)
            order.update(accepted=True, dispatch_status='ASSIGNED', drone_id=job['drone_id'], assigned_at=run.elapsed,
                         explanation=text, dispatch_explanation=text)
            decision.update(outcome='ASSIGNED', drone_id=job['drone_id'], start_at=job['start'])
            kind = 'ASSIGNED'
        elif may_wait and order['deadline_at'] > run.elapsed:
            text = ('等待设备返站，按优先级和剩余时限重新评估' if run.continuous else
                    '等待空闲飞机；保留原到达顺序，在返站等有效事件后重新评估')
            order.update(explanation=text, dispatch_explanation=text)
            decision['outcome'] = 'WAITING'
            kind = 'DISPATCH_WAITING'
        else:
            text = '未派出：' + '；'.join(sorted({c['reason'] for c in candidates}))
            order.update(dispatch_status='REJECTED', explanation=text, dispatch_explanation=text)
            decision['outcome'] = 'REJECTED'
            kind = 'REJECTED'
            if run.coordinated and order.get('interrupted_by'):
                from backend.delivery_coordination import manual
                manual(run,order,'取货前故障后无可用替代设备，请人工处理。'+text)
                run.revision += 1
                continue
            if run.recovery is not None and order.get('recovery_status') == 'WAITING':
                from backend.delivery_recovery import exhausted
                exhausted(run, order, text)
                kind = 'ORDER_FAILED'
        # Only called at meaningful events, never at the periodic read boundary.
        run._event('DISPATCH_DECISION', f"{order['id']}：{decision['outcome']}，触发 {','.join(decision['trigger'])}",
                   order['id'], decision=decision)
        run._event(kind, text, order['id'])
        run.revision += 1


def advance(run, target):
    while True:
        future = [run.rolling['inputs'][i - 1] for i in run.rolling['pending']]
        times = [e['release_at'] for e in future]
        times += [j[key] for j in run.jobs if 'cancelled_at' not in j for key in ('start', 'return_at') if j[key] > run.elapsed]
        times += [o['deadline_at'] for o in waiting(run) if o['deadline_at'] > run.elapsed]
        times += [f['at'] for f in run.faults if f['status'] == 'PENDING']
        times += [e['until'] for e in run.emergencies.values() if not e['resolved']]
        if run.rolling['dirty']:
            times.append(run.elapsed)
        at = min([target] + [max(run.elapsed, t) for t in times if t <= target])
        run._emit_milestones(at, inclusive=False)
        run.elapsed = at
        reasons = ['INPUT_OR_RESUME'] if run.rolling['dirty'] else []
        run.rolling['dirty'] = False
        for fault in sorted(run.faults, key=lambda f: (f['at'], f['id'])):
            if fault['status'] == 'PENDING' and fault['at'] <= at:
                run._trigger_fault(fault)
                reasons.append('FAULT')
        for drone_id, emergency in sorted(run.emergencies.items()):
            if not emergency['resolved'] and emergency['until'] <= at:
                emergency['resolved'] = True
                message = '地面故障停用' if emergency.get('grounded') else '模拟应急下降结束，故障停用；未返站'
                run._event('EMERGENCY_ENDED', f'{drone_id}：'+message,
                           emergency['order_id'], drone_id=drone_id, fault_id=emergency['fault_id'])
                reasons.append('EMERGENCY_ENDED')
        before = run.event_sequence
        run._emit_milestones(at)
        new_events = [e for e in run.events if e['id'] > before]
        if any(e['kind'] == 'RETURNED' for e in new_events):
            reasons.append('DRONE_RETURNED')
        for event in sorted(future, key=lambda e: (e['release_at'], e['sequence'], e['order_id'])):
            if event['release_at'] > at:
                continue
            run.rolling['pending'].remove(event['sequence'])
            order = {'id': event['order_id'], 'created_at': event['release_at'], 'deadline_at': event['deadline_at'],
                     'payload_kg': event['payload_kg'], 'pickup_local': copy.deepcopy(event['pickup']),
                     'dropoff_local': copy.deepcopy(event['dropoff']), 'arrival_sequence': event['sequence'],
                     'dispatch_status': 'WAITING', 'accepted': False, 'candidates': [],
                     'explanation': '订单已到达，等待评估', 'dispatch_explanation': '订单已到达，等待评估'}
            run.orders.append(order)
            if run.continuous:
                order['priority'] = event['priority']
            if run.recovery is not None:
                order.update(cargo={'state': 'AT_PICKUP', 'holder_drone_id': None,
                                    'pickup_local': copy.deepcopy(order['pickup_local']), 'evidence': 'SIMULATED_PICKUP_TIMELINE_V1'},
                             recovery_status='NONE', current_attempt_id=None, attempt_count=0)
            run._event('ORDER_ARRIVED', f"{order['id']}：订单到达", order['id'], input=copy.deepcopy(event))
            run.revision += 1
            reasons.append('ORDER_ARRIVED')
        run.pending_order_count = len(run.rolling['pending'])
        if any(o['deadline_at'] <= at for o in waiting(run)):
            reasons.append('DEADLINE')
        if reasons and not run.blocked:
            dispatch(run, reasons)
            run._emit_milestones(at)
        if reasons:
            run.recording.capture(run)
        completion = run._completion_at()
        if completion is not None and completion <= run.elapsed:
            run._finish('COMPLETED')
            return
        if at >= target:
            return


def stop(run):
    for sequence in run.rolling['pending']:
        entry = run.rolling['inputs'][sequence - 1]
        run._event('INPUT_CANCELLED', '手动结束，未来订单未释放', entry['order_id'], input_sequence=sequence)
    run.rolling['pending'].clear()
    run.pending_order_count = 0
    for order in waiting(run):
        order.update(dispatch_status='STOPPED', explanation='运行手动结束，等待订单未执行')
        run._event('ORDER_STOPPED', order['explanation'], order['id'])


def summary(run):
    pending = waiting(run)
    busy = {j['drone_id'] for j in run.jobs if 'cancelled_at' not in j and j['return_at'] > run.elapsed}
    unavailable = set(run.emergencies)
    departed = {e['order_id'] for e in run.events if e['kind'] == 'DEPARTED'}
    waits = [j['start'] - j['created_at'] for j in run.jobs if j['id'] in departed]
    legs = run.jobs
    if run.coordinated:
        from backend.trip_coordination import by_order
        legs = by_order(run).values()
        waits = [j['start'] - j['created_at'] for j in legs if j['start'] <= run.elapsed]
    if run.recovery is not None:
        first = {}
        for event in run.events:
            if event['kind'] == 'DEPARTED':
                first.setdefault(event['order_id'], event['time'])
        waits = [first[o['id']] - o['created_at'] for o in run.orders if o['id'] in first]
    return {'mode': 'rolling', 'waiting_count': len(pending), 'future_count': len(run.rolling['pending']),
            'stopped_waiting_count': sum(o.get('dispatch_status') == 'STOPPED' for o in run.orders),
            'assigned_unfinished_count': sum(o['accepted'] and o.get('dispatch_status') != 'WAITING' and o.get('outcome') != 'FAILED'
                and not any(j['id'] == o['id'] and j['delivered_at'] <= run.elapsed for j in legs) for o in run.orders),
            'available_drone_count': 0 if run.state == 'STOPPED' or run.blocked else len(run.scene['drones']) - len(busy | unavailable),
            'busy_drone_count': len(busy - unavailable), 'unavailable_drone_count': len(unavailable),
            'waiting_seconds_by_order': {o['id']: run.elapsed - o['created_at'] for o in pending},
            'average_start_wait_seconds': sum(waits) / len(waits) if waits else None, 'start_wait_sample_count': len(waits)}
