"""Single-process SQLite checkpoints for the local delivery simulation tool."""
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4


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
            self.db = sqlite3.connect(path, check_same_thread=False, timeout=5)
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.execute('PRAGMA synchronous=FULL')
            self.db.execute('PRAGMA foreign_keys=ON')
            with self.db:
                self.db.execute('CREATE TABLE IF NOT EXISTS delivery_runs (id TEXT PRIMARY KEY, state TEXT NOT NULL, saved_at TEXT NOT NULL, record TEXT NOT NULL, summary TEXT NOT NULL)')
                self.db.execute('CREATE TABLE IF NOT EXISTS delivery_keys (key TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES delivery_runs(id), content TEXT NOT NULL)')
                self.db.execute('CREATE TABLE IF NOT EXISTS scenario_versions (id TEXT PRIMARY KEY, record TEXT NOT NULL)')
                self.db.execute('CREATE TABLE IF NOT EXISTS delivery_experiments (id TEXT PRIMARY KEY, record TEXT NOT NULL)')
                self.db.execute('CREATE TABLE IF NOT EXISTS workbench_keys (key TEXT PRIMARY KEY, object_id TEXT NOT NULL, content TEXT NOT NULL)')
                for item_id, payload in self.db.execute('SELECT id, record FROM delivery_experiments').fetchall():
                    item = json.loads(payload)
                    if item['status'] in ('PENDING', 'RUNNING'):
                        item.update(status='INTERRUPTED', error='服务重启中断了实验，请重新发起；原输入已保留')
                        self.db.execute('UPDATE delivery_experiments SET record=? WHERE id=?', (json.dumps(item, ensure_ascii=False), item_id))
        except Exception:
            self._lease.close()
            raise

    def save(self, run, key=None, content=None):
        saved_at = datetime.now(timezone.utc).isoformat()
        record = run.to_record()
        record['saved_at'] = saved_at
        summary = {'id': run.id, 'city_name': run.city_name, 'state': run.state,
                   'blocked': run.blocked, 'time': run.elapsed, 'order_count': len(run.orders),
                   'delivered': run.metrics()['delivered'], 'created_at': run.created_at,
                   'saved_at': saved_at, 'recovered_at': run.recovered_at}
        encode = lambda data: json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        with self.lock, self.db:
            self.db.execute('INSERT INTO delivery_runs VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, saved_at=excluded.saved_at, record=excluded.record, summary=excluded.summary',
                            (run.id, run.state, saved_at, encode(record), encode(summary)))
            if key is not None:
                self.db.execute('INSERT INTO delivery_keys VALUES (?, ?, ?)', (key, run.id, encode(content)))
        run.saved_at = saved_at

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

    def close(self):
        with self.lock:
            try:
                self.db.close()
            finally:
                self._lease.close()

    def workbench_get(self, kind, object_id):
        table = {'scenario': 'scenario_versions', 'experiment': 'delivery_experiments'}[kind]
        with self.lock:
            row = self.db.execute(f'SELECT record FROM {table} WHERE id=?', (object_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def workbench_list(self, kind):
        table = {'scenario': 'scenario_versions', 'experiment': 'delivery_experiments'}[kind]
        with self.lock:
            rows = self.db.execute(f'SELECT record FROM {table} ORDER BY rowid DESC LIMIT 100').fetchall()
        records = [json.loads(row[0]) for row in rows]
        return [{key: value for key, value in item.items() if key not in ('document', 'result')} for item in records]

    def workbench_create(self, kind, request_id, content, record):
        table = {'scenario': 'scenario_versions', 'experiment': 'delivery_experiments'}[kind]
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
