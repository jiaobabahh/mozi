"""Audit actual export files against frozen legacy projection and original DBs."""
import argparse
import ast
import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import statistics
from threading import RLock
import zipfile
from backend.delivery_store import DeliveryStore
from experiments.verify_algorithm_research import database_snapshot

ROOT=Path(__file__).resolve().parents[1]


def read(path):return json.loads(Path(path).read_text(encoding='utf8'))
def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


def verify(out):
    out=Path(out).resolve();index=read(out/'final-measurement-index.json');assert len(index)==18
    all_results=[{**entry,**read(out/entry['name']/'result.json')} for entry in index]
    latency=[{**entry,**read(out/entry['name']/'result.json')} for entry in read(out/'latency-index.json')]
    for result in all_results+latency:
        directory='baseline-source' if result['variant']=='before' else 'final-after-source'
        assert Path(result['source_file']).resolve()==(out/directory/'backend/experiment_export.py').resolve()
    paired=[]
    for before in [r for r in all_results if r['variant']=='before']:
        after=next(r for r in all_results if r['variant']=='after' and all(r[k]==before[k] for k in ('case','format','repeat','trace')))
        assert before['artifact_sha256']==after['artifact_sha256'] and before['artifact_bytes']==after['artifact_bytes']
        assert before['residual_open_tempfiles']==after['residual_open_tempfiles']==0
        paired.append({'before':before['name'],'after':after['name'],'sha256':after['artifact_sha256'],'identical_bytes':True})
    save(out/'paired-proof.json',paired);save(out/'raw-results.json',all_results)
    assert len(latency)==16
    clean_pairs=[];clean_summary=[]
    for before in [r for r in latency if r['variant']=='before']:
        after=next(r for r in latency if r['variant']=='after' and all(r[k]==before[k] for k in ('case','format','repeat')))
        assert before['artifact_sha256']==after['artifact_sha256'] and before['artifact_bytes']==after['artifact_bytes']
        assert before['residual_open_tempfiles']==after['residual_open_tempfiles']==0
        clean_pairs.append({'before':before['name'],'after':after['name'],'identical_bytes':True})
    for case in ('normal','large'):
        for format in ('json','zip'):
            item={'case':case,'format':format,'technical_repeats':2}
            for variant in ('before','after'):
                rows=[r for r in latency if r['case']==case and r['format']==format and r['variant']==variant]
                item[variant]={field:{'mean':statistics.mean(r[field] for r in rows),'min':min(r[field] for r in rows),'max':max(r[field] for r in rows)}
                    for field in ('wall_seconds','cpu_seconds','os_process_peak_bytes','temporary_disk_peak_bytes')}
            clean_summary.append(item)
    save(out/'latency-results.json',latency);save(out/'latency-summary.json',clean_summary);save(out/'latency-paired-proof.json',clean_pairs)
    with (out/'latency-measurements.csv').open('w',encoding='utf-8-sig',newline='') as file:
        columns=[k for k,v in latency[0].items() if not isinstance(v,dict)]
        writer=csv.DictWriter(file,fieldnames=columns,extrasaction='ignore');writer.writeheader();writer.writerows(latency)
    fields=[k for k,v in all_results[0].items() if not isinstance(v,dict)]
    with (out/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(all_results)
    summary=[]
    for case in ('normal','large'):
        for format in ('json','zip'):
            row={'case':case,'format':format,'repetitions':2}
            for variant in ('before','after'):
                rows=[r for r in all_results if r['case']==case and r['format']==format and r['variant']==variant and not r['trace']]
                for field in ('wall_seconds','cpu_seconds','os_process_peak_bytes','temporary_disk_peak_bytes'):
                    values=[r[field] for r in rows];row[variant+'_'+field]={'mean':statistics.mean(values),'min':min(values),'max':max(values)}
                row[variant+'_components_mean']={k:statistics.mean(r['component_measurements'].get(k,0) for r in rows) for k in rows[0]['component_measurements']}
            summary.append(row)
    save(out/'summary.json',summary)
    spec=importlib.util.spec_from_file_location('frozen_export_reference',out/'baseline-source/backend/experiment_export.py')
    reference=importlib.util.module_from_spec(spec);spec.loader.exec_module(reference)
    facade=DeliveryStore.__new__(DeliveryStore);facade.lock=RLock()
    facade.db=sqlite3.connect((out/'browser.sqlite3').as_uri()+'?mode=ro',uri=True)
    expected_db=read(out/'browser-db-before.json');assert database_snapshot(out/'browser.sqlite3')==expected_db
    files={}
    try:
        for case,run_id in {'normal':'fe06a5f0dde74371af046c9558605f8f','large':'b8a8ff4df6c44db2ad6edd489efdf6d4','partial':'legacy-partial-export','missing':'legacy-missing-export'}.items():
            raw=facade.history_export_data(run_id,max_source_bytes=128*1024*1024,max_frames=20000)
            expected=reference.export_document(raw)
            json_path=out/'browser-downloads'/f'mozi-experiment-{run_id}.json'
            zip_path=json_path.with_suffix('.zip');payload=json_path.read_bytes();document=json.loads(payload)
            assert document==expected
            with zipfile.ZipFile(zip_path) as archive:
                assert archive.testzip() is None and archive.read('experiment.json')==payload
                manifest=json.loads(archive.read('manifest.json'));counts={}
                for name,entry in manifest['files'].items():
                    content=archive.read(name)
                    assert entry=={'sha256':hashlib.sha256(content).hexdigest(),'bytes':len(content)}
                    if name.endswith('.csv'):
                        rows=list(csv.DictReader(io.StringIO(content.decode('utf-8-sig'))));counts[name]=len(rows)
                        assert all(r['run_id']==run_id for r in rows)
                        columns=next(csv.reader(io.StringIO(content.decode('utf-8-sig'))))
                        # Compare every CSV value using the frozen pre-fix
                        # protocol, including formulas, Unicode, jobs/decisions.
                        def cell(v):
                            if v is None:return ''
                            if isinstance(v,bool):return str(int(v))
                            if isinstance(v,str) and v.lstrip()[:1] in ('=','+','-','@'):return "'"+v
                            return str(v)
                        original_rows=[[cell(v) for v in row] for row in reference.csv_rows(expected,name)]
                        assert [[r[c] for c in columns] for r in rows]==original_rows,(case,name)
                if case=='large':
                    assert len(document['orders'])==120 and len(document['recovery']['attempts'])==121
                    assert document['metrics']['delivered']==119 and document['metrics']['failed']==1
                    assert document['metrics']['recovered_delivered_count']==1
                if case=='missing':
                    assert document['checkpoints']==[] and document['experiment']['end_reason'] is None
                    assert document['recording']['trajectory_status']=='missing'
                if case=='partial':assert document['recording']['has_earlier_gap'] and document['recording']['trajectory_status']=='partial'
                files[case]={'run_id':run_id,'json_bytes':len(payload),'zip_bytes':zip_path.stat().st_size,
                    'frames':len(document['checkpoints']),'events':len(document['events']),'attempts':len(document['recovery']['attempts']),
                    'csv_rows':counts,'frozen_projection_equal':True,'json_zip_bytes_equal':True}
    finally:facade.db.close()
    assert database_snapshot(out/'browser.sqlite3')==expected_db
    save(out/'file-content-proof.json',files)
    original=read(out/'protected-before.json');after={p:database_snapshot(ROOT/p) for p in original}
    assert original==after;save(out/'protected-after.json',after)
    env=read(out/'environment-before.json');assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==sha for p,sha in env.items())
    manifest=read(out/'final-after-source-manifest.json')
    assert all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==sha for p,sha in manifest.items())
    for name in ('save','_save_locked'):
        extract=lambda p:next(n for n in ast.walk(ast.parse(Path(p).read_text(encoding='utf8'))) if isinstance(n,ast.FunctionDef) and n.name==name)
        assert ast.dump(extract(ROOT/'backend/delivery_store.py'),include_attributes=False)==ast.dump(extract(out/'baseline-source/backend/delivery_store.py'),include_attributes=False)
    for name in ('backend/delivery_runtime.py','backend/delivery_recording.py','backend/delivery_policy.py','algorithms/city_delivery.py'):
        assert (ROOT/name).read_bytes()==(out/'baseline-source'/name).read_bytes()
    downloads=read(out/'download-events.json');assert downloads['headed'] and len(downloads['complete'])==8
    browser=read(out/'browser-result.json');assert browser['database_unchanged'] and browser['final_resources']['active']==0
    result={'status':'PASS','paired_measurements':len(paired)+len(clean_pairs),'measured_workers':len(index)+len(latency),'byte_identical_pairs':len(paired)+len(clean_pairs),
        'browser_completed_files':8,'large_order_count':120,'protected_databases_unchanged':len(after),
        'environment_and_old_proxies_unchanged':True,'snapshot_and_policy_functions_unchanged':True,'browser_database_readonly':True,
        'source_fingerprint_note':'Final frozen module manifest matches workspace; legacy/default-limit failures remain in raw worker results.'}
    save(out/'verification.json',result);print(json.dumps({'verification':result,'summary':summary}))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args();verify(args.output)
