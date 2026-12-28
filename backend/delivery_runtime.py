"""Server-owned, monotonic delivery runs. No commands are sent to real aircraft."""
import copy
import math
import time
from datetime import datetime, timezone
from dataclasses import asdict
from threading import RLock
from uuid import uuid4
from backend.charging_queue import (
    earliest_charging_start,
    station_charging_reservations,
)
from backend.delivery_policy import DEFAULT_DISTANCE_TOLERANCE, select_candidate, validate_policy
from backend.delivery_recording import DeliveryRecording, ORDER_STATE_KEYS, ROLLING_ORDER_KEYS, RECOVERY_ORDER_KEYS
from backend import trip_coordination as trips

from algorithms.city_delivery import (
    Block, LocalFrame, VisibilityPlanner, make_scenario, length,
    RESERVE, DRAIN_PER_KM, CHARGE_PER_SECOND, SERVICE_SECONDS,
)


class DeliveryRun:
    def __init__(self, lon, lat, seed=42, order_count=0, city_name='自定义城市',
                 deadline_seconds=3600, method='shortest', clock=time.monotonic, scenario=None, include_scenario_orders=True,
                 distance_tolerance=DEFAULT_DISTANCE_TOLERANCE, pending_order_count=0,
                  dispatch_mode='reserved', release_schedule=None, recovery_enabled=False, max_reassignments=2,
                  continuous=None):
        if dispatch_mode not in ('reserved', 'rolling') or (release_schedule is not None and dispatch_mode != 'rolling'):
            raise ValueError('释放计划需要滚动调度模式')
        from backend import delivery_rolling
        self.dispatch_mode = dispatch_mode
        self.rolling = delivery_rolling.new_state() if dispatch_mode == 'rolling' else None
        if continuous is not None:
            if not self.rolling or recovery_enabled or not scenario or release_schedule is not None:
                raise ValueError('连续调度须从独立的滚动场景创建')
            self.rolling['continuous'] = copy.deepcopy(continuous)
        if recovery_enabled and dispatch_mode != 'rolling':
            raise ValueError('自动恢复需要滚动调度模式')
        from backend.delivery_recovery import new_state
        self.recovery = new_state(max_reassignments) if recovery_enabled else None
        validate_policy(method, distance_tolerance)
        self.distance_tolerance = distance_tolerance
        self.id = uuid4().hex
        self.lock = RLock()
        self.clock = clock
        self.anchor = clock()
        self.elapsed = 0.0
        self.speed = 30.0
        self.state = 'READY'
        self.end_reason = None
        # Finite external release schedules must reserve work before starting.
        # An empty interactive run remains open until its first order arrives.
        self.pending_order_count = pending_order_count
        self.blocked = False
        self.revision = 0
        self.dispatch_snapshot = False
        self.scenario_document = None
        if scenario is not None:
            from backend.delivery_scenarios import ScenarioDocument, build_scene
            document = ScenarioDocument.model_validate(scenario)
            self.dispatch_snapshot = document.dispatch_snapshot
            self.scenario_document = document.model_dump(mode='json') if self.dispatch_snapshot else copy.deepcopy(scenario)
            self.scene = build_scene(document)
        else:
            self.scene = make_scenario(lon, lat, seed, order_count)
        self.frame = self.scene['frame']
        self.seed, self.city_name, self.method = seed, city_name, method
        self.deadline_seconds = deadline_seconds
        self.planner = VisibilityPlanner(self.scene['blocks'])
        self.jobs, self.orders, self.events, self.commands = [], [], [], {}
        self.history = []
        self.zones = []
        self.faults = []
        self.emergencies = {}
        self.event_sequence = 0
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.started_at = None
        self.ended_at = None
        self.saved_at = None
        self.recovered_at = None
        self.recording = DeliveryRecording()
        if self.continuous:
            from backend.delivery_continuous import initialize
            initialize(self)
        self._event('CREATED', '运行实例已创建；等待启动')
        if self.dispatch_snapshot:
            if self.rolling is not None or pending_order_count or not include_scenario_orders:
                raise ValueError('调度快照只可按原有任务运行')
            from backend.delivery_dispatch import install_dispatch
            install_dispatch(self, document)
        self.recording.capture(self)
        if self.dispatch_snapshot:
            return
        if release_schedule is not None:
            from backend.delivery_evaluation import validate_release_schedule
            release_schedule = validate_release_schedule(scenario, release_schedule)
        releases = {r['order_id']: r['released_at'] for r in release_schedule or []}
        for order in self.scene['orders'] if include_scenario_orders else []:
            timing = {}
            if self.rolling is not None:
                timing['release_at'] = releases.get(order['id'], 0)
            if self.continuous:
                rule = self.continuous['tasks'][order['id']]
                timing = dict(release_at=rule['at'], deadline_at=rule['deadline'])
            self.add_order(order['pickup'], order['dropoff'], order['payload'], order.get('deadline_seconds', deadline_seconds),
                           order_id=order['id'] if scenario is not None or self.rolling is not None else None,
                           **timing)

    @property
    def continuous(self):
        return self.rolling.get('continuous') if self.rolling is not None else None

    @property
    def coordinated(self):
        return bool(self.continuous and self.continuous.get('coordinated'))

    @property
    def city_network(self):
        return bool(self.continuous and self.continuous.get('city_network'))

    def to_record(self):
        """Exact checkpoint, separate from the portable, recomputed scene export."""
        return self._record_payload(copy.deepcopy, self.recording.checkpoint())

    def _record_for_storage(self):
        """Borrowed view for synchronous encoding under self.lock, never expose it."""
        return self._record_payload(lambda value: value, self.recording._storage_checkpoint())

    def _record_payload(self, clone, recording):
        fields = ('id', 'elapsed', 'speed', 'state', 'blocked', 'revision', 'seed',
                  'city_name', 'method', 'deadline_seconds', 'jobs', 'orders', 'events',
                  'commands', 'history', 'zones', 'event_sequence', 'created_at',
                  'saved_at', 'recovered_at', 'scenario_document', 'end_reason', 'pending_order_count',
                  'faults', 'emergencies', 'started_at', 'ended_at')
        record = {key: clone(getattr(self, key)) for key in fields}
        record.update(recording=recording, schema_version=1, algorithm_version='delivery-runtime-v2' if self.method == 'distance_eta' else 'delivery-runtime-v1',
                      **({'distance_tolerance': self.distance_tolerance} if self.method == 'distance_eta' else {}),
                      milestones=[list(marker) for marker in sorted(self._emitted)],
                      scene={**clone(self.scene), 'frame': asdict(self.frame),
                             'blocks': [asdict(block) for block in self.scene['blocks']]})
        if self.rolling is not None:
            record.update(dispatch_mode='rolling', rolling=clone(self.rolling), algorithm_version='delivery-runtime-rolling-v1')
        if self.recovery is not None:
            record.update(recovery=clone(self.recovery), algorithm_version='delivery-runtime-recovery-v1')
        return record

    @classmethod
    def from_record(cls, record, clock=time.monotonic, recover=False):
        if record.get('schema_version') != 1 or record.get('algorithm_version') not in ('delivery-runtime-v1', 'delivery-runtime-v2', 'delivery-runtime-rolling-v1', 'delivery-runtime-recovery-v1'):
            raise ValueError('保存的运行版本不兼容，不能自动恢复')
        from backend.delivery_scenarios import ScenarioDocument, validate_checkpoint_fleet
        fleet = record.get('scene', {}).get('drones')
        document = record.get('scenario_document')
        dispatch_snapshot = bool(document and any(o.get('dispatch') is not None for o in document['orders']))
        if dispatch_snapshot:
            doc = ScenarioDocument.model_validate(document)
            if ([d['id'] for d in fleet] != [d.id for d in doc.drones]
                    or record.get('zones') or record.get('faults') or record.get('rolling')):
                raise ValueError('调度快照与保存的运行状态不一致')
        else:
            validate_checkpoint_fleet(fleet)
        run = cls.__new__(cls)
        data = copy.deepcopy(record)
        for key in ('schema_version', 'algorithm_version', 'milestones'):
            data.pop(key)
        recording = data.pop('recording', None)
        data.pop('archive_snapshot', None)
        run.__dict__.update(data)
        run.dispatch_snapshot = dispatch_snapshot
        run.scenario_document = data.get('scenario_document')
        run.end_reason = data.get('end_reason')
        run.started_at = data.get('started_at')
        run.ended_at = data.get('ended_at')
        run.pending_order_count = data.get('pending_order_count', 0)
        run.dispatch_mode = data.get('dispatch_mode', 'reserved')
        run.rolling = data.get('rolling')
        run.recovery = data.get('recovery')
        if (run.dispatch_mode == 'rolling') != (run.rolling is not None):
            raise ValueError('滚动调度检查点不完整')
        run.faults = data.get('faults', [])
        run.emergencies = data.get('emergencies', {})
        run.distance_tolerance = data.get('distance_tolerance', DEFAULT_DISTANCE_TOLERANCE)
        validate_policy(run.method, run.distance_tolerance)
        run.lock, run.clock, run.anchor = RLock(), clock, clock()
        run.frame = LocalFrame(**run.scene['frame'])
        run.scene['frame'] = run.frame
        run.scene['blocks'] = [Block(**block) for block in run.scene['blocks']]
        run.scene['homes'] = [tuple(point) for point in run.scene['homes']]
        for drone in run.scene['drones']:
            drone['home'] = tuple(drone['home'])
        for order in run.scene['orders']:
            order['pickup'], order['dropoff'] = tuple(order['pickup']), tuple(order['dropoff'])
        run.commands = {key: (value[0], (tuple(value[1][0]), tuple(value[1][1]), value[1][2], value[1][3]))
                        for key, value in run.commands.items()}
        run._milestones = {tuple(marker) for marker in record['milestones']}
        if (record['algorithm_version'] == 'delivery-runtime-recovery-v1') != (run.recovery is not None):
            raise ValueError('恢复协议与检查点状态不一致')
        if run.recovery is not None:
            from backend.delivery_recovery import validate
            validate(run)
        run.planner = VisibilityPlanner(run.scene['blocks'] + [Block(z['x'], z['y'], z['half']) for z in run.zones])
        if run.continuous is not None:
            from backend.delivery_continuous import initialize
            initialize(run)
        run.recording = DeliveryRecording(start_time=run.elapsed, origin='legacy_checkpoint', checkpoint=recording)
        if recording is None:
            run.recording.capture(run)
        if recover and run.state == 'RUNNING':
            run.state = 'PAUSED'
            run.recovered_at = datetime.now(timezone.utc).isoformat()
            run._event('RECOVERED', '服务重启后已恢复到最近保存时刻；运行已暂停，点击继续运行后推进，停机期间不补跑')
            run.recording.capture(run)
        return run

    def restore(self, record, anchor):
        """Roll back a failed operation without changing the clock or the lock held by its caller."""
        restored = type(self).from_record(record, clock=self.clock)
        restored.anchor = anchor
        restored.lock = self.lock
        self.__dict__ = restored.__dict__

    def _event(self, kind, message, order_id=None, at=None, **details):
        self.event_sequence += 1
        self.events.append({'id': self.event_sequence, 'time': self.elapsed if at is None else at,
                            'kind': kind, 'message': message, 'order_id': order_id, **details})

    def _completion_at(self):
        """No empty-stream, blocked, unresolved, flying or future-release completion."""
        if not self.orders or self.blocked or self.pending_order_count:
            return None
        if self.rolling is not None and any(o.get('dispatch_status') == 'WAITING' for o in self.orders):
            return None
        jobs = trips.by_order(self)
        for order in self.orders:
            if order['accepted'] and order.get('outcome') != 'FAILED' and order['id'] not in jobs:
                return None
        # Even an orphaned or failed order's remaining flight is a safety barrier.
        # Include every milestone, not just delivery, to drain due events first.
        return max(
            [order.get('failed_at', order['created_at']) for order in self.orders]
            + [job[key] for job in self.jobs if 'cancelled_at' not in job
               for key in ('start', 'pickup_at', 'depart_at', 'delivered_at', 'return_at')]
            + [job['flight_ended_at'] for job in self.jobs if 'cancelled_at' in job]
            + [emergency['until'] for emergency in self.emergencies.values()]
        )

    def _finish(self, reason):
        if self.state == 'STOPPED':
            return
        if self.rolling is not None and reason == 'MANUAL':
            from backend.delivery_rolling import stop
            stop(self)
        self.state, self.end_reason = 'STOPPED', reason
        self.ended_at = datetime.now(timezone.utc).isoformat()
        for fault in self.faults:
            if fault['status'] == 'PENDING':
                self._skip_fault(fault, '运行已结束，未满足触发条件')
        self.revision += 1
        if reason == 'COMPLETED':
            metrics = self.metrics()
            self._event('COMPLETED', f"本轮处理完成：已送达 {metrics['delivered']} 单，"
                        f"未派出 {metrics['rejected']} 单，失败 {metrics['failed']} 单；所有飞行任务已结束")
        else:
            self._event('CONTROL', '运行已手动结束',
                        **({'control': {'action': 'stop', 'speed': self.speed}} if self.rolling is not None else {}))
        self.recording.capture(self)

    def sync(self):
        now = self.clock()
        if self.state == 'STOPPED':
            self.anchor = now
            return
        target = self.elapsed + max(0, now - self.anchor) * self.speed if self.state == 'RUNNING' else self.elapsed
        self.anchor = now
        if self.state != 'RUNNING':
            self._emit_milestones(self.elapsed)
            return
        if self.rolling is not None:
            from backend.delivery_rolling import advance
            advance(self, target)
            return
        # Process fault boundaries before equal-time takeoff/delivery milestones.
        # Large clock jumps and many small steps therefore produce the same result.
        while True:
            completion = self._completion_at()
            end = min(target, max(self.elapsed, completion)) if completion is not None else target
            boundaries = [f['at'] for f in self.faults if f['status'] == 'PENDING' and f['at'] <= end]
            boundaries += [e['until'] for e in self.emergencies.values() if not e['resolved'] and e['until'] <= end]
            boundary = max(self.elapsed, min(boundaries)) if boundaries else end
            self._emit_milestones(boundary, inclusive=False)
            self.elapsed = boundary
            boundary_changed = False
            for fault in sorted(self.faults, key=lambda f: (f['at'], f['id'])):
                if fault['status'] == 'PENDING' and fault['at'] <= boundary:
                    self._trigger_fault(fault)
                    boundary_changed = True
            for drone_id, emergency in sorted(self.emergencies.items()):
                if not emergency['resolved'] and emergency['until'] <= boundary:
                    emergency['resolved'] = True
                    boundary_changed = True
                    self._event('EMERGENCY_ENDED', f'{drone_id}：模拟应急下降结束，已故障停用；未返站',
                                emergency['order_id'], at=emergency['until'], drone_id=drone_id,
                                fault_id=emergency['fault_id'])
            self._emit_milestones(boundary)
            if boundary_changed:
                self.recording.capture(self)
            completion = self._completion_at()
            if completion is not None and completion <= self.elapsed:
                self._finish('COMPLETED')
                break
            if boundary >= target:
                break

    def _emit_milestones(self, until, inclusive=True):
        failed = {order['id'] for order in self.orders if order.get('outcome') == 'FAILED'}
        due = []
        for job in self.jobs:
            if 'cancelled_at' in job:
                continue
            milestones = [('start', 'DEPARTED', '起飞前往取货'),
                                    ('pickup_at', 'PICKUP', '到达取货点'),
                                    ('depart_at', 'DELIVERING', '取货完成，开始配送'),
                                    ('delivered_at', 'DELIVERED', '配送完成'),
                                    ('return_at', 'RETURNED', '已返回站点')]
            if self.continuous:
                if job['charge_seconds']:
                    milestones.extend([('charge_start', 'CHARGE_STARTED', '开始充电'),
                                       ('start', 'CHARGE_COMPLETED', '充电完成，释放充电位')])
                if job['return_at'] > job['delivered_at']:
                    milestones.append(('delivered_at', 'RETURNING', '自动返航至基地'))
            for key, kind, text in milestones:
                marker = (job.get('attempt_id', job['id']), kind)
                if kind == 'DELIVERED' and job.get('manifest'):
                    for parcel in job['manifest']:
                        receipt = (job['attempt_id']+'/'+parcel['id'],kind)
                        at = parcel['delivered_at']
                        if (at <= until if inclusive else at < until) and receipt not in self._emitted and self.state != 'READY':
                            due.append((at,kind,'合送订单已交付',parcel['id'],receipt))
                    continue
                if kind == 'CHARGE_COMPLETED' and job.get('separation_seconds'):
                    at = job['charge_start'] + job['charge_seconds']
                    if (at <= until if inclusive else at < until) and marker not in self._emitted and self.state != 'READY':
                        due.append((at,kind,text,job['id'],marker))
                    continue
                if self.dispatch_snapshot or job.get('loaded'):
                    loaded = job.get('loaded') or job['depart_at'] == 0
                    if (self.dispatch_snapshot and kind == 'RETURNED') or (loaded and kind in ('DEPARTED', 'PICKUP')):
                        continue
                    if kind == 'DELIVERING' and loaded:
                        text = '从当前配送位置继续'
                if kind == 'DELIVERED' and job['id'] in failed:
                    continue
                if (job[key] <= until if inclusive else job[key] < until) and marker not in self._emitted and self.state != 'READY':
                    due.append((job[key], kind, text, job['id'], marker))
        self.recording.advance(self, until, inclusive, due)

    def schedule_fault(self, fault_id, kind, at, order_id=None, drone_id=None):
        """Idempotent software-only injection; all trigger times are simulation seconds."""
        if self.continuous and not (self.coordinated and kind=='DRONE_FAILURE' and drone_id):
            raise ValueError('请在独立仿真中演练设备故障')
        self._require_editable()
        spec = {'id': fault_id, 'kind': kind, 'at': at, 'order_id': order_id, 'drone_id': drone_id}
        previous = next((f for f in self.faults if f['id'] == fault_id), None)
        if previous:
            if any(previous[key] != value for key, value in spec.items()):
                raise ValueError('同一故障编号不能使用不同参数')
            return fault_id
        self.sync()
        if self.state == 'STOPPED':
            raise ValueError('运行已结束，不能安排故障')
        if not isinstance(fault_id, str) or not 1 <= len(fault_id) <= 100 or len(self.faults) >= 100:
            raise ValueError('故障编号须为 1–100 字符，每次运行最多 100 条')
        if kind not in ('DRONE_FAILURE', 'ROUTE_UNREACHABLE') or not math.isfinite(at) or not self.elapsed <= at <= 100000000:
            raise ValueError('故障类型无效或触发时间早于当前仿真时间')
        if bool(order_id) == bool(drone_id):
            raise ValueError('必须且只能指定订单或无人机之一')
        if order_id and not any(o['id'] == order_id for o in self.orders) and not (
                self.rolling is not None and any(e['order_id'] == order_id for e in self.rolling['inputs'])):
            raise ValueError('订单不存在')
        if drone_id and not any(d['id'] == drone_id for d in self.scene['drones']):
            raise ValueError('无人机不存在')
        self.faults.append({**spec, 'status': 'PENDING', 'registered_at': self.elapsed})
        self.revision += 1
        self._event('FAULT_SCHEDULED', f'已安排软件仿真故障 {fault_id}：仿真 {at:.1f} 秒触发',
                    order_id, fault_id=fault_id, drone_id=drone_id,
                    **({'fault_input': copy.deepcopy(spec)} if self.rolling is not None else {}))
        self.recording.capture(self)
        return fault_id

    def _skip_fault(self, fault, reason):
        fault.update(status='SKIPPED', processed_at=self.elapsed, reason=reason)
        self._event('FAULT_SKIPPED', f"仿真故障 {fault['id']} 未执行：{reason}", fault['order_id'],
                    fault_id=fault['id'], drone_id=fault['drone_id'])

    def _trigger_fault(self, fault):
        if self.coordinated:
            from backend.delivery_coordination import interrupt
            interrupt(self,fault)
            return
        candidates = [job for job in self.jobs if 'cancelled_at' not in job
                      and (job['id'] == fault['order_id'] if fault['order_id'] else job['drone_id'] == fault['drone_id'])]
        if fault['kind'] == 'DRONE_FAILURE':
            job = next((j for j in candidates if j['start'] <= self.elapsed < j['return_at']
                        and (j['start'] < self.elapsed or (j.get('attempt_id', j['id']), 'DEPARTED') in self._emitted)), None)
        else:
            job = next((j for j in candidates if self.elapsed <= j['start']
                        and (j.get('attempt_id', j['id']), 'DEPARTED') not in self._emitted), None)
        if job is None:
            self._skip_fault(fault, '目标当前没有符合阶段的任务')
            return
        drone = next(d for d in self.scene['drones'] if d['id'] == job['drone_id'])
        fault.update(status='TRIGGERED', processed_at=self.elapsed, affected_order_id=job['id'],
                     affected_drone_id=drone['id'])
        self.revision += 1
        if fault['kind'] == 'DRONE_FAILURE':
            actual = self._drone_snapshot(drone)
            self.emergencies[drone['id']] = {'fault_id': fault['id'], 'order_id': job['id'],
                'at': self.elapsed, 'until': self.elapsed + 30, 'position': actual['position'],
                'battery': actual['battery'], 'resolved': False}
            affected = [j for j in self.jobs if j['drone_id'] == drone['id'] and j['return_at'] > self.elapsed
                        and 'cancelled_at' not in j]
            text = '飞行中故障，执行 30 秒模拟应急下降，随后停用；不代表真实飞行安全能力'
        else:
            affected = [job]
            text = '起飞前模拟路线不可达，任务失败；未起飞，飞机已释放'
        self._event('FAULT_TRIGGERED', f"{drone['id']} / {job['id']}：{text}", job['id'],
                    fault_id=fault['id'], drone_id=drone['id'])
        for affected_job in affected:
            order = next(o for o in self.orders if o['id'] == affected_job['id'])
            recovery_decision = None
            if self.recovery is not None:
                from backend.delivery_recovery import interrupted
                recovery_decision = interrupted(self, order, affected_job, fault)
                if fault['kind'] == 'DRONE_FAILURE':
                    self.emergencies[drone['id']].update(attempt_id=affected_job['attempt_id'], cargo=copy.deepcopy(order['cargo']))
            affected_job.update(cancelled_at=self.elapsed, fault_id=fault['id'],
                                flight_ended_at=self.emergencies[drone['id']]['until']
                                if fault['kind'] == 'DRONE_FAILURE' else self.elapsed)
            # A return-leg failure cannot undo a delivery already made.
            if ((affected_job.get('attempt_id', affected_job['id']), 'DELIVERED') not in self._emitted or fault['kind'] == 'ROUTE_UNREACHABLE') and not (recovery_decision and recovery_decision[0]):
                reason = text if affected_job is job else '所属无人机模拟故障停用，后续任务取消；本单未起飞'
                order.update(outcome='FAILED', failed_at=self.elapsed, fault_id=fault['id'],
                             explanation=order['dispatch_explanation'] + '；软件仿真故障：' + reason)
                self._event('ORDER_FAILED', f"{order['id']}：{reason}", order['id'],
                            fault_id=fault['id'], drone_id=drone['id'])
            if recovery_decision is not None:
                from backend.delivery_recovery import after_failure
                after_failure(self, order, affected_job, fault, recovery_decision)

    @property
    def _emitted(self):
        if not hasattr(self, '_milestones'):
            self._milestones = set()
        return self._milestones

    def control(self, action, speed=None):
        self.sync()
        if speed is not None and (not math.isfinite(speed) or not 1 <= speed <= 120):
            raise ValueError('仿真倍速必须为 1–120')
        if self.state == 'STOPPED':
            if action == 'stop':
                return
            raise ValueError('运行已结束，请创建新的运行实例')
        if action in ('start', 'resume'):
            if self.blocked:
                raise ValueError('航线受阻，先移除临时禁飞区并重新规划')
            first_start = self.state == 'READY'
            self.state = 'RUNNING'
            if self.started_at is None and (first_start or self.recording.data['origin'] == 'recorded'):
                self.started_at = datetime.now(timezone.utc).isoformat()
            if self.rolling is not None:
                self.rolling['dirty'] = True
        elif action == 'pause':
            self.state = 'PAUSED'
        elif action == 'stop':
            self._finish('MANUAL')
            return
        elif action != 'speed':
            raise ValueError('不支持的运行操作')
        if speed is not None:
            self.speed = speed
        self._event('CONTROL', {'start': '启动配送', 'resume': '继续运行', 'pause': '运行已暂停',
                               'stop': '运行已结束', 'speed': '仿真倍速已调整'}[action],
                    **({'control': {'action': action, 'speed': self.speed}} if self.rolling is not None else {}))
        self.recording.capture(self)
        self.sync()

    def _geo_to_local(self, point):
        east, north = self.frame.scales()
        return (point['lon'] - self.frame.lon) * east, (point['lat'] - self.frame.lat) * north

    def _require_editable(self):
        if self.dispatch_snapshot:
            raise ValueError('调度快照仅支持播放，请回运行中心重新计算方案')

    def _route(
        self,
        drone,
        pickup,
        dropoff,
        start,
        battery,
        charging_reservations=None,
        charging_slots=None,
    ):
        legs = [self.planner.path(drone['home'], pickup), self.planner.path(pickup, dropoff),
                self.planner.path(dropoff, drone['home'])]
        distances = [length(leg) for leg in legs]
        required = sum(distances) / 1000 * DRAIN_PER_KM
        if required + RESERVE > 100:
            raise ValueError('满电也无法保留返站储备')
        charge = (
            (100 - battery) / CHARGE_PER_SECOND
            if battery < required + RESERVE
            else 0
        )
        charge_start = start
        if charge > 0 and charging_reservations is not None:
            if charging_slots is None:
                raise ValueError("提供充电预约时必须指定充电位数量")
            charge_start = earliest_charging_start(
                ready_at=start,
                charge_seconds=charge,
                reservations=charging_reservations,
                charging_slots=charging_slots,
            )
        clock = charge_start + charge
        timeline = [{'time': clock, **self.frame.to_geo(drone['home'], drone['alt'])}]
        arrivals = []
        for index, leg in enumerate(legs):
            for a, b in zip(leg, leg[1:]):
                clock += math.dist(a, b) / drone['speed']
                timeline.append({'time': clock, **self.frame.to_geo(b, drone['alt'])})
            arrivals.append(clock)
            if index < 2:
                clock += SERVICE_SECONDS
                timeline.append({'time': clock, **self.frame.to_geo(leg[-1], drone['alt'])})
        return {'drone_id': drone['id'], 'start': charge_start + charge, 'charge_start': charge_start,
                'pickup_at': arrivals[0], 'depart_at': arrivals[0] + SERVICE_SECONDS,
                'delivered_at': arrivals[1] + SERVICE_SECONDS, 'return_at': clock,
                'distance_m': sum(distances), 'detour_m': max(0, sum(distances) -
                    math.dist(drone['home'], pickup) - math.dist(pickup, dropoff) - math.dist(dropoff, drone['home'])),
                'battery_before': 100.0 if charge else battery, 'battery_at_charge': battery,
                'battery_after': (100.0 if charge else battery) - required,
                'charge_seconds': charge, 'timeline': timeline,
                'pickup': self.frame.to_geo(pickup, drone['alt']),
                'dropoff': self.frame.to_geo(dropoff, drone['alt'])}

    def add_order(self, pickup, dropoff, payload, deadline_seconds, request_id=None, order_id=None,
                  release_at=None, deadline_at=None, priority=0, template_id=None):
        self._require_editable()
        if template_id is not None and not self.continuous:
            raise ValueError('仅连续调度支持按模板插单')
        if type(priority) is not int or priority not in (0, 1, 2) or (priority and not self.continuous):
            raise ValueError('请在连续调度中选择普通、优先或加急')
        if self.rolling is not None:
            from backend.delivery_rolling import submit
            return submit(self, pickup, dropoff, payload, deadline_seconds, request_id, order_id,
                          release_at, deadline_at, priority, template_id)
        if release_at is not None or deadline_at is not None:
            raise ValueError('定时到达和绝对截止时刻需要滚动调度模式')
        self.sync()
        pickup, dropoff = tuple(pickup), tuple(dropoff)
        fingerprint = (tuple(pickup), tuple(dropoff), payload, deadline_seconds)
        if request_id and request_id in self.commands:
            previous_id, previous_content = self.commands[request_id]
            if previous_content != fingerprint:
                raise ValueError('同一请求编号不能用于不同订单')
            return previous_id
        if self.state == 'PAUSED':
            raise ValueError('运行已暂停，继续运行后再提交新订单；暂停期间不派单')
        if self.state == 'STOPPED' or self.blocked:
            raise ValueError('当前运行已结束或航线受阻，不能接单')
        if len(self.orders) >= 200 or len(self.history) >= 400:
            raise ValueError('每个运行实例最多 200 单，请创建新实例')
        if not math.isfinite(payload) or not 0 < payload <= 100:
            raise ValueError('订单重量无效')
        if not math.isfinite(deadline_seconds) or not 60 <= deadline_seconds <= 86400:
            raise ValueError('送达时限必须为 1–1440 分钟')
        for point in (pickup, dropoff):
            if len(point) != 2 or not all(math.isfinite(v) and abs(v) <= 10000 for v in point):
                raise ValueError('取送点必须在城市中心东西、南北各 10 公里范围内')
        if order_id is None:
            number = len(self.orders) + 1
            while any(item['id'] == f'订单-{number:03d}' for item in self.orders):
                number += 1
            order_id = f'订单-{number:03d}'
        if any(item['id'] == order_id for item in self.orders):
            raise ValueError('订单编号已经存在')
        deadline = self.elapsed + deadline_seconds
        candidates, feasible = [], []
        for drone in self.scene['drones']:
            evaluation = {'drone_id': drone['id'], 'eligible': False}
            tail = next((job for job in reversed(self.jobs) if job['drone_id'] == drone['id'] and 'cancelled_at' not in job), None)
            ready = max(self.elapsed, tail['return_at'] if tail else 0)
            battery = tail['battery_after'] if tail else drone['battery']
            try:
                if drone['id'] in self.emergencies:
                    raise ValueError('模拟故障停用，不能接单')
                if payload > drone['capacity']:
                    raise ValueError('载重不足')
                # V2：取得无人机所属站点的充电位容量
                station_id = drone.get('station_id')
                charging_slots = self.scene.get(
                    'station_charging_slots', {}
                ).get(station_id)
                if charging_slots is None:
                    # 兼容旧版自动生成场景
                    job = self._route(
                        drone, pickup, dropoff, ready, battery
                    )
                else:
                    # 从已确认任务中读取该站点的充电预约
                    reservations = station_charging_reservations(
                        [j for j in self.jobs if 'cancelled_at' not in j],
                        self.scene['drones'],
                        station_id,
                    )
                    # 候选计算不修改已有充电预约
                    job = self._route(
                        drone,
                        pickup,
                        dropoff,
                        ready,
                        battery,
                        charging_reservations=reservations,
                        charging_slots=charging_slots,
                    )
                evaluation.update(distance_m=job['distance_m'], delivered_at=job['delivered_at'],
                                  wait_seconds=job['start'] - self.elapsed)
                if job['delivered_at'] > deadline:
                    raise ValueError('排队、充电和飞行后将超过送达时限')
                evaluation.update(eligible=True, reason='载重、电量、航线和送达时限均满足')
                score = math.dist(drone['home'], pickup) if self.method == 'nearest' else job['distance_m']
                feasible.append((score, job['delivered_at'], drone['id'], job))
            except ValueError as error:
                evaluation['reason'] = str(error)
            candidates.append(evaluation)
        record = {'id': order_id, 'created_at': self.elapsed, 'deadline_at': deadline,
                  'payload_kg': payload, 'pickup_local': list(pickup), 'dropoff_local': list(dropoff),
                  'candidates': candidates}
        if feasible:
            job = select_candidate(feasible, self.method, self.distance_tolerance)[3]
            if self.method == 'distance_eta':
                minimum = min(item[0] for item in feasible)
                limit = minimum * (1 + self.distance_tolerance)
                record['policy'] = {'method': self.method, 'distance_tolerance': self.distance_tolerance,
                                    'minimum_distance_m': minimum, 'distance_limit_m': limit}
                for candidate in candidates:
                    candidate['within_distance_limit'] = candidate['eligible'] and candidate['distance_m'] <= limit
            job.update(id=order_id, created_at=self.elapsed, deadline_at=deadline, payload_kg=payload)
            self.jobs.append(job)
            reason = ('完整往返航程最短' if self.method == 'shortest' else '取货直线距离最近')
            if self.method == 'distance_eta':
                reason = f'往返距离不超过当前最短可行方案的 {1 + self.distance_tolerance:.1%}，候选中预计送达最早'
            record.update(accepted=True, drone_id=job['drone_id'],
                          explanation=f"选择{job['drone_id']}：可行方案中{reason}；"
                          f"往返 {job['distance_m'] / 1000:.2f} 公里，预计等待 {(job['start'] - self.elapsed) / 60:.1f} 分钟，"
                          f"下单后 {(job['delivered_at'] - self.elapsed) / 60:.1f} 分钟送达")
        else:
            record.update(accepted=False, explanation='未派出：' + '；'.join(sorted({c['reason'] for c in candidates})))
        record['dispatch_explanation'] = record['explanation']
        self.orders.append(record)
        self.pending_order_count = max(0, self.pending_order_count - 1)
        self.history.append({'kind': 'order', 'time': self.elapsed, 'pickup': list(pickup),
                             'dropoff': list(dropoff), 'payload_kg': payload,
                             'deadline_seconds': deadline_seconds, **({'order_id': order_id} if self.scenario_document else {})})
        if request_id:
            self.commands[request_id] = (order_id, fingerprint)
        self.revision += 1
        self._event('ASSIGNED' if feasible else 'REJECTED', record['explanation'], order_id)
        self.recording.capture(self)
        return order_id

    def _reroute_active(self, old, drone):
        now = self.elapsed
        position, traveled = self._flight(old, now)
        current = self._geo_to_local(position)
        pickup, dropoff = self._geo_to_local(old['pickup']), self._geo_to_local(old['dropoff'])
        stops = []
        if now < old['pickup_at']:
            stops.append((pickup, SERVICE_SECONDS, 'pickup_at', 'depart_at'))
        elif now < old['depart_at']:
            stops.append((current, old['depart_at'] - now, None, 'depart_at'))
        if now < old['delivered_at'] - SERVICE_SECONDS:
            stops.append((dropoff, SERVICE_SECONDS, None, 'delivered_at'))
        elif now < old['delivered_at']:
            stops.append((current, old['delivered_at'] - now, None, 'delivered_at'))
        stops.append((drone['home'], 0, 'return_at', None))
        updated = copy.deepcopy(old)
        timeline = [p for p in old['timeline'] if p['time'] < now]
        timeline.append({'time': now, **position})
        clock, remaining = now, 0.0
        for target, service, arrival_key, departure_key in stops:
            route = self.planner.path(current, target)
            remaining += length(route)
            for a, b in zip(route, route[1:]):
                clock += math.dist(a, b) / drone['speed']
                timeline.append({'time': clock, **self.frame.to_geo(b, drone['alt'])})
            if arrival_key: updated[arrival_key] = clock
            if service:
                clock += service
                timeline.append({'time': clock, **self.frame.to_geo(target, drone['alt'])})
            if departure_key: updated[departure_key] = clock
            current = target
        required = (traveled + remaining) / 1000 * DRAIN_PER_KM
        if old['battery_before'] - required < RESERVE - 1e-7:
            raise ValueError('重规划后电量不足以安全返站')
        updated.update(timeline=timeline, distance_m=traveled + remaining,
                       battery_after=old['battery_before'] - required,
                       detour_m=max(0, old['detour_m'] + traveled + remaining - old['distance_m']))
        return updated

    def _replan(self):
        previous = self.jobs
        revised = {}
        try:
            for drone in self.scene['drones']:
                tail = None
                actual = self._drone_snapshot(drone)
                for job in previous:
                    if job['drone_id'] != drone['id']:
                        continue
                    if 'cancelled_at' in job:
                        revised[job['id']] = copy.deepcopy(job)
                        continue
                    if job['return_at'] <= self.elapsed:
                        next_job = copy.deepcopy(job)
                    elif job['start'] <= self.elapsed:
                        next_job = self._reroute_active(job, drone)
                    elif (job.get('charge_seconds', 0) > 0
                          and job['charge_start'] <= self.elapsed):
                        # 已开始充电：保留预约，从原定充电结束时刻重算飞行航线。
                        next_job = {
                            **job,
                            **self._route(
                                drone,
                                self._geo_to_local(job['pickup']),
                                self._geo_to_local(job['dropoff']),
                                job['start'],
                                100.0,
                            ),
                            'charge_start': job['charge_start'],
                            'charge_seconds': job['charge_seconds'],
                            'battery_at_charge': job['battery_at_charge'],
                        }
                    else:
                        ready = max(self.elapsed, tail['return_at'] if tail else 0)
                        battery = tail['battery_after'] if tail and tail['return_at'] > self.elapsed else actual['battery']
                        station_id = drone.get('station_id')
                        charging_slots = self.scene.get(
                            'station_charging_slots', {}
                        ).get(station_id)
                        route_args = (
                            drone,
                            self._geo_to_local(job['pickup']),
                            self._geo_to_local(job['dropoff']),
                            ready,
                            battery,
                        )
                        if charging_slots is None:
                            # 兼容未配置充电位的历史场景
                            next_job = {**job, **self._route(*route_args)}
                        else:
                            # 尚未处理的其他无人机正在充电，必须保留其预约。
                            active_charges = [
                                other for other in previous
                                if 'cancelled_at' not in other
                                if other['id'] not in revised
                                and other['id'] != job['id']
                                and other.get('charge_seconds', 0) > 0
                                and other['charge_start'] <= self.elapsed < other['start']
                            ]
                            reservations = station_charging_reservations(
                                [j for j in revised.values() if 'cancelled_at' not in j] + active_charges,
                                self.scene['drones'],
                                station_id,
                            )
                            next_job = {
                                **job,
                                **self._route(
                                    *route_args,
                                    charging_reservations=reservations,
                                    charging_slots=charging_slots,
                                ),
                            }
                    revised[job['id']] = next_job
                    tail = next_job
        except ValueError as error:
            self.blocked = True
            self.state = 'PAUSED'
            self._event('BLOCKED', f'临时禁飞区导致航线不可执行，运行已暂停：{error}；请移除禁飞区后重规划')
            return
        self.jobs = [revised[j['id']] for j in previous]
        self.blocked = False
        by_id = {job['id']: job for job in self.jobs}
        for order in self.orders:
            job = by_id.get(order['id'])
            if job and 'cancelled_at' not in job and job['return_at'] > self.elapsed:
                order['explanation'] = ('派单时：' + order['dispatch_explanation'] +
                    f"；空域变更后，最新预计仿真 {job['delivered_at']/60:.1f} 分钟送达")
        self._event('REPLANNED', '剩余路线与后续队列已重新规划，位置和已飞历史保持连续')
        for job in self.jobs:
            if 'cancelled_at' not in job and job['delivered_at'] > job['deadline_at'] and self.elapsed < job['delivered_at']:
                self._event('DEADLINE_RISK', f"{job['id']}：绕行后预计超出送达时限", job['id'])

    def change_zone(self, zone_id, x=0, y=0, half=100, remove=False):
        if self.continuous:
            raise ValueError('连续调度沿用已核算通道，请在独立仿真中修改空域')
        self._require_editable()
        self.sync()
        if self.state == 'STOPPED':
            raise ValueError('运行已结束，不能修改空域')
        if len(self.history) >= 400:
            raise ValueError('场景操作已达上限，请创建新实例')
        existing = next((z for z in self.zones if z['id'] == zone_id), None)
        if remove:
            if not existing: return
            self.zones.remove(existing)
        else:
            if existing:
                if (existing['x'], existing['y'], existing['half']) != (x, y, half):
                    raise ValueError('同一禁飞区编号不能使用不同参数')
                return
            if len(self.zones) >= 8 or not all(math.isfinite(v) for v in (x, y, half)) or abs(x) > 10000 or abs(y) > 10000 or not 10 <= half <= 2000:
                raise ValueError('禁飞区数量最多 8 个，中心范围 ±10000 米，半边长 10–2000 米')
            block = Block(x, y, half)
            if any(block.contains(self._geo_to_local(self._drone_snapshot(d)['position'])) for d in self.scene['drones']):
                raise ValueError('禁飞区保护范围覆盖了当前飞行器位置，请调整位置或大小')
            self.zones.append({'id': zone_id, 'x': x, 'y': y, 'half': half})
        self.planner = VisibilityPlanner(self.scene['blocks'] + [Block(z['x'], z['y'], z['half']) for z in self.zones])
        self.history.append({'kind': 'remove_zone' if remove else 'zone', 'time': self.elapsed,
                             'id': zone_id, 'x': x, 'y': y, 'half': half})
        self._event('AIRSPACE', '移除临时禁飞区' if remove else '新增临时禁飞区',
                    **({'airspace_input': copy.deepcopy(self.history[-1])} if self.rolling is not None else {}))
        self._replan()
        if self.rolling is not None:
            self.rolling['dirty'] = True
        self.revision += 1
        self.recording.capture(self)

    def export(self):
        self.sync()
        return self.export_current()

    def export_current(self):
        """Serialize the state under the caller's lock, without a second clock tick."""
        if self.rolling is not None:
            checkpoint = self.to_record()
            checkpoint.pop('recording', None)
            checkpoint['rolling'].pop('sync',None)
            return {'schema_version': 6 if self.recovery is not None else 5,
                    'algorithm_version': 'delivery-runtime-recovery-v1' if self.recovery is not None else 'delivery-runtime-rolling-v1', 'checkpoint': checkpoint}
        if self.faults:
            # Fault runs need an exact checkpoint: replaying only orders/zones
            # would silently lose emergency state and resurrect failed tasks.
            checkpoint = self.to_record()
            checkpoint.pop('recording', None)  # Run exports are not the archive-frame transport.
            return {'schema_version': 4, 'algorithm_version': 'delivery-runtime-faults-v1',
                    'checkpoint': checkpoint,
                    'limits': '仅软件仿真：30 秒应急下降为模型假设，不代表真实飞行安全能力'}
        return {'schema_version': 3 if self.method == 'distance_eta' else 2 if self.scenario_document else 1,
                'algorithm_version': 'delivery-runtime-policy-v2' if self.method == 'distance_eta' else
                                     'delivery-runtime-scenario-v1' if self.scenario_document else 'delivery-runtime-v1',
                **({'scenario': copy.deepcopy(self.scenario_document)} if self.scenario_document else {}),
                'config': {'lon': self.frame.lon, 'lat': self.frame.lat, 'seed': self.seed,
                           'city_name': self.city_name, 'method': self.method,
                           **({'distance_tolerance': self.distance_tolerance} if self.method == 'distance_eta' else {})},
                'time': self.elapsed, 'actions': copy.deepcopy(self.history),
                'events': copy.deepcopy(self.events), 'metrics': self.metrics(),
                'limits': ('调度快照，按既定路线推演至交付，不下发设备指令' if self.dispatch_snapshot else
                           '合成站点与障碍、独立往返、固定高度层；不含真实飞控或多机时空避碰')}

    def _flight(self, job, at):
        points = job['timeline']
        position, traveled = points[0], 0.0
        for a, b in zip(points, points[1:]):
            if at < a['time']:
                break
            fraction = 1 if at >= b['time'] else (at - a['time']) / max(1e-9, b['time'] - a['time'])
            traveled += math.dist(self._geo_to_local(a), self._geo_to_local(b)) * fraction
            position = {key: a[key] + (b[key] - a[key]) * fraction for key in ('lon', 'lat', 'alt')}
            if at < b['time']:
                break
        return position, traveled

    def _drone_snapshot(self, drone):
        emergency = self.emergencies.get(drone['id'])
        if emergency:
            remaining = max(0, 1 - (self.elapsed - emergency['at']) / max(1e-9, emergency['until'] - emergency['at']))
            if emergency.get('grounded'):
                remaining = 0
            return {'id': drone['id'], 'position': {**emergency['position'],
                        'alt': emergency['position']['alt'] * remaining},
                    'battery': emergency['battery'], 'phase': '地面故障停用' if emergency.get('grounded') else
                    '模拟应急下降中' if remaining > 0 else '模拟迫降完成 · 故障停用',
                    'order_id': emergency['order_id'], 'fault_id': emergency['fault_id'],
                    'faulted': True, 'emergency_until': emergency['until']}
        battery = drone['battery']
        idle = drone['home'] if not self.continuous else self.continuous['origins'][drone['id']]
        for job in self.jobs:
            if job['drone_id'] != drone['id'] or 'cancelled_at' in job:
                continue
            if self.elapsed >= job['return_at']:
                battery = job['battery_after']
                idle = drone['home']
                if self.dispatch_snapshot:
                    return {'id': drone['id'], 'position': dict(job['dropoff']),
                            'battery': battery, 'phase': '已到站', 'order_id': None}
                continue
            if self.elapsed < job['start']:
                needs_charge = job['charge_seconds'] > 0
                charging = needs_charge and self.elapsed >= job['charge_start']
                if job.get('separation_seconds') and self.elapsed >= job['charge_start'] + job['charge_seconds']:
                    battery, phase = job['battery_before'], '等待错峰'
                elif charging:
                    battery = min(100, job['battery_at_charge'] + max(0, self.elapsed - job['charge_start']) * CHARGE_PER_SECOND)
                    phase = '充电中'
                elif needs_charge:
                    phase = '等待充电'
                else:
                    phase = '待执行'
                return {'id': drone['id'], 'position': self.frame.to_geo(idle, drone['alt']),
                        'battery': battery, 'phase': phase, 'order_id': job['id']}
            position, traveled = self._flight(job, self.elapsed)
            if self.dispatch_snapshot:
                # Display interpolated discharge between the observed and estimated
                # endpoints. No sandbox return cost or synthetic recharge.
                total = job['path_length_m']
                fraction = min(1, traveled / total) if total else self.elapsed / job['delivered_at']
                battery += (job['battery_after'] - battery) * fraction
            elif job.get('manifest') or self.city_network:
                battery = trips.battery(job,self.elapsed)
            elif 'battery_at_delivery' in job:
                from backend.delivery_continuous import inflight_battery
                battery = inflight_battery(job, traveled, self.elapsed)
            else:
                battery = max(0, job['battery_before'] - traveled / 1000 * DRAIN_PER_KM)
            return {'id': drone['id'], 'position': position,
                    'battery': battery,
                    'phase': self.order_state(job, physical=True), 'order_id': trips.at_stop(job,self.elapsed)['id']}
        return {'id': drone['id'], 'position': self.frame.to_geo(idle, drone['alt']),
                'battery': battery, 'phase': '原地待命' if math.dist(idle, drone['home']) > 5 else '站内待命',
                'order_id': None}

    def order_state(self, job, *, physical=False):
        if self.state == 'READY' and not (self.dispatch_snapshot and job['depart_at'] == 0): return '待执行'
        if self.state == 'STOPPED' and self.elapsed < job['return_at']: return '已停止'
        if self.blocked and self.elapsed < job['return_at']: return '航线受阻'
        if self.elapsed < job['start']: return '待执行'
        if self.elapsed < job['pickup_at']: return '前往取货'
        if self.elapsed < job['depart_at']: return '取货中'
        if self.dispatch_snapshot:
            if self.elapsed < job['handoff_at']: return '配送中'
            return '交付中' if self.elapsed < job['delivered_at'] else '已到站'
        if physical and job.get('manifest') and self.elapsed < job['delivered_at']:
            return '交付中' if self.elapsed >= trips.at_stop(job,self.elapsed)['handoff_at'] else '配送中'
        if self.elapsed < job.get('handoff_at', job['delivered_at'] - SERVICE_SECONDS): return '配送中'
        if self.elapsed < job['delivered_at']: return '交付中'
        if self.elapsed < job['return_at']: return '返站中'
        return '已返站'

    def _plan_payload(self):
        physical = trips.active(self) if self.coordinated else self.jobs
        legs = trips.by_order(self).values() if self.coordinated else self.jobs
        strategy = {'method': self.method, 'jobs': copy.deepcopy(physical),
                    'rejected': [{'id': o['id'], 'reason': o['explanation']} for o in self.orders
                                 if not o['accepted'] and o.get('dispatch_status') not in ('WAITING', 'STOPPED')],
                    'total_distance_m': sum(j['distance_m'] for j in physical),
                    'average_delivery_seconds': sum(p['delivered_at'] - p['created_at'] for p in legs) / len(legs) if legs else None,
                    'makespan_seconds': max((j['return_at'] for j in physical), default=0),
                    'completed_count': len(legs), 'detour_m': sum(j['detour_m'] for j in physical)}
        if self.coordinated:
            strategy['coordination'] = trips.totals(physical)
        network = {}
        if self.city_network:
            network['network'] = self.airways.describe(self.rolling['airways'])
            strategy['optimization'] = dict(self.rolling['airways']['optimization'])
        if self.recovery is not None:
            strategy.update(total_distance_m=self.metrics()['planned_distance_m'],
                            completed_count=self.metrics()['delivered'],
                            average_delivery_seconds=self.metrics()['average_delivery_seconds'])
        return {'city_name': self.city_name, 'seed': self.seed, 'center': self.frame.to_geo((0, 0)),
                'stations': [{'id': self.scene.get('station_ids', [f'配送站-{n+1}' for n in range(len(self.scene['homes']))])[i],
                              **self.frame.to_geo(p, 0)} for i, p in enumerate(self.scene['homes'])],
                'drones': [{'id': d['id'], 'home': self.frame.to_geo(d['home'], d['alt']), 'speed': d['speed']} for d in self.scene['drones']],
                'obstacles': [{'id': f'模拟障碍-{i+1}', 'corners': [self.frame.to_geo(p, 0) for p in
                    [(b.footprint()[0], b.footprint()[1]), (b.footprint()[2], b.footprint()[1]),
                     (b.footprint()[2], b.footprint()[3]), (b.footprint()[0], b.footprint()[3])]],
                    'height_m': 320} for i, b in enumerate(self.scene['blocks'] + [Block(z['x'], z['y'], z['half']) for z in self.zones])],
                'optimized': strategy, 'baseline': strategy, **network}

    @property
    def needs_checkpoint(self):
        """Idle, committed frames can be served without touching the clock or the archive."""
        if self.state == 'STOPPED':
            return False
        return self.state == 'RUNNING' or self.saved_at is None or bool(self.recording.data['pending'])

    def snapshot(self, include_plan=True, *, known_revision=None):
        self.sync()
        return self.snapshot_current(include_plan, known_revision=known_revision)

    def snapshot_current(self, include_plan=True, *, known_revision=None):
        """Read a frame under the caller's lock without advancing the simulation."""
        # Rolling releases and fault handling can change the plan during sync.
        # Compare the client revision with the frame being returned.
        if known_revision is not None:
            include_plan = known_revision != self.revision
        return self._snapshot_current(include_plan)

    def _snapshot_current(self, include_plan=True, *, for_recording=False):
        """Read current in-memory state without ticking or dispatching."""
        jobs = trips.by_order(self)
        orders = []
        for order in self.orders:
            job = jobs.get(order['id'])
            # Recovery projection also needs pickup_local as custody evidence;
            # it is omitted again by the recorder's unchanged field selection.
            source = ({key: value for key, value in order.items()
                       if key in ORDER_STATE_KEYS + ROLLING_ORDER_KEYS + RECOVERY_ORDER_KEYS + ('pickup_local',)}
                      if for_recording else order)
            orders.append({**copy.deepcopy(source), 'state': '等待调度' if order.get('dispatch_status') == 'WAITING' else
                           '已停止' if order.get('dispatch_status') == 'STOPPED' else '已失败' if order.get('outcome') == 'FAILED' else
                           '未派出' if not order['accepted'] else '等待调度' if not job else
                           '已送达' if self.elapsed >= job['delivered_at'] else self.order_state(job),
                           'late_delivered': bool(job and order.get('outcome') != 'FAILED' and self.elapsed >= job['delivered_at'] > job['deadline_at']),
                           'overdue': bool(job and order.get('outcome') != 'FAILED' and job['delivered_at'] > self.elapsed > job['deadline_at']),
                           'estimated_delivery_at': job['delivered_at'] if job and order.get('outcome') != 'FAILED' else None,
                           'start_at': job['start'] if job else None})
        result = {'id': self.id, 'state': self.state, 'end_reason': self.end_reason,
                  'created_at': self.created_at, 'started_at': self.started_at, 'ended_at': self.ended_at,
                  'pending_order_count': self.pending_order_count, 'blocked': self.blocked, 'time': self.elapsed,
                  'speed': self.speed, 'revision': self.revision, 'orders': orders,
                  'drones': [self._drone_snapshot(d) for d in self.scene['drones']],
                  'metrics': self.metrics()}
        if not for_recording:
            result.update(events=copy.deepcopy(self.events[-200:]), zones=copy.deepcopy(self.zones),
                          faults=copy.deepcopy(self.faults))
        if self.dispatch_snapshot:
            result['dispatch_snapshot'] = True
        if self.continuous and not for_recording:
            from backend.delivery_continuous import summary as continuous_summary
            result['continuous'] = continuous_summary(self, result['drones'])
            if self.coordinated:
                result['coordination'] = trips.summary(self)
        if self.rolling is not None:
            from backend.delivery_rolling import summary
            result.update(dispatch_mode='rolling', dispatch=summary(self))
            if not for_recording:
                result['input_events'] = copy.deepcopy(self.rolling['inputs'])
            for order in result['orders']:
                order['start_wait_seconds'] = order['start_at'] - order['created_at'] if order['start_at'] is not None and order['start_at'] <= self.elapsed else None
        if self.recovery is not None:
            from backend.delivery_recovery import project
            project(self, result['orders'], result['drones'])
            result['recovery'] = {'version': self.recovery['version'], 'max_reassignments': self.recovery['max_reassignments'],
                                  'attempt_count': len(self.recovery['attempts'])}
        # MOZI V2：实时充电站状态
        slot_config = self.scene.get('station_charging_slots', {})
        station_ids = self.scene.get('station_ids', [])
        result['stations'] = []
        for station_id, home in (() if for_recording or self.dispatch_snapshot else zip(station_ids, self.scene['homes'])):
            if station_id not in slot_config:
                continue
            # 将运行时无人机与本次快照的状态对应起来
            station_drones = [
                state
                for drone, state in zip(
                    self.scene['drones'],
                    result['drones']
                )
                if drone.get('station_id') == station_id
            ]
            charging_count = sum(
                state['phase'] == '充电中'
                for state in station_drones
            )
            waiting_count = sum(
                state['phase'] == '等待充电'
                for state in station_drones
            )
            capacity = slot_config[station_id]
            result['stations'].append({
                'id': station_id,
                **self.frame.to_geo(home, 0),
                'charging_slots': capacity,
                'charging_count': charging_count,
                'waiting_count': waiting_count,
                'available_slots': max(
                    0, capacity - charging_count
                ),
            })
        if include_plan and not for_recording:
            result['plan'] = self._plan_payload()
        return result

    def metrics(self):
        if self.recovery is not None:
            from backend.delivery_recovery import metrics
            return metrics(self)
        accepted = {order['id'] for order in self.orders if order['accepted'] and order.get('outcome') != 'FAILED'}
        legs = trips.by_order(self).values() if self.coordinated else self.jobs
        completed = [j for j in legs if j['id'] in accepted and j['delivered_at'] <= self.elapsed]
        durations = sorted(j['delivered_at'] - j['created_at'] for j in completed)
        return {'accepted': sum(o['accepted'] for o in self.orders) if self.coordinated else len(self.jobs),
                'rejected': sum(not order['accepted'] and order.get('dispatch_status') not in ('WAITING', 'STOPPED') for order in self.orders),
                'failed': sum(order['accepted'] and order.get('outcome') == 'FAILED' for order in self.orders),
                'delivered': len(completed), 'on_time': sum(j['delivered_at'] <= j['deadline_at'] for j in completed),
                'late_delivered': sum(j['delivered_at'] > j['deadline_at'] for j in completed),
                'overdue': sum(j['id'] in accepted and j['delivered_at'] > self.elapsed > j['deadline_at'] for j in legs),
                'average_delivery_seconds': sum(durations) / len(durations) if durations else None,
                'p95_delivery_seconds': durations[max(0, math.ceil(len(durations)*.95)-1)] if durations else None,
                'planned_distance_m': sum(j['distance_m'] for j in self.jobs if not self.coordinated or 'cancelled_at' not in j)}
