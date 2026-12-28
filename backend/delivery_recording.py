"""Capture actual simulation progression; history reads never invoke this recorder."""
import copy
import hashlib
import json
import math

BASE_SECONDS = 5
MAX_REGULAR_FRAMES = 4000
ORDER_STATE_KEYS = ('id', 'accepted', 'state', 'drone_id', 'outcome', 'overdue', 'late_delivered', 'fault_id')
ROLLING_ORDER_KEYS = ('dispatch_status', 'arrival_sequence', 'created_at', 'deadline_at', 'assigned_at', 'start_at', 'start_wait_seconds')
RECOVERY_ORDER_KEYS = ('cargo', 'recovery_status', 'recovery_reason', 'current_attempt_id', 'attempt_count', 'attempts')


class DeliveryRecording:
    preview = False

    def __init__(self, start_time=0, origin='recorded', checkpoint=None):
        self.data = copy.deepcopy(checkpoint) if checkpoint else {
            'version': 1, 'origin': origin, 'start_time': start_time,
            'last_time': None, 'sequence': 0, 'stride': 1,
            'order_states': {}, 'signature': None, 'pending': [],
        }

    def checkpoint(self):
        return copy.deepcopy(self.data)

    def _storage_checkpoint(self):
        """Borrowed nested state; only encode it while holding the owning run lock."""
        return dict(self.data)

    def capture(self, run, kind='key', sample_tick=None):
        if self.preview:
            return
        # This private projection owns its mutable values. It deliberately does
        # not construct UI candidates, event tails, inputs, plans or stations.
        snapshot = run._snapshot_current(include_plan=False, for_recording=True)
        orders = {order['id']: {key: order.get(key) for key in ORDER_STATE_KEYS}
                  for order in snapshot['orders']}
        if run.rolling is not None:
            for order in snapshot['orders']:
                orders[order['id']].update({key: order.get(key) for key in
                    ROLLING_ORDER_KEYS})
        if run.recovery is not None:
            for order in snapshot['orders']:
                orders[order['id']].update({key: order.get(key) for key in RECOVERY_ORDER_KEYS})
        changes = [value for key, value in orders.items() if self.data['order_states'].get(key) != value]
        frame = {'time': run.elapsed, 'state': run.state, 'speed': run.speed,
                 'end_reason': run.end_reason, 'drones': snapshot['drones'],
                 'event_sequence': run.event_sequence, 'metrics': snapshot['metrics']}
        if 'dispatch' in snapshot:
            frame['dispatch'] = snapshot['dispatch']
        signature = hashlib.sha256(json.dumps({**frame, 'orders': orders}, sort_keys=True).encode()).hexdigest()
        if signature == self.data['signature']:
            return
        self.data['sequence'] += 1
        self.data['pending'].append({**frame, 'seq': self.data['sequence'],
            'kind': 'state' if changes else kind, 'sample_tick': sample_tick if not changes and kind == 'sample' else None,
            'order_changes': changes})
        self.data.update(last_time=run.elapsed, order_states=orders, signature=signature)

    def advance(self, run, until, inclusive, due):
        """Capture before future faults/reroutes can replace the executed trajectory."""
        def emit(entry):
            at, kind, text, order_id, marker = entry
            run._emitted.add(marker)
            details = {}
            if run.recovery is not None:
                from backend.delivery_recovery import milestone
                job = next(j for j in run.jobs if j['attempt_id'] == marker[0])
                milestone(run, job, kind, at)
                details = {'attempt_id': job['attempt_id'], 'drone_id': job['drone_id']}
            run._event(kind, f'{order_id}：{text}', order_id, at, **details)

        if run.continuous:
            sequence = ('CHARGE_COMPLETED', 'CHARGE_STARTED', 'DEPARTED', 'PICKUP', 'DELIVERING',
                        'DELIVERED', 'RETURNING', 'RETURNED')
            due = sorted(due, key=lambda e: (e[0], sequence.index(e[1]), e[3]))
        else:
            due = sorted(due)
        if self.preview or run.state != 'RUNNING':
            for entry in due:
                emit(entry)
            return
        stride = self.data['stride']
        while (until - self.data['start_time']) / (BASE_SECONDS * stride) > MAX_REGULAR_FRAMES:
            stride *= 2
        if stride != self.data['stride']:
            self.data['stride'] = stride
            self.data['pending'] = [frame for frame in self.data['pending']
                                    if frame['sample_tick'] is None or frame['sample_tick'] % stride == 0]
        previous = run.elapsed
        lower = max(previous, self.data['start_time'], self.data['last_time'] or 0)
        valid = lambda at: lower <= at and (at <= until if inclusive else at < until)
        keys = {entry[0] for entry in due if valid(entry[0])}
        for job in run.jobs:
            if 'cancelled_at' not in job:
                keys.update(point['time'] for point in job['timeline'] if valid(point['time']))
                keys.update(job[key] for key in ('charge_start', 'deadline_at') if valid(job[key]))
        first_tick = math.ceil(lower / (BASE_SECONDS * stride)) * stride
        last_tick = math.floor(until / (BASE_SECONDS * stride)) * stride
        regular = {tick * BASE_SECONDS: tick for tick in range(first_tick, last_tick + 1, stride)
                   if valid(tick * BASE_SECONDS)}
        cursor = 0
        try:
            for at in sorted(keys | regular.keys()):
                while cursor < len(due) and due[cursor][0] <= at:
                    emit(due[cursor]); cursor += 1
                run.elapsed = at
                self.capture(run, 'key' if at in keys else 'sample', regular.get(at))
            for entry in due[cursor:]:
                emit(entry)
        finally:
            run.elapsed = previous

    def committed(self):
        self.data['pending'].clear()
