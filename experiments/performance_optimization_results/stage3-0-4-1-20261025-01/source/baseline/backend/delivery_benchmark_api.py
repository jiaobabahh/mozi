"""Small synchronous, bounded API for archived three-strategy comparisons."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path as FilePath
from typing import Literal

from fastapi import APIRouter, HTTPException, Path
from pydantic import Field

from backend import delivery_api
from backend.delivery_benchmark import BenchmarkBusy, BenchmarkScenario, create_comparison, digest
from backend.delivery_scenarios import ScenarioModel
from backend.experiment_export import ID_PATTERN

router = APIRouter(prefix='/api/delivery/benchmarks', tags=['delivery-benchmarks'])
Source = Literal['workspace', 'stage2-4-1']
ARCHIVE_PATH = FilePath(__file__).resolve().parents[1] / 'logs/stage2-4-1/release-benchmark.sqlite3'


def archive_read(comparison_id=None):
    """Fixed known archive, SQLite read-only: no lease, migration, or run recovery."""
    if not ARCHIVE_PATH.is_file():
        raise HTTPException(404, '阶段 2.4.1 档案库不存在')
    try:
        with closing(sqlite3.connect(ARCHIVE_PATH.resolve().as_uri() + '?mode=ro', uri=True)) as database:
            database.execute('PRAGMA query_only=ON')
            if comparison_id is not None:
                row = database.execute('SELECT record FROM delivery_comparisons WHERE id=?', (comparison_id,)).fetchone()
                return json.loads(row[0]) if row else None
            rows = database.execute('SELECT record FROM delivery_comparisons ORDER BY rowid DESC LIMIT 100').fetchall()
        result = []
        for row in rows:
            item = json.loads(row[0])
            result.append({**{k: v for k, v in item.items() if k not in ('document', 'result')},
                           'scenario_name': item.get('document', {}).get('document', {}).get('name', item['scenario_id'])})
        return result
    except (sqlite3.Error, ValueError) as error:
        raise HTTPException(503, '实验档案暂不可读；未修改或重建数据') from error


class ComparisonRequest(ScenarioModel):
    request_id: str = Field(min_length=1, max_length=100)
    scenario: BenchmarkScenario


@router.post('')
def compare(request: ComparisonRequest):
    database = delivery_api.initialize_storage()
    saved = database.workbench_get('scenario', request.scenario.scenario_id)
    if saved is None:
        raise HTTPException(404, 'Saved scenario version does not exist')
    if request.scenario.document.model_dump(mode='json') != saved['document']:
        raise HTTPException(409, 'Frozen document differs from saved scenario; save a new version first')
    try:
        return create_comparison(database, request.request_id, request.scenario)
    except BenchmarkBusy as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.get('')
def comparisons(source: Source = 'workspace'):
    return {'comparisons': archive_read() if source == 'stage2-4-1' else
            delivery_api.initialize_storage().workbench_list('comparison')}


@router.get('/sources')
def sources():
    return {'sources': [
        {'id': 'workspace', 'name': '当前工作台存档', 'available': True},
        {'id': 'stage2-4-1', 'name': '阶段 2.4.1 固定实验档案', 'available': ARCHIVE_PATH.is_file()},
    ]}


@router.get('/{comparison_id}')
def comparison(comparison_id: str = Path(pattern=ID_PATTERN), source: Source = 'workspace', validate: bool = False):
    item = archive_read(comparison_id) if source == 'stage2-4-1' else delivery_api.initialize_storage().workbench_get('comparison', comparison_id)
    if item is None:
        raise HTTPException(404, 'Comparison does not exist')
    if validate:
        # Hash in Python using the original serialization semantics (0.0 differs
        # from JS's 0); never modify an archive to repair failed integrity checks.
        keys = ('metrics', 'orders', 'drones', 'faults', 'events', 'plan', 'completion_status', 'warnings')
        try:
            protocol_matches = digest(item['document']) == item['scenario_fingerprint']
            results_match = all(digest({k: r[k] for k in keys}) == r['result_fingerprint'] for r in item['result'])
        except (KeyError, TypeError, ValueError):
            protocol_matches, results_match = False, False
        return {**item, 'read_validation': {'protocol_fingerprint_matches': protocol_matches,
                                         'result_fingerprints_match': results_match}}
    return item
