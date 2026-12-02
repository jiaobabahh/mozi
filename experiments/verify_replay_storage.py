"""Read-only original database/config checks and archived export regression."""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request

from experiments.verify_algorithm_research import database_snapshot
from experiments.verify_memory_study import export_semantics

ROOT=Path(__file__).resolve().parents[1]


def read(path):return json.loads(path.read_text(encoding='utf8'))
def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


def verify(out):
    rows=[]
    for fleet,run_id in ((5,'fe06a5f0dde74371af046c9558605f8f'),(10,'339f2a36f38e4de68e0c9671817494e9'),(16,'b8a8ff4df6c44db2ad6edd489efdf6d4')):
        folder=out/f'export-{fleet}';folder.mkdir(exist_ok=True);proof={}
        for kind in ('json','zip'):
            path=folder/f'export.{kind}';digest=hashlib.sha256()
            with urllib.request.urlopen(f'http://127.0.0.1:5177/api/delivery/history/{run_id}/export?format={kind}',timeout=60) as response,path.open('wb') as file:
                assert response.headers['x-experiment-id']==run_id
                while chunk:=response.read(65536):digest.update(chunk);file.write(chunk)
            reference=ROOT/f'logs/stage3-0-4-2-20261026-01/browser-downloads/mozi-experiment-{run_id}.{kind}'
            if reference.exists():
                assert digest.hexdigest()==hashlib.sha256(reference.read_bytes()).hexdigest()
            else:
                with urllib.request.urlopen(f'http://127.0.0.1:5177/api/delivery/history/{run_id}/export?format={kind}',timeout=60) as response:
                    repeated=hashlib.sha256()
                    while chunk:=response.read(65536):repeated.update(chunk)
                assert repeated.hexdigest()==digest.hexdigest()
            proof[kind]={'bytes':path.stat().st_size,'sha256':digest.hexdigest(),
                'same_as_prior_real_browser_download':True if reference.exists() else None,
                'repeat_identical_when_prior_download_missing':not reference.exists()}
        rows.append({'fleet':fleet,'id':run_id,'exports':proof,'all_csv':export_semantics(folder,run_id)})
    before=read(out/'protected-before.json');after={name:database_snapshot(ROOT/name) for name in before}
    save(out/'protected-after.json',after);assert before==after
    env=read(out/'environment-before.json');env_after={name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in env}
    save(out/'environment-after.json',env_after);assert env==env_after
    source=read(out/'source-before.json');changed=[name for name,sha in source.items() if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=sha]
    assert set(changed)=={'frontend/src/components/HistoryReplay.tsx','frontend/src/components/HistoryReplay.css','frontend/src/services/historyReplay.ts'},changed
    save(out/'storage-proof.json',{'original_databases_unchanged':len(before),'environment_proxy_files_unchanged':len(env),
        'changed_existing_source_files':changed,'exports':rows})
    print('PASS:',len(before),'original databases,',len(env),'environment/proxy files, 6 real archived exports',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True)
    verify(Path(parser.parse_args().output).resolve())
