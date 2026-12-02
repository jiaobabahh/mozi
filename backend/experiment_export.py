"""Bounded, deterministic, read-only exports of saved delivery experiments."""
import hashlib
import csv
import json
import re
import tempfile
import zipfile
import time
from threading import BoundedSemaphore
from backend.delivery_store import HistoryExportLimit

ID_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$'
MAX_SOURCE_BYTES = 128 * 1024 * 1024
MAX_RECORD_BYTES = 32 * 1024 * 1024
MAX_FRAME_BYTES = 2 * 1024 * 1024
MAX_OUTPUT_BYTES = 128 * 1024 * 1024
MAX_BUILD_SECONDS = 120
MAX_FRAMES = 20000
MAX_TRAJECTORY_ROWS = 100000
_slots = BoundedSemaphore(2)
METRIC_KEYS = ('accepted', 'rejected', 'failed', 'delivered', 'on_time', 'late_delivered', 'overdue',
               'average_delivery_seconds', 'p95_delivery_seconds', 'planned_distance_m')
ORDER_KEYS = ('id', 'created_at', 'deadline_at', 'payload_kg', 'pickup_local', 'dropoff_local', 'candidates',
              'accepted', 'drone_id', 'explanation', 'dispatch_explanation', 'state', 'late_delivered',
              'overdue', 'estimated_delivery_at', 'start_at', 'outcome', 'fault_id', 'failed_at')
DRONE_KEYS = ('id', 'position', 'battery', 'phase', 'order_id', 'fault_id', 'faulted', 'emergency_until')
EVENT_KEYS = ('id', 'time', 'kind', 'message', 'order_id', 'drone_id', 'fault_id')
FAULT_KEYS = ('id', 'kind', 'at', 'order_id', 'drone_id', 'status', 'reason', 'registered_at', 'processed_at', 'affected_order_id', 'affected_drone_id')
FRAME_KEYS = ('seq', 'time', 'state', 'speed', 'end_reason', 'kind', 'sample_tick', 'event_sequence')
RECORDING_KEYS = ('version', 'origin', 'frame_count', 'start_time', 'end_time', 'last_seq', 'last_event_id', 'sample_interval_seconds', 'has_earlier_gap')
CSV_COLUMNS = {
    'metrics.csv': ('run_id', 'city_name', 'algorithm', 'algorithm_version', 'state', 'end_reason',
        'created_at_utc', 'started_at_utc', 'ended_at_utc', 'saved_at_utc', 'checkpoint_sim_seconds', 'order_count',
        'accepted_count', 'delivered_count', 'failed_count', 'rejected_count', 'on_time_count', 'late_delivered_count',
        'overdue_count', 'average_delivery_sim_seconds', 'p95_delivery_sim_seconds', 'planned_distance_m'),
    'orders.csv': ('run_id', 'order_id', 'accepted', 'state', 'drone_id', 'outcome', 'fault_id', 'failed_sim_seconds', 'created_sim_seconds',
        'deadline_sim_seconds', 'start_sim_seconds', 'estimated_delivery_sim_seconds', 'delivered_event_sim_seconds',
        'returned_event_sim_seconds', 'late_delivered', 'overdue', 'payload_kg', 'pickup_x_local_m', 'pickup_y_local_m',
        'dropoff_x_local_m', 'dropoff_y_local_m', 'explanation'),
    'drone_trajectory.csv': ('run_id', 'frame_seq', 'sim_time_seconds', 'run_state', 'end_reason', 'drone_id', 'lon_deg',
        'lat_deg', 'altitude_m', 'battery_percent', 'phase', 'order_id', 'fault_id', 'faulted', 'emergency_until_sim_seconds', 'event_sequence'),
    'events.csv': ('run_id', 'event_id', 'sim_time_seconds', 'kind', 'message', 'order_id', 'drone_id', 'fault_id'),
}
ROLLING_CSV_COLUMNS = {
    'dispatch_inputs.csv': ('run_id', 'input_sequence', 'order_id', 'request_id', 'submitted_sim_seconds',
        'release_sim_seconds', 'deadline_sim_seconds', 'payload_kg', 'pickup_x_local_m', 'pickup_y_local_m',
        'dropoff_x_local_m', 'dropoff_y_local_m'),
    'dispatch_decisions.csv': ('run_id', 'event_id', 'sim_time_seconds', 'order_id', 'outcome', 'trigger_json', 'decision_json'),
    'dispatch_orders.csv': ('run_id', 'order_id', 'dispatch_status', 'arrival_sequence', 'assigned_sim_seconds', 'start_wait_sim_seconds'),
    'rolling_events.csv': ('run_id', 'event_id', 'sim_time_seconds', 'event_json'),
}
RECOVERY_CSV_COLUMNS = {
    'recovery_attempts.csv': ('run_id', 'order_id', 'attempt_id', 'attempt_number', 'drone_id', 'status',
        'assigned_sim_seconds', 'ended_sim_seconds', 'fault_id', 'cargo_at_failure_json', 'job_json', 'recovery_decision_json'),
}


