"""Read-only prior-output replay plus independent held-out arithmetic controls."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from algorithms.trajectory_conflicts import digest
from experiments.run_unified_comparison import save


def compatibility(output):
    from experiments.run_vertical_energy import verify
    from backend.vertical_energy import evaluate_energy_plan
    output.mkdir(exist_ok=False)
    verify(output/'legacy190')
    prior=Path('logs/stage3-1-4-2-1-vertical-energy-20261029-01/study');rows=[]
    for path in sorted(prior.glob('*-request.json')):
        q=json.loads(path.read_text(encoding='utf8'))
        original=json.loads(Path(q['original_input_path']).read_text(encoding='utf8'))
        previous=json.loads(Path(q['previous_result_path']).read_text(encoding='utf8'))
        expected=json.loads(path.with_name(path.name.replace('-request.json','-result.json')).read_text(encoding='utf8'))
        actual=evaluate_energy_plan(original,q['request'],previous)
        assert digest(actual)==digest(expected),str(path)
        rows.append({'path':str(path),'equal':True,'result_fingerprint':digest(actual)})
    assert len(rows)==7
    save(output/'summary.json',{'all_equal':True,'count':197,'legacy_count':190,'opt_in_energy_count':7,'energy_cases':rows})
    print('PASS197 prior outputs, including all7 explicit energy results',flush=True)


def manual(root):
    proofs=[];methods=('BASELINE','STAGGER_ONLY','SPEED_ONLY','VERTICAL_ONLY','STAGGER_SPEED','STAGGER_VERTICAL','SPEED_VERTICAL','COMBINED_ALL')
    for name in ('heldout_cross120','heldout_safe120','heldout_chain120'):
        data=json.loads((root/'frozen-inputs'/(name+'.json')).read_text(encoding='utf8'))
        result=json.loads((root/'final-study'/(name+'-result.json')).read_text(encoding='utf8'))
        # Independent equatorial ellipsoid arithmetic; never call a retimer.
        h=math.hypot(6378137+100,120)-6378137;q=(110-h)/10
        for mode in methods:
            wait=2 if mode in ('STAGGER_ONLY','STAGGER_SPEED','STAGGER_VERTICAL','COMBINED_ALL') else 0
            slow=1.25 if mode in ('SPEED_ONLY','STAGGER_SPEED','SPEED_VERTICAL','COMBINED_ALL') else 1
            lift=q if mode in ('VERTICAL_ONLY','STAGGER_VERTICAL','SPEED_VERTICAL','COMBINED_ALL') else 0
            expected={'task_start':10+wait,'first_airborne_motion':41+wait,
                      'delivered_at':71+wait+24*slow+2*lift,
                      'station_arrival':71+wait+48*slow+4*lift,
                      'turnaround_complete':73+wait+48*slow+4*lift}
            g=result['groups'][mode];actual=g['execution']['milestones']['T-A']
            error=max(abs(actual[k]-v) for k,v in expected.items())
            assert error<1e-7,(name,mode,expected,actual)
            expected_status='INFEASIBLE' if mode=='BASELINE' and name!='heldout_safe120' else 'FEASIBLE'
            assert g['classification']==expected_status,(name,mode,g['classification'])
            if name=='heldout_chain120':
                assert g['execution']['milestones']['T-A2']['task_start']==145
                assert g['metrics']['completed_tasks']==3
            proofs.append({'case':name,'method':mode,'independent_expected':expected,'max_error_seconds':error,
                           'input_fingerprint':digest(data['original']),'match':True})
    # Native all-pair coverage decomposes into190 independently enumerated calls.
    pair=json.loads((root/'final-study/twenty_forty-pair-audit.json').read_text(encoding='utf8'))
    assert all(v['status']=='PASS' and v['pair_count']==190 for v in pair.values())
    # The old/preliminary new-study inputs were never tuned after observing validation.
    input_checks=[]
    for path in sorted((root/'study').glob('*-result.json')):
        name=path.name.removesuffix('-result.json')
        first=json.loads(path.read_text(encoding='utf8'));now=json.loads((root/'final-study'/path.name).read_text(encoding='utf8'))
        data=json.loads((root/'frozen-inputs'/(name+'.json')).read_text(encoding='utf8'))
        canonical=__import__('backend.vertical_energy',fromlist=['canonical_original']).canonical_original(data['original'])
        assert first.get('input_fingerprint')==now.get('input_fingerprint')==digest(canonical) or first['status']!='EVALUATED'
        # Business results retained after adding an error-path progress guard.
        assert digest(first)==digest(now),name
        input_checks.append({'case':name,'same_input':True,'same_business_result':True})
    save(root/'independent-manual-proof.json',{'status':'PASS','heldout_24_method_time_tables':proofs,
        'pair_audit':{'groups':8,'pairs_per_group':190,'all_pass':True},
        'original21_repeated_without_parameter_tuning':input_checks,
        'limits':'Coverage uses same detector per pair, not independent detector correctness; analytic timelines above are independent'})


def protect(root):
    before=json.loads((root/'protected-before.json').read_text(encoding='utf8'))['sha256']
    after={k:hashlib.sha256(Path(k).read_bytes()).hexdigest() for k in before if Path(k).is_file()}
    changed=[k for k in before if k not in after or before[k]!=after[k]]
    databases=[k for k in before if Path(k).suffix.lower() in ('.db','.sqlite','.sqlite3')]
    old=json.loads(Path('logs/stage3-1-4-2-1-vertical-energy-20261029-01/protection-final.json').read_text(encoding='utf8'))
    env=old['environment_proxy_files']
    save(root/'protection-final.json',{'status':'PASS' if not changed else 'FAIL','protected_count':len(before),
        'unchanged_count':len(before)-len(changed),'changed':changed,'database_count':len(databases),
        'database_unchanged':all(k not in changed for k in databases),'environment_proxy_files':env,
        'environment_proxy_unchanged':all(k not in changed for k in env),'after_sha256':after,
        'method':'Read file bytes before/after; no DB writes, SQL recovery, migration, service restart or frontend change'})
    assert not changed,changed
    print('PASS protected',len(before),'DB',len(databases),'environment/proxy',len(env),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--compatibility',action='store_true')
    args=p.parse_args()
    if args.compatibility:compatibility(args.root/'compatibility')
    else:manual(args.root);protect(args.root)
