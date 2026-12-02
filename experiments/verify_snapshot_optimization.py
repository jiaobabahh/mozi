"""Read-only source, SQLite, frame and protected-data checks for stage 3.0.4.1."""
import argparse
import hashlib
import json
import pstats
from pathlib import Path
import sqlite3

from experiments.snapshot_optimization import ALLOWED_CHANGES, checksum, semantic
from experiments.performance_benchmark import write_json
from experiments.verify_algorithm_research import database_snapshot, trusted_builds

ROOT=Path(__file__).resolve().parents[1]


def verify(output, services=False):
    output=Path(output)
    index=json.loads((output/'run-index.json').read_text(encoding='utf8'))
    assert len(index)==38 and len({i['name'] for i in index})==38
    pairs=json.loads((output/'paired-checks.json').read_text())
    assert len(pairs)==19 and all(p['business_checkpoint_frames_exports_equal'] for p in pairs)
    baseline=json.loads((output/'baseline-source-manifest.json').read_text())
    diff=json.loads((output/'source-diff.json').read_text())
    assert set(diff['changed_runtime_files'])==ALLOWED_CHANGES
    for name,sha in baseline.items():
        assert hashlib.sha256((output/'source/baseline'/name).read_bytes()).hexdigest()==sha
        after=hashlib.sha256((output/'source/optimized'/name).read_bytes()).hexdigest()
        assert after==diff['optimized_manifest'][name]
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==after
        assert (sha!=after)==(name in ALLOWED_CHANGES)
    for variant in ('baseline','optimized'):
        assert hashlib.sha256((output/'source'/variant/'experiments/snapshot_optimization.py').read_bytes()).hexdigest()==diff['common_harness_sha256']
    frames_verified=0;run_ids=set()
    for case in index:
        folder=output/case['name'];r=json.loads((folder/'result.json').read_text(encoding='utf8'))
        expected_source=(output/'source'/case['variant']).resolve()
        assert Path(r['source_root']).resolve()==expected_source
        if case['profile']:
            paths={Path(filename).resolve() for filename,line,name in pstats.Stats(str(folder/'components.pstats')).stats}
            for name in ALLOWED_CHANGES:assert (expected_source/name).resolve() in paths
        assert r['completion_status']=='COMPLETED' and r['associated_run_id'] not in run_ids
        run_ids.add(r['associated_run_id'])
        db=sqlite3.connect((folder/'run.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)
        try:
            rows=db.execute('SELECT id,record FROM delivery_runs').fetchall()
            assert len(rows)==1 and rows[0][0]==r['associated_run_id']
            raw=json.loads(rows[0][1]);assert raw['state']=='STOPPED' and raw['end_reason']=='COMPLETED'
            assert checksum(semantic(raw,r['associated_run_id']))==r['checkpoint_semantic_sha256']
            business=json.loads((folder/'business.json').read_text(encoding='utf8'))
            assert business['events']==raw['events'] and business['recovery']==raw['recovery']
            count=0;h=hashlib.sha256();h.update(b'[');last=None
            for seq,at,payload in db.execute('SELECT seq,time,frame FROM delivery_run_frames ORDER BY seq'):
                frame=json.loads(payload)
                assert frame['seq']==seq and frame['time']==at
                if last:assert last[0]<seq and last[1]<=at
                if count:h.update(b',')
                h.update(json.dumps(frame,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode())
                count+=1;last=(seq,at)
            h.update(b']')
            assert count==r['history_frame_count'] and last[1]==raw['elapsed']
            assert h.hexdigest()==r['all_frames_semantic_sha256']
            frames_verified+=count
        finally:db.close()
    protected=json.loads((output/'protected-before.json').read_text())
    after={path:database_snapshot(ROOT/path) for path in protected}
    assert protected==after,'An existing archive changed; do not overwrite the baseline'
    write_json(output/'protected-after.json',after)
    envs=json.loads((output/'environment-file-hashes.json').read_text())
    assert all(hashlib.sha256(Path(path).read_bytes()).hexdigest()==sha for path,sha in envs.items())
    result={'unique_archives_reopened':len(run_ids),'paired_proofs':len(pairs),'frames_verified':frames_verified,
        'business_checkpoint_events_and_trajectories_equal':True,'deterministic_repeats_equal':True,
        'changed_runtime_files':sorted(ALLOWED_CHANGES),'identical_measuring_harness_between_variants':True,
        'protected_databases_unchanged':len(after),'environment_files_unchanged':True,
        **({'trusted_builds':trusted_builds()} if services else {})}
    write_json(output/'verification.json',result)
    print(json.dumps(result),flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',required=True)
    parser.add_argument('--check-services',action='store_true');args=parser.parse_args()
    verify(args.output,args.check_services)