class ExportBusy(ValueError):
    pass


class ExportNotFound(LookupError):
    pass


class ExportCancelled(RuntimeError):
    pass


class RepeatableFrames(list):
    """JSONEncoder's Python iterencode supports list subclasses and iterators."""
    def __init__(self, factory, count):
        self.factory, self.count = factory, count

    def __len__(self):
        return self.count

    def __iter__(self):
        return iter(self.factory())


class LimitedTemporary:
    def __init__(self, check):
        # OS-managed delete-on-close on Windows, unlinked TemporaryFile on POSIX.
        # No shared spool directory or unsafe startup directory scavenging.
        self.raw = tempfile.TemporaryFile(mode='w+b', prefix='mozi-export-')
        self.check = check
        self.peak_bytes = 0

    def write(self, value):
        self.check()
        if self.raw.tell()+len(value)>MAX_OUTPUT_BYTES:
            raise HistoryExportLimit('导出磁盘文件超过 128 MiB 上限，未生成截断文件')
        result = self.raw.write(value)
        self.peak_bytes = max(self.peak_bytes,self.raw.tell())
        return result

    def __getattr__(self, name):
        return getattr(self.raw, name)


class ExportArtifact:
    def __init__(self, run_id, format, check=lambda:None):
        self.file = LimitedTemporary(check)
        self.filename = f'mozi-experiment-{run_id}.{format}'
        self.media_type = 'application/json' if format == 'json' else 'application/zip'
        self.closed = False
        self.size = 0

    def write(self, value):
        if self.file.tell() + len(value) > MAX_OUTPUT_BYTES:
            raise HistoryExportLimit('导出内容超过 128 MiB 上限，未生成截断文件')
        self.file.write(value)

    def finish(self):
        self.size = self.file.tell()
        if self.size > MAX_OUTPUT_BYTES:
            raise HistoryExportLimit('导出内容超过 128 MiB 上限，未生成截断文件')
        self.file.seek(0)
        digest = hashlib.sha256()
        while chunk := self.file.read(65536):
            self.file.check()
            digest.update(chunk)
        self.sha256 = digest.hexdigest()
        self.file.seek(0)

    def chunks(self):
        try:
            while chunk := self.file.read(65536):
                yield chunk
        finally:
            self.close()

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.file.close()
            finally:
                _slots.release()


