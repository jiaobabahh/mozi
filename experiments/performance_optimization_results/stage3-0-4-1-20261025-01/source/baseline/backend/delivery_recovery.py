"""Conservative, opt-in recovery. Goods never move between aircraft here."""
import copy
import math

VERSION = 'uncollected-recovery-v1'


def new_state(limit):
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 3:
        raise ValueError('恢复重派上限必须为 1–3 次')
    return {'version': VERSION, 'max_reassignments': limit, 'attempts': [], 'decisions': []}


def validate(run):
    data = run.recovery
    if run.rolling is None or data['version'] != VERSION:
        raise ValueError('恢复检查点协议不兼容')
    new_state(data['max_reassignments'])
    attempts = data['attempts']
    if len(attempts) > 800 or len({a['id'] for a in attempts}) != len(attempts):
        raise ValueError('恢复尝试数量无效或标识重复')
    orders = {o['id']: o for o in run.orders}
    drones = {d['id'] for d in run.scene['drones']}
    ids = {a['id'] for a in attempts}
    for oid in orders:
        group = [a for a in attempts if a['order_id'] == oid]
        if [a['number'] for a in group] != list(range(1,len(group)+1)) or len(group)>data['max_reassignments']+1:
            raise ValueError('恢复尝试顺序或重试上限无效')
    for a in attempts:
        if (a['order_id'] not in orders or a['drone_id'] not in drones or a['id']!=f"{a['order_id']}::attempt:{a['number']}"
                or a['job']['attempt_id']!=a['id'] or a['job']['drone_id']!=a['drone_id']
                or a['job']['id']!=a['order_id']):
            raise ValueError('恢复尝试归属不一致')
    for job in run.jobs:
        if job.get('attempt_id') not in ids or ('cancelled_at' not in job
                and orders[job['id']].get('current_attempt_id') != job['attempt_id']):
            raise ValueError('当前任务与恢复尝试不一致')


def marker(job, kind):
    return job.get('attempt_id', job['id']), kind


def custody(run, order, job):
    """Pickup arrival starts an ambiguous handover; depart_at confirms custody."""
    source = order.get('cargo', {})
    if (source.get('evidence') != 'SIMULATED_PICKUP_TIMELINE_V1'
            or source.get('pickup_local') != order['pickup_local'] or source.get('state') not in
            ('AT_PICKUP', 'UNKNOWN', 'ON_DRONE', 'DELIVERED')):
        return {'state': 'UNKNOWN', 'holder_drone_id': None}
    if source.get('state') == 'UNKNOWN' or not job:
        return copy.deepcopy(source or {'state': 'UNKNOWN', 'holder_drone_id': None})
    if 'cancelled_at' in job:
        return copy.deepcopy(source)
    times = [job.get(k) for k in ('start', 'pickup_at', 'depart_at', 'delivered_at', 'return_at')]
    if not all(isinstance(t, (int, float)) and math.isfinite(t) for t in times) or times != sorted(times):
        return {'state': 'UNKNOWN', 'holder_drone_id': None}
    if marker(job, 'DELIVERED') in run._emitted:
        state = 'DELIVERED'
    elif run.elapsed < job['pickup_at']:
        state = 'AT_PICKUP'
    elif run.elapsed < job['depart_at']:
        state = 'UNKNOWN'
    else:
        state = 'ON_DRONE'
    return {'state': state, 'holder_drone_id': job['drone_id'] if state == 'ON_DRONE' else None,
            'pickup_local': copy.deepcopy(order['pickup_local']), 'evidence': 'SIMULATED_PICKUP_TIMELINE_V1'}


def assigned(run, order, job):
    previous = [a for a in run.recovery['attempts'] if a['order_id'] == order['id']]
    number = len(previous) + 1
    attempt_id = f"{order['id']}::attempt:{number}"
    job.update(attempt_id=attempt_id, attempt_number=number)
    attempt = {'id': attempt_id, 'order_id': order['id'], 'number': number, 'drone_id': job['drone_id'],
               'assigned_at': run.elapsed, 'status': 'ASSIGNED', 'job': copy.deepcopy(job)}
    run.recovery['attempts'].append(attempt)
    order.update(current_attempt_id=attempt_id, attempt_count=number,
                 recovery_status='REASSIGNED' if previous else 'NONE')
    if previous:
        run._event('ORDER_REASSIGNED', f"{order['id']}：第 {number} 次尝试由 {job['drone_id']} 接手，仍从原取货点取货",
                   order['id'], drone_id=job['drone_id'], attempt_id=attempt_id,
                   recovery={'previous_attempt_id': previous[-1]['id'], 'new_attempt_id': attempt_id,
                             'new_drone_id': job['drone_id'], 'number': number})


def milestone(run, job, kind, at):
    attempt = next(a for a in run.recovery['attempts'] if a['id'] == job['attempt_id'])
    attempt['job'] = copy.deepcopy(job)
    statuses = {'DEPARTED': 'ACTIVE', 'DELIVERED': 'DELIVERED', 'RETURNED': 'RETURNED'}
    if kind in statuses:
        attempt['status'] = statuses[kind]
    if kind == 'RETURNED':
        attempt['ended_at'] = at


