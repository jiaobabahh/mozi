"""Read-only, pinned offline outputs. No runtime reconstruction or detection."""
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
from fastapi import APIRouter, HTTPException, Response
from algorithms.trajectory_conflicts import VERSION, Config, _validate_config, digest
from experiments.trajectory_conflict_input import load_archive

ROOT=Path(__file__).resolve().parents[1]
CATALOG=Path(__file__).with_name('conflict_catalog.json')
router=APIRouter(prefix='/api/delivery',tags=['readonly-conflict-analysis'])


def pinned(entry):
    path=(ROOT/entry['path']).resolve()
    if not path.is_relative_to(ROOT) or path.stat().st_size>32*1024*1024:
        raise ValueError('Analysis resource outside approved bounds')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=entry['sha256']:raise ValueError('Analysis file checksum mismatch')
    return json.loads(raw)


def read_analysis(run_id, database, *, catalog=None):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',run_id):raise ValueError('Invalid experiment ID')
    catalog=json.loads(CATALOG.read_text(encoding='utf8')) if catalog is None else catalog
    if run_id not in catalog:return {'status':'not_analyzed','run_id':run_id}
    entry=catalog[run_id];result=pinned(entry['result'])
    if result['schema_version']!=1 or result['analysis_version']!=VERSION:raise ValueError('Unsupported analysis version')
    _validate_config(Config(**result['config']))
    if digest(result['config'])!=result['config_fingerprint']:raise ValueError('Configuration fingerprint mismatch')
    if digest({'version':VERSION,'input':result['input_fingerprint'],'config':result['config_fingerprint']})!=result['analysis_id']:
        raise ValueError('Analysis identity mismatch')
    if run_id=='synthetic-test':
        if result.get('source_kind')!='SYNTHETIC_UNIT_FIXTURE_NOT_HISTORICAL':raise ValueError('Unlabelled demo')
        return {'status':'analyzed','run_id':run_id,'synthetic':True,'result':result}
    source=pinned(entry['source'])
    if source['run_id']!=run_id or source['coordinate_semantics']!='WGS84 degrees, ellipsoid height meters; not AGL':
        raise ValueError('Source identity/coordinate mismatch')
    archive=load_archive(database,run_id)
    for field in ('frame_payload_sha256','events_sha256','orders_sha256','algorithm_version','record_schema_version','frame_count','last_seq','last_event_id'):
        if source[field]!=archive.manifest[field]:raise ValueError('Archived input changed: '+field)
    if archive.manifest['source_status']!='complete':raise ValueError('Incomplete archived input')
    config=result['config']
    if (config['origin_lon'],config['origin_lat'])!=archive.origin:raise ValueError('Coordinate origin mismatch')
    fingerprint=digest({'tracks':{k:[asdict(s) for s in archive.tracks[k]] for k in sorted(archive.tracks)},
        'barriers':[asdict(b) for b in sorted(archive.barriers,key=lambda x:(x.time,x.event_id,x.kind))], 'start':archive.start,'end':archive.end})
    if fingerprint!=result['input_fingerprint'] or result['time_horizon']!={'start':archive.start,'end':archive.end}:
        raise ValueError('Input fingerprint/time mismatch')
    return {'status':'analyzed','run_id':run_id,'synthetic':False,'result':result}


@router.get('/history/{run_id}/conflicts')
def conflict_analysis(run_id:str, response:Response):
    response.headers['Cache-Control']='no-store'
    database=os.getenv('MOZI_DELIVERY_DB') or ROOT/'data/delivery.sqlite3'
    try:return read_analysis(run_id,database)
    except (ValueError,KeyError,TypeError,OSError,json.JSONDecodeError) as error:
        raise HTTPException(409,detail='冲突分析校验失败；未将异常结果视为安全。') from error