def export_document(data, *, stream_frames=False):
    detail = data['detail']
    method = detail['method']
    status = 'missing' if not data['frames'] else 'partial' if detail['recording']['has_earlier_gap'] else 'recorded'
    keep = lambda item, keys: {key: item[key] for key in keys if key in item}
    def cargo(item):
        return keep(item, ('state', 'holder_drone_id', 'pickup_local', 'evidence'))
    def decision(item):
        result = keep(item, ('order_id', 'attempt_id', 'drone_id', 'fault_id', 'fault_kind', 'at',
            'phase_before_fault', 'eligible', 'reason', 'reassignment_number', 'previous_attempt_id',
            'new_attempt_id', 'new_drone_id', 'number'))
        if 'cargo' in item: result['cargo'] = cargo(item['cargo'])
        return result
    def attempt(item):
        result = keep(item, ('id', 'order_id', 'number', 'drone_id', 'assigned_at', 'status', 'ended_at', 'fault_id'))
        if 'cargo_at_failure' in item: result['cargo_at_failure'] = cargo(item['cargo_at_failure'])
        if 'recovery_decision' in item: result['recovery_decision'] = decision(item['recovery_decision'])
        if 'job' in item:
            result['job'] = keep(item['job'], ('id', 'drone_id', 'start', 'charge_start', 'pickup_at', 'depart_at',
                'delivered_at', 'return_at', 'distance_m', 'detour_m', 'battery_before', 'battery_at_charge',
                'battery_after', 'charge_seconds', 'created_at', 'deadline_at', 'payload_kg',
                'attempt_id', 'attempt_number', 'cancelled_at', 'fault_id', 'flight_ended_at'))
            for key in ('pickup', 'dropoff'):
                result['job'][key] = keep(item['job'][key], ('lon', 'lat', 'alt'))
            result['job']['timeline'] = [keep(p, ('time', 'lon', 'lat', 'alt')) for p in item['job']['timeline']]
        return result
    rolling = data['configuration'].get('dispatch_mode') == 'rolling'
    def drone(item):
        return {**keep(item, DRONE_KEYS), 'position': keep(item['position'], ('lon', 'lat', 'alt'))}
    def order(item):
        result = keep(item, ORDER_KEYS)
        if rolling:
            result.update(keep(item, ('dispatch_status', 'arrival_sequence', 'assigned_at', 'start_wait_seconds', 'policy')))
        if 'recovery' in data:
            result.update(keep(item, ('recovery_status', 'recovery_reason', 'current_attempt_id', 'attempt_count')))
            if 'cargo' in item: result['cargo'] = cargo(item['cargo'])
            if 'attempts' in item: result['attempts'] = [attempt(a) for a in item['attempts']]
        if 'candidates' in result:
            result['candidates'] = [keep(candidate, ('drone_id', 'eligible', 'reason', 'distance_m', 'delivered_at', 'wait_seconds', 'within_distance_limit')) for candidate in result['candidates']]
        return result
    def frame_projection(frame):
        projected = {**keep(frame, FRAME_KEYS), 'drones':[drone(item) for item in frame['drones']],
            'order_changes':[order(item) for item in frame['order_changes']], 'metrics':keep(frame['metrics'],METRIC_KEYS)}
        if rolling and 'dispatch' in frame:
            projected['dispatch'] = frame['dispatch']
        if 'recovery' in data:
            for before, after in zip(frame['drones'], projected['drones']):
                after.update(keep(before, ('attempt_id',)))
                if 'cargo' in before: after['cargo'] = cargo(before['cargo'])
        return projected
    factory = lambda: (frame_projection(frame) for frame in data['frames'])
    frames = RepeatableFrames(factory,len(data['frames'])) if stream_frames else list(factory())
    result = {
        'schema_version': 1, 'format': 'mozi-experiment-export',
        'experiment': {'run_id': detail['id'], 'city_name': detail['city_name'],
            'algorithm': {'id': method, 'name': {'shortest': '最短往返距离', 'nearest': '最近取货点', 'distance_eta': '距离与预计送达时间优化'}.get(method, method),
                          'version': detail['algorithm_version']},
            'state': detail['state'], 'end_reason': detail.get('end_reason'),
            'created_at_utc': detail['created_at'], 'started_at_utc': detail['started_at'],
            'ended_at_utc': detail['ended_at'], 'saved_at_utc': detail['saved_at'],
            'checkpoint_sim_seconds': detail['time'], 'order_count': detail['order_count']},
        'coordinates': {'geographic': 'WGS84 longitude/latitude in degrees; simulation local-frame approximation',
            'altitude': 'meters passed to Cesium as ellipsoid height; simulated, not terrain-corrected AGL',
            'local_origin_lon_deg': data['local_origin']['lon'], 'local_origin_lat_deg': data['local_origin']['lat'],
            'local_axes': 'x east meters, y north meters; pickup_local/dropoff_local are not longitude/latitude'},
        'units': {'simulation_time': 'seconds', 'wall_time': 'UTC ISO 8601', 'distance': 'meters',
                  'battery': 'percent (0-100)', 'payload': 'kilograms'},
        'configuration': data['configuration'],
        'recording': {**keep(detail['recording'], RECORDING_KEYS), 'trajectory_status': status},
        'metrics': keep(detail['snapshot']['metrics'], METRIC_KEYS), 'orders': [order(item) for item in detail['snapshot']['orders']],
        'drones': [drone(item) for item in detail['snapshot']['drones']], 'faults': [keep(item, FAULT_KEYS) for item in detail['faults']],
        'events': [keep(item, EVENT_KEYS) for item in data['events']], 'checkpoints': frames,
        'trajectory': {'encoding': 'checkpoints[].drones', 'point_count': sum(len(frame['drones']) for frame in data['frames']),
                       'interpolated': False},
    }
    if rolling:
        # Only defined runtime fields, never arbitrary checkpoint/configuration keys.
        input_keys = ('sequence', 'submitted_at', 'release_at', 'deadline_at', 'order_id', 'request_id',
                      'pickup', 'dropoff', 'payload_kg', 'deadline_seconds')
        result['configuration']['input_events'] = [keep(e, input_keys) for e in data['configuration']['input_events']]
        for original, exported in zip(data['events'], result['events']):
            if 'input' in original:
                exported['input'] = keep(original['input'], input_keys)
            if 'decision' in original:
                exported['decision'] = keep(original['decision'], ('trigger', 'candidates', 'decision_at', 'outcome', 'drone_id', 'start_at'))
            if 'input_sequence' in original:
                exported['input_sequence'] = original['input_sequence']
            for key, fields in [('control', ('action', 'speed')), ('fault_input', FAULT_KEYS),
                                ('airspace_input', ('kind', 'time', 'id', 'x', 'y', 'half'))]:
                if key in original:
                    exported[key] = keep(original[key], fields)
    if 'recovery' in data:
        result['recovery'] = {**keep(data['recovery'], ('version', 'max_reassignments')),
                              'attempts': [attempt(a) for a in data['recovery']['attempts']],
                              'decisions': [decision(d) for d in data['recovery']['decisions']]}
        for original, exported in zip(data['events'], result['events']):
            exported.update(keep(original, ('attempt_id',)))
            if 'recovery' in original: exported['recovery'] = decision(original['recovery'])
        for before, after in zip(detail['snapshot']['drones'], result['drones']):
            after.update(keep(before, ('attempt_id',)))
            if 'cargo' in before: after['cargo'] = cargo(before['cargo'])
        result['metrics'].update(keep(detail['snapshot']['metrics'], ('attempt_failed_count', 'reassigned_count', 'recovered_delivered_count')))
    return result