def interrupted(run, order, job, fault):
    """Called before cancellation: classify goods using the actual old attempt."""
    cargo = custody(run, order, job)
    old_phase = run.order_state(job)
    delivered = marker(job, 'DELIVERED') in run._emitted
    attempt = next(a for a in run.recovery['attempts'] if a['id'] == job['attempt_id'])
    allowed = (not delivered and cargo['state'] == 'AT_PICKUP'
               and order.get('outcome') != 'FAILED' and order.get('dispatch_status') == 'ASSIGNED'
               and attempt['number'] <= run.recovery['max_reassignments'])
    reason = ('未到取货点，货物仍在原取货点，可重新入队' if allowed else
              '订单已送达，禁止重派' if delivered else
              '恢复次数已达上限' if attempt['number'] > run.recovery['max_reassignments'] else
              '货物已随故障机，未实施地面回收，禁止凭空重派' if cargo['state'] == 'ON_DRONE' else
              '货物保管状态未知或订单不可恢复，禁止自动重派')
    decision = {'order_id': order['id'], 'attempt_id': attempt['id'], 'drone_id': job['drone_id'],
                'fault_id': fault['id'], 'fault_kind': fault['kind'], 'at': run.elapsed,
                'phase_before_fault': old_phase, 'cargo': cargo, 'eligible': allowed, 'reason': reason,
                'reassignment_number': attempt['number']}
    run.recovery['decisions'].append(copy.deepcopy(decision))
    attempt.update(status='INTERRUPTED_AFTER_DELIVERY' if delivered else 'FAILED', ended_at=run.elapsed,
                   fault_id=fault['id'], cargo_at_failure=cargo, recovery_decision=copy.deepcopy(decision))
    order['cargo'] = cargo
    run._event('ATTEMPT_INTERRUPTED', f"{order['id']} / {attempt['id']}：{reason}", order['id'],
               drone_id=job['drone_id'], fault_id=fault['id'], attempt_id=attempt['id'], recovery=copy.deepcopy(decision))
    return allowed, delivered, reason


def after_failure(run, order, job, fault, decision):
    allowed, delivered, reason = decision
    attempt = next(a for a in run.recovery['attempts'] if a['id'] == job['attempt_id'])
    attempt['job'] = copy.deepcopy(job)
    if delivered:
        return
    if allowed:
        order.update(dispatch_status='WAITING', recovery_status='WAITING', drone_id=None,
                     current_attempt_id=None, explanation=reason, dispatch_explanation=reason)
        for key in ('outcome', 'failed_at', 'fault_id', 'assigned_at', 'policy'):
            order.pop(key, None)
        # A failed attempt is not an order failure. The original admission stays true.
        run._event('RECOVERY_QUEUED', f"{order['id']}：{reason}", order['id'],
                   fault_id=fault['id'], attempt_id=attempt['id'], recovery=copy.deepcopy(attempt['recovery_decision']))
    else:
        order.update(recovery_status='UNRECOVERABLE', recovery_reason=reason)


def exhausted(run, order, reason):
    order.update(outcome='FAILED', failed_at=run.elapsed, dispatch_status='FAILED',
                 recovery_status='UNRECOVERABLE', recovery_reason=reason)
    run._event('RECOVERY_EXHAUSTED', f"{order['id']}：恢复无法继续，{reason}", order['id'])


def project(run, orders, drones):
    jobs = {j['id']: j for j in run.jobs}
    for order in orders:
        job = jobs.get(order['id'])
        order['cargo'] = custody(run, order, job)
        order['attempts'] = [{k: copy.deepcopy(v) for k, v in a.items() if k != 'job'}
                             for a in run.recovery['attempts'] if a['order_id'] == order['id']]
        if job and 'cancelled_at' in job and order.get('dispatch_status') == 'WAITING':
            order.update(start_at=None, estimated_delivery_at=None, start_wait_seconds=None,
                         overdue=run.elapsed > order['deadline_at'], late_delivered=False)
    for drone in drones:
        order = next((o for o in orders if o['id'] == drone['order_id']), None)
        # An emergency's association is with the interrupted attempt, even after reassigning the order.
        emergency = run.emergencies.get(drone['id'])
        if emergency:
            drone['attempt_id'] = emergency.get('attempt_id')
            drone['cargo'] = copy.deepcopy(emergency.get('cargo', {'state': 'UNKNOWN'}))
        elif order:
            drone['attempt_id'] = order.get('current_attempt_id')
            drone['cargo'] = copy.deepcopy(order['cargo'])


def metrics(run):
    admitted = {o['id'] for o in run.orders if o['accepted']}
    successful = {o['id'] for o in run.orders if o['id'] in admitted and o.get('outcome') != 'FAILED'}
    jobs = [j for j in run.jobs if j['id'] in successful]
    completed = [j for j in jobs if marker(j, 'DELIVERED') in run._emitted]
    durations = sorted(j['delivered_at'] - j['created_at'] for j in completed)
    attempts = run.recovery['attempts']
    return {'accepted': len(admitted), 'rejected': sum(not o['accepted'] and o.get('dispatch_status') == 'REJECTED' for o in run.orders),
            'failed': sum(o.get('outcome') == 'FAILED' for o in run.orders),
            'delivered': len(completed), 'on_time': sum(j['delivered_at'] <= j['deadline_at'] for j in completed),
            'late_delivered': sum(j['delivered_at'] > j['deadline_at'] for j in completed),
            'overdue': sum('cancelled_at' not in j and j['delivered_at'] > run.elapsed > j['deadline_at'] for j in jobs),
            'average_delivery_seconds': sum(durations)/len(durations) if durations else None,
            'p95_delivery_seconds': durations[max(0, math.ceil(len(durations)*.95)-1)] if durations else None,
            'planned_distance_m': sum(a['job']['distance_m'] for a in attempts),
            'attempt_failed_count': sum(a['status'] == 'FAILED' for a in attempts),
            'reassigned_count': sum(a['number'] > 1 for a in attempts),
            'recovered_delivered_count': sum(j['attempt_number'] > 1 for j in completed)}
