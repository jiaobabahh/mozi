"""Bounded, append-free research batch over the unchanged stage 2.4.1 engine."""
import argparse
import copy
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import time

from backend.delivery_benchmark import BenchmarkScenario, create_comparison, digest, runtime_version
from backend.delivery_scenarios import fingerprint
from backend.delivery_store import DeliveryStore
from experiments.algorithm_research import analyze, decision_evidence, validate_comparison
from experiments.graduation_scenarios import write_json
from experiments.run_benchmark import fixed_scenarios

ROOT = Path(__file__).resolve().parents[1]
RESEARCH_VERSION = 'algorithm-research-v1'


def trial_specs(seeds):
    """Declared before outcomes: three families + matched no-fault controls."""
    for seed in seeds:
        for family, document, options in fixed_scenarios(seed):
            yield {'role': 'main', 'family': family, 'seed': seed, 'document': document, 'options': options, 'repetition': 0}
            if seed == seeds[0]:
                yield {'role': 'main', 'family': family, 'seed': seed, 'document': document, 'options': options, 'repetition': 1}
            if family == 'complex':
                for repetition in range(2 if seed == seeds[0] else 1):
                    yield {'role': 'control', 'family': family, 'seed': seed, 'document': document,
                           'options': {**options, 'fault_plan': []}, 'repetition': repetition}
    # Existing documented counterexample, not selected after inspecting seeds.
    document = json.loads((ROOT / 'docs/distance_eta_tradeoff.json').read_text(encoding='utf8'))
    for tolerance in (.05, .03):
        for repetition in range(2 if tolerance == .05 else 1):
            yield {'role': 'target', 'family': f'tradeoff-eps{tolerance:.2f}', 'seed': document['seed'],
                   'document': document, 'options': {'distance_tolerance': tolerance}, 'repetition': repetition}


def source_snapshot(output):
    version = runtime_version()
    paths = set(version['source_files']) | {
        'experiments/algorithm_research.py', 'experiments/research_report.py', 'experiments/run_algorithm_research.py',
        'experiments/verify_algorithm_research.py', 'backend/tests/test_algorithm_research.py',
        'experiments/check_research_decisions.mjs', 'experiments/run_benchmark.py', 'experiments/graduation_analysis.py',
        'experiments/graduation_scenarios.py', 'frontend/src/services/algorithmBenchmark.ts', 'frontend/src/services/api.ts',
        'docs/distance_eta_tradeoff.json',
    }
    files = {}
    for relative in sorted(paths):
        path = ROOT / relative
        files[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        target = output / 'source' / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    return files


def directory_bytes(path):
    return sum(file.stat().st_size for file in Path(path).rglob('*') if file.is_file())


def write_csv(path, rows):
    with Path(path).open('w', encoding='utf-8-sig', newline='') as stream:
        if rows:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader(); writer.writerows(rows)


def analysis_provenance(output):
    """Analysis may evolve after execution; preserve both source versions explicitly."""
    paths = ['experiments/algorithm_research.py', 'experiments/research_report.py',
             'experiments/run_algorithm_research.py', 'experiments/verify_algorithm_research.py',
             'experiments/check_research_decisions.mjs', 'experiments/graduation_analysis.py',
             'frontend/src/services/algorithmBenchmark.ts', 'frontend/src/services/api.ts',
             'backend/tests/test_algorithm_research.py']
    hashes = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in paths}
    version = digest(hashes)
    folder = Path('analysis-source') / version
    for relative in paths:
        target = output / folder / relative
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() != hashes[relative]:
                raise ValueError('Saved analysis source was altered')
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)
    provenance = {'analysis_version': version, 'source_directory': folder.as_posix(), 'source_files': hashes,
                  'raw_results_sha256': hashlib.sha256((output / 'raw-results.json').read_bytes()).hexdigest()}
    write_json(output / 'analysis-provenance.json', provenance, replace=True)
    return provenance


def generate_outputs(output, validation=None):
    """Pure stored-data analysis. No DeliveryStore, dispatch or clock operations."""
    from experiments.research_report import render_report
    output = Path(output)
    raw = json.loads((output / 'raw-results.json').read_text(encoding='utf8'))
    manifest = json.loads((output / 'manifest.json').read_text(encoding='utf8'))
    provenance = analysis_provenance(output)
    analysis = analyze(raw['entries'])
    write_json(output / 'analysis.json', analysis, replace=True)
    write_csv(output / 'summary.csv', analysis['summary'])
    write_csv(output / 'paired-summary.csv', analysis['paired_summary'])
    write_csv(output / 'fault-summary.csv', analysis['fault_summary'])
    audit = [{**e, 'validation': {'protocol_fingerprint_matches': not validate_comparison(e['report']),
                                 'result_fingerprints_match': not validate_comparison(e['report'])}} for e in raw['entries']]
    write_json(output / 'audit-input.json', audit, replace=True)
    subprocess.run(['node', str(ROOT / 'experiments/check_research_decisions.mjs'),
                    str(output / 'audit-input.json'), str(output / 'observations.json')], cwd=ROOT, check=True, timeout=60)
    observations = json.loads((output / 'observations.json').read_text(encoding='utf8'))
    evidence = []
    for entry, observation in zip(raw['entries'], observations):
        if entry['report']['id'] != observation['comparison_id']:
            raise ValueError('Decision audit association mismatch')
        if not validate_comparison(entry['report']):
            current = {**decision_evidence(entry['report']), 'family': entry['family'], 'role': entry['role'],
                       'seed': entry['report']['seed'], 'repetition': entry['repetition']}
            if observation['observation']['kind'] == 'same-decisions' and current['changed_order_count']:
                raise ValueError('Python evidence and stage 2.4.2 checker disagree')
            evidence.append(current)
    write_json(output / 'decision-evidence.json', evidence, replace=True)
    validation = validation or (json.loads((output / 'validation.json').read_text(encoding='utf8'))
                                if (output / 'validation.json').exists() else {})
    report = render_report(manifest, raw['entries'], analysis, observations, evidence, validation, provenance)
    (output / 'report.md').write_text(report, encoding='utf8', newline='\n')
    return analysis