def csv_rows(document, name):
    experiment = document['experiment']
    run_id = experiment['run_id']
    if name == 'recovery_attempts.csv':
        for a in document['recovery']['attempts']:
            encode = lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True)
            yield (run_id, a['order_id'], a['id'], a['number'], a['drone_id'], a['status'], a['assigned_at'],
                   a.get('ended_at'), a.get('fault_id'), encode(a.get('cargo_at_failure')),
                   encode(a['job']), encode(a.get('recovery_decision')))
    elif name == 'metrics.csv':
        metric = document['metrics']
        yield (run_id, experiment['city_name'], experiment['algorithm']['id'], experiment['algorithm']['version'],
            experiment['state'], experiment['end_reason'], experiment['created_at_utc'], experiment['started_at_utc'],
            experiment['ended_at_utc'], experiment['saved_at_utc'], experiment['checkpoint_sim_seconds'], experiment['order_count'],
            *(metric.get(key) for key in ('accepted', 'delivered', 'failed', 'rejected', 'on_time', 'late_delivered', 'overdue',
                                         'average_delivery_seconds', 'p95_delivery_seconds', 'planned_distance_m')))
    elif name == 'orders.csv':
        milestones = {(event.get('order_id'), event['kind']): event['time'] for event in document['events'] if event['kind'] in ('DELIVERED', 'RETURNED')}
        for order in document['orders']:
            pickup, dropoff = order.get('pickup_local') or (None, None), order.get('dropoff_local') or (None, None)
            yield (run_id, order['id'], order['accepted'], order['state'], order.get('drone_id'), order.get('outcome'), order.get('fault_id'), order.get('failed_at'),
                *(order.get(key) for key in ('created_at', 'deadline_at', 'start_at', 'estimated_delivery_at')),
                milestones.get((order['id'], 'DELIVERED')), milestones.get((order['id'], 'RETURNED')),
                order.get('late_delivered'), order.get('overdue'), order.get('payload_kg'), *pickup, *dropoff, order.get('explanation'))
    elif name == 'drone_trajectory.csv':
        for frame in document['checkpoints']:
            for drone in frame['drones']:
                position = drone['position']
                yield (run_id, frame['seq'], frame['time'], frame['state'], frame.get('end_reason'), drone['id'],
                    position['lon'], position['lat'], position['alt'], drone['battery'], drone['phase'], drone.get('order_id'),
                    drone.get('fault_id'), drone.get('faulted'), drone.get('emergency_until'), frame['event_sequence'])
    elif name == 'events.csv':
        for event in document['events']:
            yield (run_id, event['id'], event['time'], event['kind'], event['message'], event.get('order_id'), event.get('drone_id'), event.get('fault_id'))
    elif name == 'dispatch_inputs.csv':
        for event in document['configuration']['input_events']:
            yield (run_id, event['sequence'], event['order_id'], event['request_id'], event['submitted_at'],
                   event['release_at'], event['deadline_at'], event['payload_kg'], *event['pickup'], *event['dropoff'])
    elif name == 'dispatch_decisions.csv':
        for event in document['events']:
            if 'decision' in event:
                d = event['decision']
                yield (run_id, event['id'], event['time'], event['order_id'], d['outcome'],
                       json.dumps(d['trigger'], ensure_ascii=False), json.dumps(d, ensure_ascii=False, sort_keys=True))
    elif name == 'dispatch_orders.csv':
        for order in document['orders']:
            yield (run_id, order['id'], order.get('dispatch_status'), order.get('arrival_sequence'),
                   order.get('assigned_at'), order.get('start_wait_seconds'))
    elif name == 'rolling_events.csv':
        for event in document['events']:
            yield (run_id, event['id'], event['time'], json.dumps(event, ensure_ascii=False, sort_keys=True))


