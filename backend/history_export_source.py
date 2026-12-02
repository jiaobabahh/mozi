"""Bounded, repeatable frame iterators in one private read-only SQLite snapshot."""
import json
from pathlib import Path
import sqlite3
from backend.delivery_store import HistoryExportLimit


class FrameRows:
    def __init__(self, source, count):
        self.source, self.count = source, count

    def __len__(self):
        return self.count

    def __iter__(self):
        cursor = self.source.db.execute('SELECT frame FROM delivery_run_frames WHERE run_id=? ORDER BY seq', (self.source.run_id,))
        try:
            for row in cursor:
                self.source.check()
                yield json.loads(row[0])
        except sqlite3.OperationalError:
            if self.source.interrupted:
                raise self.source.interrupted
            raise
        finally:
            if self.source.db is not None:
                cursor.close()


class HistoryExportSource:
    def __init__(self, store, run_id, *, max_source_bytes, max_frames, max_record_bytes, max_frame_bytes, check):
        self.store, self.run_id, self.check = store, run_id, check
        self.limits = max_source_bytes, max_frames, max_record_bytes, max_frame_bytes
        self.db = None
        self.interrupted = None

    def __enter__(self):
        try:
            with self.store.lock:
                path = self.store.db.execute('PRAGMA database_list').fetchone()[2]
            self.path = Path(path).resolve()
            self.wal = Path(str(self.path)+'-wal')
            self.initial_wal = self.wal.stat().st_size if self.wal.exists() else 0
            self.db = sqlite3.connect(self.path.as_uri()+'?mode=ro', uri=True, timeout=5)
            self.db.execute('PRAGMA query_only=ON')
            self.db.set_progress_handler(self._progress, 1000)
            self.db.execute('BEGIN')
            sizes = self.db.execute('SELECT length(CAST(record AS BLOB))+length(CAST(summary AS BLOB)) FROM delivery_runs WHERE id=?', (self.run_id,)).fetchone()
            if sizes is None:
                return None
            count, start, end, seq, total, largest = self.db.execute(
                'SELECT COUNT(*),MIN(time),MAX(time),MAX(seq),COALESCE(SUM(length(CAST(frame AS BLOB))),0),COALESCE(MAX(length(CAST(frame AS BLOB))),0) FROM delivery_run_frames WHERE run_id=?', (self.run_id,)).fetchone()
            source_cap, frames_cap, record_cap, frame_cap = self.limits
            if sizes[0]>record_cap or largest>frame_cap or sizes[0]+total>source_cap or count>frames_cap:
                raise HistoryExportLimit('存档超过导出资源上限（源总量、单条记录、帧大小或帧数），未截断数据')
            row = self.db.execute('SELECT record,summary FROM delivery_runs WHERE id=?', (self.run_id,)).fetchone()
            record, summary = map(json.loads, row)
            self.check()
            return {'detail': self.store._history_detail(record, summary, (count,start,end,seq)),
                'events':record['events'], 'frames':FrameRows(self,count),
                'local_origin':{key:record['scene']['frame'][key] for key in ('lon','lat')},
                'configuration':{**{key:record.get(key) for key in ('seed','deadline_seconds','distance_tolerance')},
                    **({'dispatch_mode':'rolling','input_events':record['rolling']['inputs']} if record.get('dispatch_mode')=='rolling' else {}),
                    **({'recovery_enabled':True,'max_reassignments':record['recovery']['max_reassignments'],
                        'recovery_protocol':record['recovery']['version']} if record.get('recovery') else {})},
                **({'recovery':record['recovery']} if record.get('recovery') else {})}
        except BaseException:
            self.close()
            if self.interrupted:
                raise self.interrupted
            raise

    def _progress(self):
        try:
            self.check()
            if self.wal.exists() and self.wal.stat().st_size>self.initial_wal+64*1024*1024:
                self.interrupted = HistoryExportLimit('导出只读快照期间 WAL 增长超过 64 MiB，上限保护已终止导出')
                return 1
            return 0
        except Exception as error:
            self.interrupted = error
            return 1

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None

    def __exit__(self, *args):
        self.close()
