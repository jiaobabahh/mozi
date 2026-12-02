"""Server-owned, monotonic delivery runs. No commands are sent to real aircraft."""
import copy
import math
import time
from datetime import datetime, timezone
from dataclasses import asdict
from threading import RLock
from uuid import uuid4
from backend.delivery_policy import DEFAULT_DISTANCE_TOLERANCE, select_candidate, validate_policy

from algorithms.city_delivery import (
    Block, LocalFrame, VisibilityPlanner, make_scenario, length,
    RESERVE, DRAIN_PER_KM, CHARGE_PER_SECOND, SERVICE_SECONDS,
)


class DeliveryRun:
    def __init__(self, lon, lat, seed=42, order_count=0, city_name='自定义城市',
                 deadline_seconds=3600, method='shortest', clock=time.monotonic, scenario=None, include_scenario_orders=True,
                 distance_tolerance=DEFAULT_DISTANCE_TOLERANCE):
        validate_policy(method, distance_tolerance)
        self.distance_tolerance = distance_tolerance
        self.id = uuid4().hex
        self.lock = RLock()
        self.clock = clock
        self.anchor = clock()
        self.elapsed = 0.0
        self.speed = 30.0
        self.state = 'READY'
        self.blocked = False
        self.revision = 0
        self.scenario_document = copy.deepcopy(scenario)
        if scenario is not None:
            from backend.delivery_scenarios import build_scene
            self.scene = build_scene(scenario)
        else:
            self.scene = make_scenario(lon, lat, seed, order_count)
        self.frame = self.scene['frame']
        self.seed, self.city_name, self.method = seed, city_name, method
        self.deadline_seconds = deadline_seconds
        self.planner = VisibilityPlanner(self.scene['blocks'])
        self.jobs, self.orders, self.events, self.commands = [], [], [], {}
        self.history = []
        self.zones = []
        self.event_sequence = 0
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.saved_at = None
        self.recovered_at = None
        self._event('CREATED', '运行实例已创建；等待启动')
        for order in self.scene['orders'] if include_scenario_orders else []:
            self.add_order(order['pickup'], order['dropoff'], order['payload'], order.get('deadline_seconds', deadline_seconds),
                           order_id=order['id'] if scenario is not None else None)

    def to_record(self):
        """Exact checkpoint, separate from the portable, recomputed scene export."""
        fields = ('id', 'elapsed', 'speed', 'state', 'blocked', 'revision', 'seed',
                  'city_name', 'method', 'deadline_seconds', 'jobs', 'orders', 'events',
                  'commands', 'history', 'zones', 'event_sequence', 'created_at',
                  'saved_at', 'recovered_at', 'scenario_document')
        record = {key: copy.deepcopy(getattr(self, key)) for key in fields}
        record.update(schema_version=1, algorithm_version='delivery-runtime-v2' if self.method == 'distance_eta' else 'delivery-runtime-v1',
                      **({'distance_tolerance': self.distance_tolerance} if self.method == 'distance_eta' else {}),
                      milestones=[list(marker) for marker in sorted(self._emitted)],
                      scene={**copy.deepcopy(self.scene), 'frame': asdict(self.frame),
                             'blocks': [asdict(block) for block in self.scene['blocks']]})
        return record

    @classmethod
    def from_record(cls, record, clock=time.monotonic, recover=False):
        if record.get('schema_version') != 1 or record.get('algorithm_version') not in ('delivery-runtime-v1', 'delivery-runtime-v2'):
            raise ValueError('保存的运行版本不兼容，不能自动恢复')
        run = cls.__new__(cls)
        data = copy.deepcopy(record)
        for key in ('schema_version', 'algorithm_version', 'milestones'):
            data.pop(key)
        run.__dict__.update(data)
        run.scenario_document = data.get('scenario_document')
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
        run.planner = VisibilityPlanner(run.scene['blocks'] + [Block(z['x'], z['y'], z['half']) for z in run.zones])
        if recover and run.state == 'RUNNING':
            run.state = 'PAUSED'
            run.recovered_at = datetime.now(timezone.utc).isoformat()
            run._event('RECOVERED', '服务重启后已恢复到最近保存时刻；运行已暂停，点击继续运行后推进，停机期间不补跑')
        return run

    def _event(self, kind, message, order_id=None, at=None):
        self.event_sequence += 1
        self.events.append({'id': self.event_sequence, 'time': self.elapsed if at is None else at,
                            'kind': kind, 'message': message, 'order_id': order_id})

    def sync(self):
        now = self.clock()
        if self.state == 'RUNNING':
            self.elapsed += max(0, now - self.anchor) * self.speed
        self.anchor = now
        due = []
        for job in self.jobs:
            for key, kind, text in [('start', 'DEPARTED', '起飞前往取货'),
                                    ('pickup_at', 'PICKUP', '到达取货点'),
                                    ('depart_at', 'DELIVERING', '取货完成，开始配送'),
                                    ('delivered_at', 'DELIVERED', '配送完成'),
                                    ('return_at', 'RETURNED', '已返回站点')]:
                marker = (job['id'], kind)
                if job[key] <= self.elapsed and marker not in self._emitted and self.state != 'READY':
                    due.append((job[key], kind, text, job['id'], marker))
        for at, kind, text, order_id, marker in sorted(due):
            self._emitted.add(marker)
            self._event(kind, f'{order_id}：{text}', order_id, at)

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
            raise ValueError('运行已结束，请创建新的运行实例')
        if action in ('start', 'resume'):
            if self.blocked:
                raise ValueError('航线受阻，先移除临时禁飞区并重新规划')
            self.state = 'RUNNING'
        elif action == 'pause':
            self.state = 'PAUSED'
        elif action == 'stop':
            self.state = 'STOPPED'
        elif action != 'speed':
            raise ValueError('不支持的运行操作')
        if speed is not None:
            self.speed = speed
        self._event('CONTROL', {'start': '启动配送', 'resume': '继续运行', 'pause': '运行已暂停',
                               'stop': '运行已结束', 'speed': '仿真倍速已调整'}[action])
        self.sync()

    def _geo_to_local(self, point):
        east, north = self.frame.scales()
        return (point['lon'] - self.frame.lon) * east, (point['lat'] - self.frame.lat) * north

    def _route(self, drone, pickup, dropoff, start, battery):
        legs = [self.planner.path(drone['home'], pickup), self.planner.path(pickup, dropoff),
                self.planner.path(dropoff, drone['home'])]
        distances = [length(leg) for leg in legs]
        required = sum(distances) / 1000 * DRAIN_PER_KM
        if required + RESERVE > 100:
            raise ValueError('满电也无法保留返站储备')
        charge = (100 - battery) / CHARGE_PER_SECOND if battery < required + RESERVE else 0
        clock = start + charge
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
        return {'drone_id': drone['id'], 'start': start + charge, 'charge_start': start,
                'pickup_at': arrivals[0], 'depart_at': arrivals[0] + SERVICE_SECONDS,
                'delivered_at': arrivals[1] + SERVICE_SECONDS, 'return_at': clock,
                'distance_m': sum(distances), 'detour_m': max(0, sum(distances) -
                    math.dist(drone['home'], pickup) - math.dist(pickup, dropoff) - math.dist(dropoff, drone['home'])),
                'battery_before': 100.0 if charge else battery, 'battery_at_charge': battery,
                'battery_after': (100.0 if charge else battery) - required,
                'charge_seconds': charge, 'timeline': timeline,
                'pickup': self.frame.to_geo(pickup, drone['alt']),
                'dropoff': self.frame.to_geo(dropoff, drone['alt'])}

    def add_order(self, pickup, dropoff, payload, deadline_seconds, request_id=None, order_id=None):
        self.sync()
        pickup, dropoff = tuple(pickup), tuple(dropoff)
        fingerprint = (tuple(pickup), tuple(dropoff), payload, deadline_seconds)
        if request_id and request_id in self.commands:
            previous_id, previous_content = self.commands[request_id]
            if previous_content != fingerprint:
                raise ValueError('同一请求编号不能用于不同订单')
            return previous_id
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
            tail = next((job for job in reversed(self.jobs) if job['drone_id'] == drone['id']), None)
            ready = max(self.elapsed, tail['return_at'] if tail else 0)
            battery = tail['battery_after'] if tail else drone['battery']
            try:
                if payload > drone['capacity']:
                    raise ValueError('载重不足')
                job = self._route(drone, pickup, dropoff, ready, battery)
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
        self.history.append({'kind': 'order', 'time': self.elapsed, 'pickup': list(pickup),
                             'dropoff': list(dropoff), 'payload_kg': payload,
                             'deadline_seconds': deadline_seconds, **({'order_id': order_id} if self.scenario_document else {})})
        if request_id:
            self.commands[request_id] = (order_id, fingerprint)
        self.revision += 1
        self._event('ASSIGNED' if feasible else 'REJECTED', record['explanation'], order_id)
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
                    if job['return_at'] <= self.elapsed:
                        next_job = copy.deepcopy(job)
                    elif job['start'] <= self.elapsed:
                        next_job = self._reroute_active(job, drone)
                    else:
                        ready = max(self.elapsed, tail['return_at'] if tail else 0)
                        battery = tail['battery_after'] if tail and tail['return_at'] > self.elapsed else actual['battery']
                        next_job = {**job, **self._route(drone, self._geo_to_local(job['pickup']),
                                                       self._geo_to_local(job['dropoff']), ready, battery)}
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
            if job and job['return_at'] > self.elapsed:
                order['explanation'] = ('派单时：' + order['dispatch_explanation'] +
                    f"；空域变更后，最新预计仿真 {job['delivered_at']/60:.1f} 分钟送达")
        self._event('REPLANNED', '剩余路线与后续队列已重新规划，位置和已飞历史保持连续')
        for job in self.jobs:
            if job['delivered_at'] > job['deadline_at'] and self.elapsed < job['delivered_at']:
                self._event('DEADLINE_RISK', f"{job['id']}：绕行后预计超出送达时限", job['id'])

    def change_zone(self, zone_id, x=0, y=0, half=100, remove=False):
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
        self._event('AIRSPACE', '移除临时禁飞区' if remove else '新增临时禁飞区')
        self._replan()
        self.revision += 1

    def export(self):
        self.sync()
        return {'schema_version': 3 if self.method == 'distance_eta' else 2 if self.scenario_document else 1,
                'algorithm_version': 'delivery-runtime-policy-v2' if self.method == 'distance_eta' else
                                     'delivery-runtime-scenario-v1' if self.scenario_document else 'delivery-runtime-v1',
                **({'scenario': copy.deepcopy(self.scenario_document)} if self.scenario_document else {}),
                'config': {'lon': self.frame.lon, 'lat': self.frame.lat, 'seed': self.seed,
                           'city_name': self.city_name, 'method': self.method,
                           **({'distance_tolerance': self.distance_tolerance} if self.method == 'distance_eta' else {})},
                'time': self.elapsed, 'actions': copy.deepcopy(self.history),
                'events': copy.deepcopy(self.events), 'metrics': self.metrics(),
                'limits': '合成站点与障碍、独立往返、固定高度层；不含真实飞控或多机时空避碰'}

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
        battery = drone['battery']
        for job in self.jobs:
            if job['drone_id'] != drone['id']:
                continue
            if self.elapsed >= job['return_at']:
                battery = job['battery_after']
                continue
            if self.elapsed < job['start']:
                charging = job['charge_seconds'] > 0 and self.elapsed >= job['charge_start']
                battery = min(100, job['battery_at_charge'] + max(0, self.elapsed - job['charge_start']) * CHARGE_PER_SECOND) if charging else battery
                return {'id': drone['id'], 'position': self.frame.to_geo(drone['home'], drone['alt']),
                        'battery': battery, 'phase': '充电中' if charging else '待执行', 'order_id': job['id']}
            position, traveled = self._flight(job, self.elapsed)
            return {'id': drone['id'], 'position': position,
                    'battery': max(0, job['battery_before'] - traveled / 1000 * DRAIN_PER_KM),
                    'phase': self.order_state(job), 'order_id': job['id']}
        return {'id': drone['id'], 'position': self.frame.to_geo(drone['home'], drone['alt']),
                'battery': battery, 'phase': '站内待命', 'order_id': None}

    def order_state(self, job):
        if self.state == 'READY': return '待执行'
        if self.state == 'STOPPED' and self.elapsed < job['return_at']: return '已停止'
        if self.blocked and self.elapsed < job['return_at']: return '航线受阻'
        if self.elapsed < job['start']: return '待执行'
        if self.elapsed < job['pickup_at']: return '前往取货'
        if self.elapsed < job['depart_at']: return '取货中'
        if self.elapsed < job['delivered_at'] - SERVICE_SECONDS: return '配送中'
        if self.elapsed < job['delivered_at']: return '交付中'
        if self.elapsed < job['return_at']: return '返站中'
        return '已返站'

    def _plan_payload(self):
        strategy = {'method': self.method, 'jobs': copy.deepcopy(self.jobs),
                    'rejected': [{'id': o['id'], 'reason': o['explanation']} for o in self.orders if not o['accepted']],
                    'total_distance_m': sum(j['distance_m'] for j in self.jobs),
                    'average_delivery_seconds': sum(j['delivered_at'] - j['created_at'] for j in self.jobs) / len(self.jobs) if self.jobs else None,
                    'makespan_seconds': max((j['return_at'] for j in self.jobs), default=0),
                    'completed_count': len(self.jobs), 'detour_m': sum(j['detour_m'] for j in self.jobs)}
        return {'city_name': self.city_name, 'seed': self.seed, 'center': self.frame.to_geo((0, 0)),
                'stations': [{'id': self.scene.get('station_ids', [f'配送站-{n+1}' for n in range(len(self.scene['homes']))])[i],
                              **self.frame.to_geo(p, 0)} for i, p in enumerate(self.scene['homes'])],
                'drones': [{'id': d['id'], 'home': self.frame.to_geo(d['home'], d['alt']), 'speed': d['speed']} for d in self.scene['drones']],
                'obstacles': [{'id': f'模拟障碍-{i+1}', 'corners': [self.frame.to_geo(p, 0) for p in
                    [(b.footprint()[0], b.footprint()[1]), (b.footprint()[2], b.footprint()[1]),
                     (b.footprint()[2], b.footprint()[3]), (b.footprint()[0], b.footprint()[3])]],
                    'height_m': 320} for i, b in enumerate(self.scene['blocks'] + [Block(z['x'], z['y'], z['half']) for z in self.zones])],
                'optimized': strategy, 'baseline': strategy}

    def snapshot(self, include_plan=True):
        self.sync()
        jobs = {j['id']: j for j in self.jobs}
        orders = []
        for order in self.orders:
            job = jobs.get(order['id'])
            orders.append({**copy.deepcopy(order), 'state': '未派出' if not job else
                           '已送达' if self.elapsed >= job['delivered_at'] else self.order_state(job),
                           'estimated_delivery_at': job['delivered_at'] if job else None,
                           'start_at': job['start'] if job else None})
        result = {'id': self.id, 'state': self.state, 'blocked': self.blocked, 'time': self.elapsed,
                  'speed': self.speed, 'revision': self.revision, 'orders': orders,
                  'drones': [self._drone_snapshot(d) for d in self.scene['drones']],
                  'events': copy.deepcopy(self.events[-200:]), 'zones': copy.deepcopy(self.zones),
                  'metrics': self.metrics()}
        if include_plan:
            result['plan'] = self._plan_payload()
        return result

    def metrics(self):
        completed = [j for j in self.jobs if j['delivered_at'] <= self.elapsed]
        durations = sorted(j['delivered_at'] - j['created_at'] for j in completed)
        return {'accepted': len(self.jobs), 'rejected': len(self.orders) - len(self.jobs),
                'delivered': len(completed), 'on_time': sum(j['delivered_at'] <= j['deadline_at'] for j in completed),
                'average_delivery_seconds': sum(durations) / len(durations) if durations else None,
                'p95_delivery_seconds': durations[max(0, math.ceil(len(durations)*.95)-1)] if durations else None,
                'planned_distance_m': sum(j['distance_m'] for j in self.jobs)}