def field_notes():
    lines = ['# mozi 实验导出 v1 / Experiment export v1', '',
        '所有文件绑定 manifest.run_id 和 experiment.run_id。数据为单次只读存档快照，没有重新执行算法或插值。',
        'experiment.json 保存元信息、原指标、订单、最终机队、完整事件/故障和全部已存检查点；轨迹位于 checkpoints[].drones。',
        'JSON 原字段 time、at、created_at/deadline_at/start_at/estimated_delivery_at/failed_at（订单）、registered_at/processed_at（故障）、emergency_until 均为仿真秒。',
        'experiment.*_at_utc 是带时区的真实 UTC 日期；空值表示未知，不推断结束原因。',
        'lon/lat 或 *_deg 为 WGS84 经/纬度；alt/altitude_m 是传给 Cesium 的模拟椭球高度米，不是实测离地高度。',
        'pickup_local/dropoff_local 及 *_local_m 是中心点附近的局部坐标：x 向东米，y 向北米，绝不是经纬度。原点见 coordinates。',
        'planned_distance_m 为计划航程，不能当作累计实际飞行里程；本轮不新增等待时间或准时率等原运行未提供的指标。',
        'delivered_event_sim_seconds / returned_event_sim_seconds 只取真实存档 DELIVERED / RETURNED 事件；无事件留空，预计时间不会冒充实际送达。',
        '迟到送达仍计 delivered；失败、拒单独立统计。MANUAL 表示手动停止，不代表所有订单完成。',
        'recording.trajectory_status=missing/partial/recorded 分别为无轨迹/存在更早缺口/从原始起点记录；不补造缺失历史。',
        'frame_seq 确定同一仿真时刻多帧的顺序；降采样可能有序号缺口。battery_percent 为 0–100。布尔值为 1/0；空单元格为缺失。',
        'CSV 使用 UTF-8 BOM、标准逗号/引号/CRLF；公式样式字符串（去掉前导空白后以 = + - @ 开头）添加单引号保护。JSON 保留原文本。',
        '示例：pd.read_csv(zipfile.ZipFile(path).open("drone_trajectory.csv"), encoding="utf-8-sig")',
        'manifest.files 给出其余文件的 SHA-256 与未压缩字节数；不含 manifest 自身。重复导出同一保存快照时内容确定。', '']
    lines.extend(['configuration.seed 为保存的随机种子；deadline_seconds 为默认配送时限（仿真秒）；distance_tolerance 为保存的距离容差比例（0.05 表示 5%，其他策略可为空）。', ''])
    meanings = {
        'run_id': '唯一历史运行 ID，四张表均绑定该 ID', 'city_name': '保存的城市名称',
        'algorithm': 'shortest / nearest / distance_eta 原策略标识', 'algorithm_version': '保存的算法版本',
        'state': '检查点的原订单状态（orders）或原运行状态（metrics）', 'run_state': '该历史帧的运行状态',
        'end_reason': 'COMPLETED 自然结束 / MANUAL 手动结束 / 空为未结束或未知',
        'order_count': '全部订单数量，包含未派出订单', 'accepted_count': '受理数量，包含受理后失败的订单',
        'delivered_count': '成功送达数量，包含迟到送达', 'failed_count': '受理后失败数量', 'rejected_count': '未受理/拒单数量',
        'on_time_count': '成功且准时送达数量', 'late_delivered_count': '成功但迟到送达数量',
        'overdue_count': '检查点时已超时、尚未送达且未失败数量', 'average_delivery_sim_seconds': '已送达订单的平均创建到送达秒数',
        'p95_delivery_sim_seconds': '已送达订单的 P95 创建到送达秒数', 'planned_distance_m': '计划航程米，非实际累计飞行距离',
        'frame_seq': '原帧序号，同刻多帧按序号排序，可能因降采样有缺号', 'event_sequence': '该帧已发生的事件序号边界',
        'event_id': '原事件唯一序号', 'order_id': '关联订单标识', 'drone_id': '关联无人机标识', 'fault_id': '关联模拟故障标识',
        'accepted': '是否受理，1/0', 'late_delivered': '是否迟到送达，1/0，仍计入成功', 'overdue': '检查点时是否超时，1/0',
        'faulted': '是否处于模拟故障状态，1/0，旧字段缺失留空', 'outcome': '原失败标识 FAILED；其他为空，不把未结束推断为成功',
        'phase': '原保存飞行阶段文本', 'kind': '原事件类型', 'message': '原事件文本（CSV 有公式保护）',
        'explanation': '原派单/拒单/失败解释', 'payload_kg': '载荷千克', 'lon_deg': '保存的 WGS84 经度（度）',
        'lat_deg': '保存的 WGS84 纬度（度）', 'altitude_m': '模拟椭球高度米', 'battery_percent': '原保存电量，0–100 百分比',
    }
    for name, columns in CSV_COLUMNS.items():
        lines.extend([f'## {name}', '', '| 字段 | 含义 / 单位 |', '| --- | --- |'])
        for column in columns:
            description = meanings.get(column)
            if description is None:
                description = '真实 UTC ISO 8601 时间；缺失留空' if column.endswith('_utc') else '相对运行起点的仿真秒；预估/事件字段按名称区分' if column.endswith('_seconds') else '局部平面坐标米：x 东、y 北；非经纬度' if column.endswith('_local_m') else '保存的原始值'
            lines.append(f'| {column} | {description} |')
        lines.append('')
    return '\n'.join(lines).encode('utf-8')


