"""One readonly SQLite snapshot -> immutable, explicit historical observations."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3

from algorithms.trajectory_conflicts import Barrier, Sample, digest, finite

BARRIER_KINDS={'FAULT_TRIGGERED','RECOVERED','RESET','REPLANNED','BLOCKED'}
MAX_RECORD_BYTES=32*1024*1024
MAX_FRAME_BYTES=2*1024*1024
MAX_ARCHIVE_BYTES=128*1024*1024
MAX_FRAMES=20000


@dataclass(frozen=True)
class Archive:
    tracks: dict
    barriers: tuple
    origin: tuple
    start: float
    end: float
    manifest: dict


def load_archive(path, run_id):
    """No DeliveryRun/DeliveryStore, migrations, ticking, registry or writes."""
    path=Path(path).resolve()
    if not isinstance(run_id,str) or not run_id or not path.is_file():
        raise ValueError('An existing database and run ID are required')
    db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5)
    try:
        db.execute('PRAGMA query_only=ON');db.execute('BEGIN')
        sizes=db.execute('SELECT length(CAST(record AS BLOB)),length(CAST(summary AS BLOB)) FROM delivery_runs WHERE id=?',(run_id,)).fetchone()
        if sizes is None:raise ValueError('Historical run not found')
        frame_sizes=db.execute('SELECT count(*),coalesce(sum(length(CAST(frame AS BLOB))),0),coalesce(max(length(CAST(frame AS BLOB))),0) FROM delivery_run_frames WHERE run_id=?',(run_id,)).fetchone()
        if any(v is None for v in sizes) or sum(sizes)>MAX_RECORD_BYTES or frame_sizes[0]>MAX_FRAMES or frame_sizes[2]>MAX_FRAME_BYTES or sum(sizes)+frame_sizes[1]>MAX_ARCHIVE_BYTES:
            raise ValueError('Offline prototype input resource budget exceeded; no truncation permitted')
        row=db.execute('SELECT record,summary,saved_at FROM delivery_runs WHERE id=?',(run_id,)).fetchone()
        if row is None:raise ValueError('Historical run not found')
        raw,summary,saved_at=row;record=json.loads(raw);summary=json.loads(summary)
        if not saved_at or saved_at!=record.get('saved_at') or saved_at!=summary.get('saved_at'):
            raise ValueError('Inconsistent saved_at provenance inside one SQLite snapshot')
        if record.get('state')!='STOPPED':raise ValueError('Require a settled terminal historical run')
        end=record.get('elapsed')
        if not finite(end) or end<0:raise ValueError('Invalid stored final simulation time')
        ids=[d['id'] for d in record['scene']['drones']]
        if len(set(ids))!=len(ids) or not 2<=len(ids)<=20:raise ValueError('Invalid archived fleet')
        origin=record['scene']['frame'];origin=(origin['lon'],origin['lat'])
        tracks={key:[] for key in sorted(ids)};h=hashlib.sha256();count=0;previous_seq=0;previous_time=-1
        warnings=[]
        for seq,sql_time,payload in db.execute('SELECT seq,time,frame FROM delivery_run_frames WHERE run_id=? ORDER BY seq',(run_id,)):
            frame=json.loads(payload);at=frame.get('time')
            if frame.get('seq')!=seq or at!=sql_time or not finite(at) or at<previous_time or at<0 or at>end:
                raise ValueError('Invalid, reversed or inconsistent stored checkpoint time/sequence')
            if type(seq) is not int or seq<=previous_seq:raise ValueError('Invalid checkpoint sequence')
            sequence_gap=seq!=previous_seq+1
            if sequence_gap:warnings.append('noncontiguous_frame_sequence')
            if type(frame.get('event_sequence')) is not int or frame['event_sequence']<0:
                raise ValueError('Missing checkpoint event cursor')
            if frame.get('state') not in ('READY','RUNNING','PAUSED','STOPPED'):raise ValueError('Missing/invalid frame state')
            drones=frame.get('drones')
            if not isinstance(drones,list):raise ValueError('Missing checkpoint drones array')
            by_id={d.get('id'):d for d in drones if isinstance(d,dict)}
            if len(by_id)!=len(drones) or set(by_id)-set(ids):raise ValueError('Duplicate/foreign checkpoint device ID')
            for key in tracks:
                d=by_id.get(key)
                if d is None:
                    point=Sample(at,seq,None,'UNKNOWN',frame['state'],continuity_known=False,
                        missing_reason='device_absent_from_source_frame',event_sequence=frame['event_sequence'])
                else:
                    p=d.get('position');missing=p is None
                    if not missing and (not isinstance(p,dict) or not all(k in p for k in ('lon','lat','alt'))):
                        raise ValueError('Incomplete geographic position')
                    if not missing and (not all(finite(p[k]) for k in ('lon','lat','alt')) or not -180<=p['lon']<=180 or not -90<=p['lat']<=90):
                        raise ValueError('Invalid original geographic coordinates')
                    if not isinstance(d.get('phase'),str) or not d['phase'] or 'order_id' not in d:
                        raise ValueError('Missing phase/order association metadata')
                    faulted=d.get('faulted',False)
                    # No active cargo attempt exists during explicit station-idle states.
                    known=(d['order_id'] is None and d['phase']=='站内待命') or bool(d.get('attempt_id')) or (faulted is True and bool(d.get('fault_id')))
                    if frame.get('kind') not in ('sample','state','key'):
                        known=False;warnings.append('unknown_or_discontinuous_frame_kind')
                    point=Sample(at,seq,None if missing else (p['lon'],p['lat'],p['alt']),d['phase'],frame['state'],
                        order_id=d['order_id'],attempt_id=d.get('attempt_id'),fault_id=d.get('fault_id'),faulted=faulted,
                        continuity_known=known,incoming_break=sequence_gap or frame.get('kind') in ('gap','reset','discontinuity'),
                        event_sequence=frame['event_sequence'],battery_percent=d.get('battery'),
                        missing_reason='position_absent_from_source_frame' if missing else '')
                tracks[key].append(point)
            h.update(payload.encode());h.update(b'\n');count+=1;previous_seq=seq;previous_time=at
        if not count:raise ValueError('No stored trajectory; refusing to invent one')
        recording=record.get('recording',{})
        if recording.get('sequence',previous_seq)!=previous_seq:
            raise ValueError('Recorder cursor and final stored sequence disagree')
        if previous_time!=end or recording.get('last_time',previous_time)!=previous_time:
            warnings.append('final_snapshot_has_unrecorded_tail')
        if recording.get('origin')!='recorded':warnings.append('earlier_history_not_recorded')
        if tracks[ids[0]][0].time>0:warnings.append('leading_history_missing')
        barriers=[];event_ids=[]
        for e in record['events']:
            if type(e.get('id')) is not int or not finite(e.get('time')) or e['time']<0 or e['time']>end:
                raise ValueError('Invalid original historical event timestamp/ID')
            event_ids.append(e['id'])
            if e['kind'] in BARRIER_KINDS:
                barriers.append(Barrier(e['time'],e['id'],e['kind'],e.get('drone_id'),e.get('order_id')))
        # The immutable event list has one maximum; do not rescan it per observation.
        last_event_id=max(event_ids,default=0)
        if event_ids!=sorted(set(event_ids)) or last_event_id!=record.get('event_sequence',last_event_id):
            raise ValueError('Invalid historical event order/cursor')
        if any(s.event_sequence>last_event_id for ss in tracks.values() for s in ss):
            raise ValueError('Checkpoint references events absent from the snapshot')
        if max(s.event_sequence for ss in tracks.values() for s in ss)<last_event_id:
            warnings.append('final_events_not_checkpointed')
        # saved_at is provenance only; physics fingerprint never uses wall time.
        manifest={'run_id':run_id,'database':str(path),'algorithm_version':record['algorithm_version'],
            'record_schema_version':record['schema_version'],'created_at_utc':record['created_at'],
            'saved_at_utc':record['saved_at'],'saved_at_fields_agree':record['saved_at']==summary['saved_at'],
            'frame_count':count,'frame_payload_sha256':h.hexdigest(),'last_seq':previous_seq,'event_count':len(event_ids),
            'last_event_id':last_event_id,'events_sha256':digest(record['events']),
            'order_count':len(record['orders']),'orders_sha256':digest(record['orders']),
            'attempt_count':len(record.get('recovery',{}).get('attempts',[])),
            'sample_interval_seconds':5*recording.get('stride',1),'source_status':'partial' if warnings else 'complete',
            'warnings':sorted(set(warnings)),'coordinate_semantics':'WGS84 degrees, ellipsoid height meters; not AGL',
            'read_transaction':'mode=ro, query_only=ON, BEGIN snapshot; no runtime reconstruction'}
        return Archive(tracks,tuple(sorted(barriers,key=lambda x:(x.time,x.event_id))),origin,0.0,end,manifest)
    finally:
        db.close()
