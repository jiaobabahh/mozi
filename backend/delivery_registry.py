"""Single-worker ownership of simulation clocks, idempotency and durable checkpoints."""

import logging
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from weakref import WeakValueDictionary

from backend.delivery_inputs import (
    ImportRequest,
    RunRequest,
    build_run,
    creation_content,
    import_run,
    scene_content,
)
from backend.delivery_runtime import DeliveryRun
from backend.delivery_store import DeliveryStore

logger = logging.getLogger(__name__)
ACTIVE_LIMIT = 32


class RunMissing(Exception):
    """The requested run or its source scenario is absent."""


class RunConflict(Exception):
    """An idempotency key, capacity or state precondition is no longer satisfied."""


class SaveFailed(Exception):
    """The requested state has not been committed."""


def _with_metadata(run, snapshot):
    snapshot['persistence'] = {'saved_at': run.saved_at, 'recovered_at': run.recovered_at}
    return snapshot


class RunRegistry:
    """One registry owns one store at a time. Acquire registry → run → store in that order.

    Independent runs can advance concurrently. Creation and recovery only publish
    committed runs. SQLite owns the request keys, including across worker restarts.
    """

    def __init__(self):
        self.lock = RLock()
        self.runs: dict[str, DeliveryRun] = {}
        self._finished: WeakValueDictionary[str, DeliveryRun] = WeakValueDictionary()
        self.creation_keys: dict[str, tuple[str, dict]] = {}
        self.store: DeliveryStore | None = None

    def open(self, path=None) -> DeliveryStore:
        with self.lock:
            if self.store is not None:
                return self.store
            location = (
                path
                or os.getenv('MOZI_DELIVERY_DB')
                or Path(__file__).resolve().parents[1] / 'data' / 'delivery.sqlite3'
            )
            database = DeliveryStore(location)
            try:
                records = database.unfinished()
                restored = [DeliveryRun.from_record(record, recover=True) for record in records]
                # Validate all records before changing any working clock. READY and
                # PAUSED runs retain their original archive and saved_at.
                for record, run in zip(records, restored):
                    if record['state'] == 'RUNNING':
                        database.save(run)
            except Exception:
                database.close()
                raise
            self.runs.clear()
            self._finished.clear()
            self.creation_keys.clear()
            self.runs.update((run.id, run) for run in restored)
            self.store = database
            return database

    def close(self):
        with self.lock:
            if self.store is not None:
                self.store.close()
                self.store = None
            self.runs.clear()
            self._finished.clear()
            self.creation_keys.clear()

    def _remember(self, run):
        # Readers already holding a finished run keep the same object and lock.
        # Once they leave, SQLite alone retains the archive and request key.
        if run.state == 'STOPPED':
            self._finished[run.id] = run
        else:
            self.runs[run.id] = run

    def get(self, run_id: str) -> DeliveryRun:
        with self.lock:
            database = self.open()
            run = self.runs.get(run_id) or self._finished.get(run_id)
            if run is None:
                record = database.get(run_id)
                if record is None:
                    raise RunMissing('运行实例不存在，请从历史运行选择，或创建新实例')
                run = DeliveryRun.from_record(record)
                self._remember(run)
            return run

    def check_capacity(self):
        with self.lock:
            # A stop that has not committed yet can still roll back.
            if len(self.runs) >= ACTIVE_LIMIT:
                raise RunConflict(f'已有 {ACTIVE_LIMIT} 个未结束的运行，请在历史运行中结束不用的实例')

    def register(self, run: DeliveryRun, key: str, content: dict):
        with self.lock:
            database = self.open()
            with run.lock:
                snapshot = run.snapshot()
                try:
                    database.save(run, key, content)
                except (sqlite3.Error, OSError) as error:
                    raise SaveFailed('创建失败：无法保存运行，请检查磁盘空间后重试') from error
                self._remember(run)
                if run.state != 'STOPPED':
                    self.creation_keys[key] = (run.id, content)
                return _with_metadata(run, snapshot)

    def create_linked(self, key, content, build, *, evidence=None):
        """An external snapshot and its run share one durable creation receipt.

        Consult the receipt before re-reading the source. A successful save may
        have lost its response while the original order continued to change.
        """
        with self.lock:
            previous = self.open().creation(key)
            if previous is not None:
                # Server-side evidence is captured once, never re-read on retry.
                if {k:v for k,v in previous[1].items() if k != '_review'} != content:
                    raise RunConflict('同一请求编号不能用于不同推演')
                return previous[0]
            self.check_capacity()
            run = build()
            receipt = {**content, '_review': evidence()} if evidence else content
            self.register(run, key, receipt)
            return run.id

    def create(self, request: RunRequest | ImportRequest):
        """Creation and scene import share the same ledger but separate key spaces."""
        if isinstance(request, RunRequest):
            if request.recovery_enabled and request.dispatch_mode != 'rolling':
                raise ValueError('自动恢复需要滚动调度模式')
            key = 'create:' + request.request_id
            normalize = creation_content
            content = normalize(request.model_dump(mode='json'))
            conflict = '同一请求编号不能用于不同参数'
        else:
            key = 'scene:' + request.request_id
            normalize = scene_content
            content = normalize(request.scene.model_dump(mode='json'))
            conflict = '同一请求编号不能用于不同场景'

        with self.lock:
            database = self.open()
            previous = database.creation(key)
            if previous is not None:
                if normalize(previous[1]) != content:
                    raise RunConflict(conflict)
                run = self.get(previous[0])
            else:
                self.check_capacity()
                if isinstance(request, ImportRequest):
                    run = import_run(request)
                else:
                    document = None
                    if request.scenario_id:
                        saved = database.workbench_get('scenario', request.scenario_id)
                        if saved is None:
                            raise RunMissing('场景版本不存在')
                        document = saved['document']
                    run = build_run(request, document)
                return self.register(run, key, content)
        return self.read(run)

    @contextmanager
    def _owned(self, run: DeliveryRun):
        with self.lock:
            database = self.store
            owner = self.runs.get(run.id) or self._finished.get(run.id)
            if database is None or owner is not run:
                raise RunConflict('运行实例已重新加载，请刷新状态')
        with run.lock:
            yield database
            finished = run.state == 'STOPPED'
        # Never acquire the registry lock while holding a run lock. Exceptions
        # above bypass retirement, so a rolled-back stop keeps its active slot.
        if finished:
            with self.lock:
                if self.runs.get(run.id) is run:
                    self._finished[run.id] = self.runs.pop(run.id)
                    for key, (run_id, _) in list(self.creation_keys.items()):
                        if run_id == run.id:
                            del self.creation_keys[key]

    @staticmethod
    def _commit(database, run, *, action=None, include_plan=True, revision=None):
        """Called with the run lock held. No response leaves until the save succeeds."""
        before, anchor = run.to_record(), run.anchor
        try:
            if action is not None:
                action()
            result = run.snapshot(include_plan=include_plan, known_revision=revision)
            database.save(run)
        except Exception as error:
            run.restore(before, anchor)
            if isinstance(error, (sqlite3.Error, OSError)):
                raise SaveFailed('运行未能保存，本次操作未确认成功；请检查磁盘空间后刷新状态') from error
            raise
        return _with_metadata(run, result)

    def apply(self, run, action=None, include_plan=True, revision=None):
        with self._owned(run) as database:
            return self._commit(database, run, action=action, include_plan=include_plan, revision=revision)

    def control(self, run, action, speed=None):
        with self._owned(run) as database:
            # A client can retry after the last frame was committed but the
            # response was lost. Do not change saved_at or the history order.
            if action == 'stop' and run.state == 'STOPPED':
                return _with_metadata(run, run.snapshot_current())
            return self._commit(database, run, action=lambda: run.control(action, speed))

    def read(self, run, revision=-1):
        with self._owned(run) as database:
            if not run.needs_checkpoint:
                return _with_metadata(run, run.snapshot_current(known_revision=revision))
            return self._commit(database, run, revision=revision)

    def export(self, run):
        with self._owned(run) as database:
            if run.needs_checkpoint:
                self._commit(database, run, include_plan=False)
            return run.export_current()

    def checkpoint(self):
        with self.lock:
            active = [run for run in self.runs.values() if run.state == 'RUNNING']
        for run in active:
            try:
                with self._owned(run) as database:
                    if run.state == 'RUNNING':
                        self._commit(database, run, include_plan=False)
            except (ValueError, RunConflict, SaveFailed):
                logger.exception('Automatic delivery checkpoint failed for %s', run.id)
