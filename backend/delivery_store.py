"""Single-process SQLite checkpoints for the local delivery simulation tool."""
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4


class HistoryExportLimit(ValueError):
    """The bounded export cannot include this archive without truncation."""


class DeliveryStore:
    def __init__(self, path):
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self._lease = open(str(path) + '.lock', 'a+b')
        self._lease.seek(0, 2)
        if self._lease.tell() == 0:
            self._lease.write(b'0')
            self._lease.flush()
        self._lease.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self._lease.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self._lease.close()
            raise RuntimeError('配送数据文件正被另一服务使用；请使用单 worker 或独立的 MOZI_DELIVERY_DB 路径') from error
        try:
            # Cached statements retain their last bound JSON values in SQLite's
            # native heap between saves. Finalizing each statement releases those
            # large checkpoints; WAL/FULL transactions and the stored format stay
            # unchanged. SQL preparation is measured in the memory benchmark.
            self.db = sqlite3.connect(path, check_same_thread=False, timeout=5,
                                      cached_statements=0)
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.execute('PRAGMA synchronous=FULL')
            self.db.execute('PRAGMA foreign_keys=ON')
            with self.db:
                self.db.execute('CREATE TABLE IF NOT EXISTS delivery_runs (id TEXT PRIMARY KEY, state TEXT NOT NULL, saved_at TEXT NOT NULL, record TEXT NOT NULL, summary TEXT NOT NULL)')
                self.db.execute('CREATE TABLE IF NOT EXISTS delivery_keys (key TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES delivery_runs(id), content TEXT NOT NULL)')
                # Additive migration: old tables/records remain unchanged and an
                # older application can continue ignoring this independent table.
                self.db.execute('CREATE TABLE IF NOT EXISTS delivery_run_frames (run_id TEXT NOT NULL REFERENCES delivery_runs(id), seq INTEGER NOT NULL, time REAL NOT NULL, sample_tick INTEGER, frame TEXT NOT NULL, PRIMARY KEY(run_id, seq))')
                self.db.execute('CREATE TABLE IF NOT EXISTS scenario_versions (id TEXT PRIMARY KEY, record TEXT NOT NULL)')
                self.db.execute('CREATE TABLE IF NOT EXISTS delivery_experiments (id TEXT PRIMARY KEY, record TEXT NOT NULL)')
                self.db.execute('CREATE TABLE IF NOT EXISTS delivery_comparisons (id TEXT PRIMARY KEY, record TEXT NOT NULL)')
                self.db.execute('CREATE TABLE IF NOT EXISTS workbench_keys (key TEXT PRIMARY KEY, object_id TEXT NOT NULL, content TEXT NOT NULL)')
                for item_id, payload in self.db.execute('SELECT id, record FROM delivery_comparisons').fetchall():
                    item = json.loads(payload)
                    if item['status'] in ('PENDING', 'RUNNING'):
                        item.update(status='INTERRUPTED', error='Benchmark interrupted; frozen input and completed children retained; use a new request ID')
                        self.db.execute('UPDATE delivery_comparisons SET record=? WHERE id=?', (json.dumps(item, ensure_ascii=False), item_id))
                for item_id, payload in self.db.execute('SELECT id, record FROM delivery_experiments').fetchall():
                    item = json.loads(payload)
                    if item['status'] in ('PENDING', 'RUNNING'):
                        item.update(status='INTERRUPTED', error='服务重启中断了实验，请重新发起；原输入已保留')
                        self.db.execute('UPDATE delivery_experiments SET record=? WHERE id=?', (json.dumps(item, ensure_ascii=False), item_id))
        except Exception:
            self._lease.close()
            raise

    def save(self, run, key=None, content=None):
        # A storage view borrows mutable state only until it has been encoded.
        # All public snapshots/checkpoints remain detached. Keep the same lock
        # order as API mutations (run -> store), and never clear pending frames
        # or acknowledge saved_at until FULL synchronous commit succeeds.
        with run.lock:
            self._save_locked(run, key, content)

    def _save_locked(self, run, key, content):
        saved_at = datetime.now(timezone.utc).isoformat()
        record = run._record_for_storage()
        record['saved_at'] = saved_at
        record['archive_snapshot'] = run._snapshot_current(include_plan=False)
        pending = record['recording'].pop('pending')
        record['recording']['pending'] = []
        summary = {'id': run.id, 'city_name': run.city_name, 'state': run.state, 'end_reason': run.end_reason,
                   'blocked': run.blocked, 'time': run.elapsed, 'order_count': len(run.orders),
                   'delivered': record['archive_snapshot']['metrics']['delivered'],
                   'failed': record['archive_snapshot']['metrics']['failed'],
                   'late_delivered': record['archive_snapshot']['metrics']['late_delivered'], 'created_at': run.created_at,
                   'saved_at': saved_at, 'recovered_at': run.recovered_at,
                   'started_at': run.started_at, 'ended_at': run.ended_at,
                   'method': run.method, 'algorithm_version': record['algorithm_version'],
                   'metrics': record['archive_snapshot']['metrics']}
        if record['archive_snapshot'].get('dispatch_snapshot'):
            summary['dispatch_snapshot'] = True
        if record['archive_snapshot'].get('continuous'):
            summary['continuous'] = True
        if run.coordinated:
            summary.update(coordinated=True,coordination=record['archive_snapshot']['coordination'])
        if run.city_network:
            summary.update(city_network=True,optimization=dict(run.rolling['airways']['optimization']))
        encode = lambda data: json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        encoded_record, encoded_summary = encode(record), encode(summary)
        stride = record['recording']['stride']
        encoded_frames = [(run.id, frame['seq'], frame['time'], frame['sample_tick'], encode(frame)) for frame in pending
                          if frame['sample_tick'] is None or frame['sample_tick'] % stride == 0]
        encoded_content = encode(content) if key is not None else None
        with self.lock, self.db:
            self.db.execute('INSERT INTO delivery_runs VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, saved_at=excluded.saved_at, record=excluded.record, summary=excluded.summary',
                            (run.id, run.state, saved_at, encoded_record, encoded_summary))
            self.db.execute('DELETE FROM delivery_run_frames WHERE run_id=? AND sample_tick IS NOT NULL AND sample_tick % ? != 0', (run.id, stride))
            self.db.executemany('INSERT INTO delivery_run_frames VALUES (?, ?, ?, ?, ?) ON CONFLICT(run_id,seq) DO NOTHING',
                                encoded_frames)
            if key is not None:
                self.db.execute('INSERT INTO delivery_keys VALUES (?, ?, ?)', (key, run.id, encoded_content))
        run.saved_at = saved_at
        run.recording.committed()

    @staticmethod
    def _history_summary(record, summary):
        elapsed = record['elapsed']
        successful = {o['id'] for o in record['orders'] if o['accepted'] and o.get('outcome') != 'FAILED'}
        completed = [j for j in record['jobs'] if j['id'] in successful and j['delivered_at'] <= elapsed]
        metrics = summary.get('metrics') or {
            'accepted': len(record['jobs']), 'delivered': len(completed),
            'failed': sum(o.get('outcome') == 'FAILED' for o in record['orders']),
            'rejected': sum(not o['accepted'] for o in record['orders']),
            'on_time': sum(j['delivered_at'] <= j['deadline_at'] for j in completed),
            'late_delivered': sum(j['delivered_at'] > j['deadline_at'] for j in completed),
            'overdue': sum(j['id'] in successful and j['delivered_at'] > elapsed > j['deadline_at'] for j in record['jobs']),
        }
        return {**summary, 'started_at': record.get('started_at'), 'ended_at': record.get('ended_at'),
                'method': record['method'], 'algorithm_version': record['algorithm_version'],
                'end_reason': record.get('end_reason'), 'metrics': metrics,
                'legacy': 'recording' not in record}

    def history_list(self, limit=20, offset=0):
        with self.lock:
            rows = self.db.execute('SELECT record,summary FROM delivery_runs ORDER BY rowid DESC LIMIT ? OFFSET ?', (limit, offset)).fetchall()
            total = self.db.execute('SELECT COUNT(*) FROM delivery_runs').fetchone()[0]
        return {'runs': [self._history_summary(json.loads(record), json.loads(summary)) for record, summary in rows],
                'total': total, 'limit': limit, 'offset': offset}

    def history_detail(self, run_id):
        with self.lock:
            row = self.db.execute('SELECT record,summary FROM delivery_runs WHERE id=?', (run_id,)).fetchone()
            if row is None:
                return None
            count, start, end, last_seq = self.db.execute('SELECT COUNT(*),MIN(time),MAX(time),MAX(seq) FROM delivery_run_frames WHERE run_id=?', (run_id,)).fetchone()
        return self._history_detail(*map(json.loads, row), (count, start, end, last_seq))

    def _history_detail(self, record, summary, frame_info):
        count, start, end, last_seq = frame_info
        snapshot = record.get('archive_snapshot')
        if snapshot is None:
            # Single legacy checkpoint projection only; no ticking, dispatch,
            # registry insertion, database write, or fabricated trajectory.
            from backend.delivery_runtime import DeliveryRun
            isolated = DeliveryRun.from_record(record, clock=lambda: 0)
            snapshot = isolated._snapshot_current(include_plan=False)
        recording = record.get('recording', {})
        return {**self._history_summary(record, summary), 'snapshot': snapshot,
                'events': record['events'][-200:], 'event_count': len(record['events']),
                'faults': record.get('faults', []),
                'recording': {'version': 1, 'origin': recording.get('origin', 'legacy_checkpoint'),
                              'frame_count': count, 'start_time': start, 'end_time': end,
                              'last_seq': last_seq or 0, 'last_event_id': record.get('event_sequence', len(record['events'])),
                              'sample_interval_seconds': 5 * recording.get('stride', 1),
                              'has_earlier_gap': recording.get('origin', 'legacy_checkpoint') != 'recorded'}}

    def history_export_data(self, run_id, *, max_source_bytes, max_frames):
        """One read transaction; no registry, clock, dispatch or database writes."""
        with self.lock:
            self.db.execute('SAVEPOINT history_export_read')
            try:
                sizes = self.db.execute('SELECT length(CAST(record AS BLOB))+length(CAST(summary AS BLOB)) FROM delivery_runs WHERE id=?', (run_id,)).fetchone()
                if sizes is None:
                    return None
                count, start, end, last_seq, frame_bytes = self.db.execute(
                    'SELECT COUNT(*),MIN(time),MAX(time),MAX(seq),COALESCE(SUM(length(CAST(frame AS BLOB))),0) FROM delivery_run_frames WHERE run_id=?', (run_id,)).fetchone()
                if sizes[0] + frame_bytes > max_source_bytes or count > max_frames:
                    raise HistoryExportLimit('存档超过单次导出上限，未截断或生成不完整文件')
                row = self.db.execute('SELECT record,summary FROM delivery_runs WHERE id=?', (run_id,)).fetchone()
                frames = self.db.execute('SELECT frame FROM delivery_run_frames WHERE run_id=? ORDER BY seq', (run_id,)).fetchall()
            finally:
                self.db.execute('RELEASE SAVEPOINT history_export_read')
        record, summary = map(json.loads, row)
        return {'detail': self._history_detail(record, summary, (count, start, end, last_seq)),
                'events': record['events'], 'frames': [json.loads(row[0]) for row in frames],
                'local_origin': {key: record['scene']['frame'][key] for key in ('lon', 'lat')},
                'configuration': {**{key: record.get(key) for key in ('seed', 'deadline_seconds', 'distance_tolerance')},
                    **({'dispatch_mode': 'rolling', 'input_events': record['rolling']['inputs']}
                       if record.get('dispatch_mode') == 'rolling' else {}),
                    **({'recovery_enabled': True, 'max_reassignments': record['recovery']['max_reassignments'],
                        'recovery_protocol': record['recovery']['version']} if record.get('recovery') else {})},
                **({'recovery': record['recovery']} if record.get('recovery') else {})}

    def history_export_source(self, run_id, **limits):
        from backend.history_export_source import HistoryExportSource
        return HistoryExportSource(self, run_id, **limits)

    def history_frames(self, run_id, after_seq=0, limit=200):
        with self.lock:
            if self.db.execute('SELECT 1 FROM delivery_runs WHERE id=?', (run_id,)).fetchone() is None:
                return None
            rows = self.db.execute('SELECT frame FROM delivery_run_frames WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?',
                                   (run_id, after_seq, limit + 1)).fetchall()
        frames = [json.loads(row[0]) for row in rows[:limit]]
        return {'run_id': run_id, 'frames': frames, 'has_more': len(rows) > limit,
                'next_after_seq': frames[-1]['seq'] if frames else after_seq}

    def history_events(self, run_id, after_id=0, limit=200):
        record = self.get(run_id)
        if record is None:
            return None
        events = [event for event in record['events'] if event['id'] > after_id]
        return {'run_id': run_id, 'events': events[:limit], 'has_more': len(events) > limit,
                'next_after_id': events[min(limit, len(events)) - 1]['id'] if events else after_id}

    def get(self, run_id):
        with self.lock:
            row = self.db.execute('SELECT record FROM delivery_runs WHERE id=?', (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def unfinished(self):
        with self.lock:
            rows = self.db.execute("SELECT record FROM delivery_runs WHERE state != 'STOPPED'").fetchall()
        return [json.loads(row[0]) for row in rows]

    def list_runs(self):
        with self.lock:
            rows = self.db.execute('SELECT summary FROM delivery_runs ORDER BY saved_at DESC, id LIMIT 100').fetchall()
        return [json.loads(row[0]) for row in rows]

    def creation(self, key):
        with self.lock:
            row = self.db.execute('SELECT run_id, content FROM delivery_keys WHERE key=?', (key,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def linked_runs(self, prefix, limit=12, run_id=None):
        """Return mutually consistent summaries and receipts without ticking a clock."""
        with self.lock:
            rows = self.db.execute(
                """SELECT r.summary,k.content,json_extract(r.record,'$.rolling.sync.orders')
                   FROM delivery_keys k JOIN delivery_runs r ON r.id=k.run_id
                   WHERE substr(k.key,1,?)=? AND (? IS NULL OR r.id=?)
                   ORDER BY r.saved_at DESC,r.id LIMIT ?""",
                (len(prefix), prefix, run_id, run_id, limit),
            ).fetchall()
        links = []
        for summary, receipt, synced in rows:
            entry = json.loads(receipt)
            if synced:
                entry['items'].extend(json.loads(synced))
            links.append((json.loads(summary), entry))
        return links

    def close(self):
        with self.lock:
            try:
                self.db.close()
            finally:
                self._lease.close()

    def workbench_get(self, kind, object_id):
        table = {'scenario': 'scenario_versions', 'experiment': 'delivery_experiments', 'comparison': 'delivery_comparisons'}[kind]
        with self.lock:
            row = self.db.execute(f'SELECT record FROM {table} WHERE id=?', (object_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def workbench_list(self, kind):
        table = {'scenario': 'scenario_versions', 'experiment': 'delivery_experiments', 'comparison': 'delivery_comparisons'}[kind]
        with self.lock:
            rows = self.db.execute(f'SELECT record FROM {table} ORDER BY rowid DESC LIMIT 100').fetchall()
        records = [json.loads(row[0]) for row in rows]
        return [{key: value for key, value in item.items() if key not in ('document', 'result')} for item in records]

    def workbench_create(self, kind, request_id, content, record):
        table = {'scenario': 'scenario_versions', 'experiment': 'delivery_experiments', 'comparison': 'delivery_comparisons'}[kind]
        key = kind + ':' + request_id
        encoded = json.dumps(content, ensure_ascii=False, allow_nan=False, sort_keys=True)
        with self.lock, self.db:
            existing = self.db.execute('SELECT object_id, content FROM workbench_keys WHERE key=?', (key,)).fetchone()
            if existing:
                if existing[1] != encoded:
                    raise ValueError('同一请求编号不能用于不同输入')
                return self.workbench_get(kind, existing[0]), False
            item = {**record, 'id': uuid4().hex, 'created_at': datetime.now(timezone.utc).isoformat()}
            self.db.execute(f'INSERT INTO {table} VALUES (?, ?)', (item['id'], json.dumps(item, ensure_ascii=False, allow_nan=False)))
            self.db.execute('INSERT INTO workbench_keys VALUES (?, ?, ?)', (key, item['id'], encoded))
        return item, True

    def experiment_update(self, object_id, **changes):
        with self.lock, self.db:
            item = self.workbench_get('experiment', object_id)
            if item is None:
                raise ValueError('实验不存在')
            item.update(changes)
            self.db.execute('UPDATE delivery_experiments SET record=? WHERE id=?',
                            (json.dumps(item, ensure_ascii=False, allow_nan=False), object_id))
        return item

    def comparison_update(self, object_id, **changes):
        """Only the benchmark worker may finish a pending comparison; inputs stay frozen."""
        if set(changes) - {'status', 'result', 'error', 'comparison_id'}:
            raise ValueError('Comparison inputs are immutable')
        with self.lock, self.db:
            item = self.workbench_get('comparison', object_id)
            if item is None or item['status'] not in ('PENDING', 'RUNNING'):
                raise ValueError('Comparison is missing or already finalized')
            item.update(changes)
            self.db.execute('UPDATE delivery_comparisons SET record=? WHERE id=?',
                            (json.dumps(item, ensure_ascii=False, allow_nan=False), object_id))
        return item