def encoded_chunks(document):
    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))
    pending, size = [], 0
    for text in encoder.iterencode(document):
        value = text.encode('utf-8')
        pending.append(value); size += len(value)
        if size >= 65536:
            yield b''.join(pending)
            pending, size = [], 0
    if pending:
        yield b''.join(pending)


def write_zip(artifact, document):
    manifest = {'schema_version': 1, 'run_id': document['experiment']['run_id'],
                'saved_at_utc': document['experiment']['saved_at_utc'], 'recording': document['recording'], 'files': {}}
    written = 0
    with zipfile.ZipFile(artifact.file, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        def entry(name, content):
            nonlocal written
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o600 << 16
            digest, size = hashlib.sha256(), 0
            with archive.open(info, 'w') as member:
                def write(value):
                    nonlocal written, size
                    if written + len(value) > MAX_OUTPUT_BYTES:
                        raise HistoryExportLimit('导出未压缩内容超过 128 MiB 上限，未截断数据')
                    written += len(value); size += len(value); digest.update(value); member.write(value)
                if callable(content):
                    content(write)
                else:
                    for chunk in content:
                        write(chunk)
            manifest['files'][name] = {'sha256': digest.hexdigest(), 'bytes': size}
        entry('experiment.json', encoded_chunks(document))
        tables = {**CSV_COLUMNS, **(ROLLING_CSV_COLUMNS if document['configuration'].get('dispatch_mode') == 'rolling' else {}),
                  **(RECOVERY_CSV_COLUMNS if 'recovery' in document else {})}
        for name, columns in tables.items():
            def table(write, name=name, columns=columns):
                write(b'\xef\xbb\xbf')
                class Sink:
                    def write(self, text):
                        write(text.encode('utf-8'))
                writer = csv.writer(Sink(), lineterminator='\r\n')
                writer.writerow(columns)
                for row in csv_rows(document, name):
                    writer.writerow([int(value) if isinstance(value, bool) else "'" + value
                        if isinstance(value, str) and value.lstrip()[:1] in ('=', '+', '-', '@') else value for value in row])
            entry(name, table)
        extra = (b'\nRolling mode: accepted=assigned, WAITING is neither rejected nor assigned. '
                 b'dispatch_inputs.csv records all submissions (including not released). '
                 b'All *_sim_seconds are simulation seconds; *_local_m are local east/north meters. '
                 b'start_wait_sim_seconds is observed departure minus arrival, null before departure. '
                 b'dispatch_decisions.csv preserves actual candidate/trigger JSON, not recomputed decisions.\n') if len(tables) > len(CSV_COLUMNS) else b''
        if 'recovery' in document:
            extra += (b'\nRecovery v1: only confirmed uncollected goods can be reassigned. '
                b'recovery_attempts.csv contains full saved attempt plans, not recomputed routes. '
                b'assigned/ended and job timeline times are simulation seconds; distances meters; batteries percent. '
                b'FAILED attempt is not necessarily FAILED order; accepted/delivered count unique orders. '
                b'planned_distance_m includes all attempt plans, not actual executed distance.\n')
        entry('FIELDS.md', [field_notes() + extra])
        # Serialize before entry mutates the file index; the manifest does not hash itself.
        payload = json.dumps(manifest, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        entry('manifest.json', [payload])


def build_export(store, run_id, format='json', *, cancelled=None):
    if not isinstance(run_id, str) or not re.fullmatch(ID_PATTERN, run_id):
        raise ValueError('实验 ID 格式无效')
    if format not in ('json', 'zip'):
        raise ValueError('导出格式无效')
    if not _slots.acquire(blocking=False):
        raise ExportBusy('已有两个导出正在下载，请稍后重试')
    artifact = None
    deadline = time.monotonic()+MAX_BUILD_SECONDS
    def check():
        if cancelled is not None and cancelled.is_set():
            raise ExportCancelled('导出已取消')
        if time.monotonic()>deadline:
            raise HistoryExportLimit('导出构建超过 120 秒资源上限，请缩小单次存档')
    try:
        check()
        artifact = ExportArtifact(run_id, format, check)
        with store.history_export_source(run_id, max_source_bytes=MAX_SOURCE_BYTES, max_frames=MAX_FRAMES,
                max_record_bytes=MAX_RECORD_BYTES, max_frame_bytes=MAX_FRAME_BYTES, check=check) as data:
            if data is None:
                raise ExportNotFound(run_id)
            document = export_document(data, stream_frames=True)
            if document['trajectory']['point_count'] > MAX_TRAJECTORY_ROWS:
                raise HistoryExportLimit('轨迹超过 100000 行导出上限，未截断数据')
            if format == 'zip':
                write_zip(artifact, document)
            else:
                for chunk in encoded_chunks(document):
                    artifact.write(chunk)
        artifact.finish()
        return artifact
    except BaseException:
        if artifact is not None:
            artifact.close()
        else:
            _slots.release()
        raise