def run_research(output, seeds=tuple(range(42, 52)), *, max_wall_seconds=600, max_storage_mb=384):
    if not 1 <= len(seeds) <= 20 or len(set(seeds)) != len(seeds) or any(type(s) is not int or not 0 <= s <= 2147483647 for s in seeds):
        raise ValueError('Use 1..20 distinct valid seeds')
    if not 1 <= max_wall_seconds <= 1800 or not 32 <= max_storage_mb <= 1024:
        raise ValueError('Invalid wall-time/storage budget')
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)  # Existing archives can NEVER be overwritten.
    specs = list(trial_specs(list(seeds)))
    manifest = {'schema_version': 1, 'research_version': RESEARCH_VERSION, 'status': 'RUNNING',
                'created_at_utc': datetime.now(timezone.utc).isoformat(), 'seeds': list(seeds),
                'expected_comparisons': len(specs), 'expected_raw_runs': len(specs) * 3,
                'max_wall_seconds': max_wall_seconds, 'max_storage_mb': max_storage_mb,
                'runtime_version': runtime_version(), 'source_files': source_snapshot(output),
                'database': 'research.sqlite3', 'errors': [], 'trials': []}
    write_json(output / 'manifest.json', manifest)
    started, entries = time.monotonic(), []
    store = DeliveryStore(output / 'research.sqlite3')
    try:
        for index, item in enumerate(specs):
            if time.monotonic() - started > max_wall_seconds or directory_bytes(output) > max_storage_mb * 1024 ** 2:
                manifest['status'] = 'BUDGET_LIMIT'; break
            document, options = item['document'], item['options']
            scenario, _ = store.workbench_create('scenario', f"{item['role']}-{item['family']}-{item['seed']}",
                {'document': document, 'options': options}, {'format': 'saved-delivery-scenario-v1',
                'name': document['name'], 'city_name': document['city_name'], 'parent_id': None,
                'input_fingerprint': fingerprint(document), 'document': document})
            protocol = BenchmarkScenario(scenario_id=scenario['id'], document=copy.deepcopy(scenario['document']), **options)
            report = create_comparison(store, f'trial-{index:03d}', protocol)
            entry = {k: item[k] for k in ('role', 'family', 'repetition')}
            entry['report'] = report
            entries.append(entry)
            if store.workbench_get('comparison', report['id']) != report:
                raise ValueError('Stored comparison differs from returned report')
            manifest['trials'].append({'comparison_id': report['id'], 'role': item['role'], 'family': item['family'],
                                       'seed': item['seed'], 'repetition': item['repetition'], 'status': report['status']})
            if report['status'] != 'FINISHED':
                manifest['errors'].append({'comparison_id': report['id'], 'error': report['error']})
            write_json(output / 'manifest.json', manifest, replace=True)
            # Incremental, complete originals survive an interrupted batch.
            write_json(output / 'raw-results.json', {'schema_version': 1, 'entries': entries}, replace=True)
            print(json.dumps({'trial': index + 1, 'of': len(specs), 'family': item['family'],
                              'role': item['role'], 'seed': item['seed'], 'comparison_id': report['id']}), flush=True)
        else:
            manifest['status'] = 'FINISHED' if not manifest['errors'] else 'PARTIAL'
    except BaseException as error:
        manifest.update(status='INTERRUPTED', error=f'{type(error).__name__}: {error}')
        raise
    finally:
        store.close()
        manifest.update(wall_seconds=time.monotonic() - started, storage_bytes=directory_bytes(output))
        write_json(output / 'manifest.json', manifest, replace=True)
    if entries:
        generate_outputs(output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    parser.add_argument('--seeds', type=int, nargs='+', default=list(range(42, 52)))
    parser.add_argument('--max-wall-seconds', type=float, default=600)
    parser.add_argument('--max-storage-mb', type=int, default=384)
    parser.add_argument('--render-only', action='store_true', help='Read stored JSON only; no simulation or database writes')
    args = parser.parse_args()
    if args.render_only:
        generate_outputs(Path(args.output).resolve())
    else:
        result = run_research(args.output, args.seeds, max_wall_seconds=args.max_wall_seconds, max_storage_mb=args.max_storage_mb)
        print(json.dumps({k: result[k] for k in ('status', 'expected_raw_runs', 'wall_seconds', 'storage_bytes')}))


if __name__ == '__main__':
    main()
