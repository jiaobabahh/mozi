"""Offline CLI; writes a NEW analysis directory, never historical events or DBs."""
import argparse
from dataclasses import asdict
import csv
import gc
import gzip
import hashlib
import json
from pathlib import Path
import time

from algorithms.trajectory_conflicts import Config,VERSION,detect
from experiments.trajectory_conflict_input import load_archive


def write_json(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf8')


def analyze(database,run_id,output,config_values,*,reference=False):
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=False)
    load_start=time.perf_counter();archive=load_archive(database,run_id)
    second=load_archive(database,run_id)
    semantic_fields=('frame_payload_sha256','events_sha256','orders_sha256','frame_count','last_seq','last_event_id','event_count','order_count','attempt_count','sample_interval_seconds')
    if any(archive.manifest[k]!=second.manifest[k] for k in semantic_fields) or archive.end!=second.end or archive.origin!=second.origin:
        raise ValueError('History content changed across readonly snapshots; stop and freeze input first')
    if archive.manifest['source_status']!='complete':
        # The pure API can analyze partial data; primary CLI evidence requires complete input.
        raise ValueError('Primary offline run requires a complete archive: '+str(archive.manifest['warnings']))
    config=Config(*archive.origin,**config_values)
    manifest={**archive.manifest,'second_snapshot_same_content':True,
        'second_snapshot_saved_at_utc':second.manifest['saved_at_utc'],
        'saved_at_changed_between_reads':archive.manifest['saved_at_utc']!=second.manifest['saved_at_utc'],
        'input_load_wall_seconds':time.perf_counter()-load_start,'module_version':VERSION,
        'module_sha256':hashlib.sha256(Path(__import__('algorithms.trajectory_conflicts',fromlist=['x']).__file__).read_bytes()).hexdigest()}
    del second;gc.collect()
    start=time.perf_counter();cpu=time.process_time()
    result=detect(archive.tracks,config,barriers=archive.barriers,start=archive.start,end=archive.end,prefilter=not reference)
    timing={'wall_seconds':time.perf_counter()-start,'cpu_seconds':time.process_time()-cpu,
        'python_peak_bytes':None,'note':'Untraced core detection; file/CSV output excluded.'}
    write_json(output/'conflicts.json',result);write_json(output/'source.json',manifest)
    write_json(output/'measurement.json',timing)
    columns=('analysis_id','conflict_id','drone_a','drone_b','start_sim_seconds','end_sim_seconds','minimum_sim_seconds',
        'min_horizontal_m','min_vertical_m','min_distance_3d_m','horizontal_at_3d_min_m','vertical_at_3d_min_m')
    with (output/'conflicts.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=columns);writer.writeheader()
        for e in result['events']:
            writer.writerow(dict(zip(columns,(result['analysis_id'],e['id'],*e['pair'],e['start'],e['end'],e['minimum']['time'],
                e['min_horizontal_m'],e['min_vertical_m'],e['minimum']['distance_3d_m'],e['minimum']['horizontal_m'],e['minimum']['vertical_m']))))
    with (output/'unknown.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f);writer.writerow(('drone_a','drone_b','start_sim_seconds','end_sim_seconds','reasons_json'))
        writer.writerows((*e['pair'],e['start'],e['end'],json.dumps(e['reasons'],ensure_ascii=False)) for e in result['unknown'])
    # Preserve every raw source observation, including duplicate-time versions.
    with (output/'observations.jsonl.gz').open('wb') as raw:
        with gzip.GzipFile(fileobj=raw,mode='wb',mtime=0,filename='') as f:
            for key in sorted(archive.tracks):
                for sample in archive.tracks[key]:
                    f.write((json.dumps({'drone_id':key,**asdict(sample)},ensure_ascii=False,allow_nan=False,sort_keys=True)+'\n').encode())
    write_json(output/'method.json',{'version':VERSION,'config':asdict(config),'interval':'inclusive H AND V cylinder',
        'coordinates':'Original WGS84 lon/lat degrees and ellipsoid height meters -> fixed-origin E,N,U meters.',
        'vertical':'Local ENU Up separation, not AGL; Euclidean 3D equals local ECEF chord distance.',
        'interpolation':'Linear ENU only within confirmed same-state/attempt intervals; no angular-degree distance calculation.',
        'unknown':'Open cells without reliable alignment are unknown; exact observations are assessed separately.',
        'duplicates':'Increasing seq at equal time: last checkpoint wins; all versions retained; changed incoming edge breaks.',
        'scope':'All observed device states including virtual station/fault states, not automatically classified as airborne.',
        'thresholds':'Explicit software screening assumptions, not aviation safety standards.',
        'minimum':'minimum stores joint 3D minimum; min_horizontal/min_vertical may occur at different instants.',
        'reference':'Unpruned time-aligned piecewise-linear solver; optimization only rejects impossible AABB cells.'})
    print(json.dumps({'analysis_id':result['analysis_id'],'events':len(result['events']),'unknown':len(result['unknown']),
        'stats':result['stats'],'measurement':timing},ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--database',required=True);p.add_argument('--run-id',required=True)
    p.add_argument('--output',required=True);p.add_argument('--horizontal-m',type=float,required=True);p.add_argument('--vertical-m',type=float,required=True)
    p.add_argument('--max-gap-s',type=float,required=True);p.add_argument('--max-speed-mps',type=float,required=True);p.add_argument('--reference',action='store_true')
    a=p.parse_args();analyze(a.database,a.run_id,a.output,{'horizontal_m':a.horizontal_m,'vertical_m':a.vertical_m,
        'max_gap_s':a.max_gap_s,'max_speed_mps':a.max_speed_mps},reference=a.reference)
