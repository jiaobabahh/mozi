"""Freeze and execute the thesis matrix using the same engine as the web workbench."""
import argparse
from datetime import datetime, timezone
import importlib.metadata
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from time import perf_counter
import traceback

from backend.delivery_evaluation import evaluate_scenario
from backend.delivery_policy import METHODS, validate_policy
from experiments.graduation_arrivals import make_release_schedules
from experiments.graduation_analysis import aggregate, report_markdown, write_csv
from experiments.graduation_scenarios import (canonical_hash, copy_dataset, file_hash, freeze_dataset, load_dataset,
                                             write_json)
from experiments.graduation_verify import validate_evaluation

ROOT = Path(__file__).resolve().parents[1]
STRATEGIES = ('shortest', 'nearest')


def now():
    return datetime.now(timezone.utc).isoformat()


def snapshot_source(output):
    paths = [p for folder in ('algorithms', 'backend', 'experiments') for p in (ROOT / folder).glob('*.py')]
    paths += list((ROOT / 'backend/tests').glob('*.py'))
    paths += [ROOT / 'backend/requirements.txt']
    entries = []
    for path in sorted(paths):
        relative = path.relative_to(ROOT).as_posix()
        target = output / 'source' / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        entries.append({'path': relative, 'sha256': file_hash(target)})

    def git(*args):
        try:
            return subprocess.check_output(['git', *args], cwd=ROOT, text=True, encoding='utf-8').strip()
        except (OSError, subprocess.CalledProcessError):
            return 'unavailable'

    return entries, {'commit': git('rev-parse', 'HEAD'), 'status_porcelain': git('status', '--porcelain')}


def run_batch(output, *, seeds=range(42, 62), inputs=None, repeat=False, configs=None,
              strategies=STRATEGIES, distance_tolerance=.05, config_ids=None, release_interval_seconds=None):
    strategies = tuple(strategies)
    if not strategies or len(set(strategies)) != len(strategies):
        raise ValueError('Strategies must be nonempty and unique')
    for method in strategies:
        validate_policy(method, distance_tolerance)
    if config_ids and inputs is None:
        raise ValueError('Configuration subsets require frozen --inputs')
    if release_interval_seconds is not None:
        make_release_schedules([], release_interval_seconds)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    scheduled = release_interval_seconds is not None
    manifest = {'format': 'graduation-batch-v2' if scheduled else 'graduation-batch-v1', 'status': 'RUNNING', 'started_at': now(),
                'algorithm_version': 'delivery-scenario-runtime-v2' if 'distance_eta' in strategies else 'delivery-scenario-runtime-v1',
                'strategies': list(strategies),
                **({'distance_tolerance': distance_tolerance} if 'distance_eta' in strategies else {}),
                'repeat_each_run': repeat, 'runs': [], 'succeeded_runs': 0, 'failed_runs': 0}
    if scheduled:
        manifest.update(algorithm_version='delivery-dynamic-scenario-runtime-v1',
                        release_interval_seconds=float(release_interval_seconds), release_schedule_path='arrivals.json')
    write_json(output / 'manifest.json', manifest)
    try:
        source_files, git = snapshot_source(output)
        manifest.update(source_files=source_files, git=git,
                        environment={'python': sys.version, 'platform': platform.platform(),
                                     'processor': platform.processor(), 'logical_cpus': os.cpu_count(),
                                     'packages': sorted(f"{d.metadata['Name']}=={d.version}"
                                                        for d in importlib.metadata.distributions())},
                        statistics={'unit': 'seed-paired', 'bootstrap_seed': 20261018, 'bootstrap_samples': 2000})
        if inputs is None:
            freeze_dataset(output / 'inputs', seeds, configs)
        else:
            copy_dataset(inputs, output / 'inputs', config_ids)
        dataset, records = load_dataset(output / 'inputs')
        schedule_map = {}
        if scheduled:
            schedules = make_release_schedules(records, release_interval_seconds)
            write_json(output / 'arrivals.json', schedules)
            schedule_map = {(r['config_id'], r['seed']): r for r in schedules['schedules']}
        manifest.update(input_count=len(records), expected_runs=len(records) * len(strategies))
        write_json(output / 'manifest.json', manifest, replace=True)
        runs = []
        for record in records:
            schedule = schedule_map.get((record['config_id'], record['seed']))
            evaluation_options = {'release_schedule': schedule['arrivals']} if schedule is not None else {}
            for method in strategies:
                run = {'format': 'graduation-run-v1', 'status': 'RUNNING', 'strategy': method,
                       'config_id': record['config_id'], 'seed': record['seed'],
                       'input_fingerprint': record['input_fingerprint'],
                       'algorithm_version': manifest['algorithm_version']}
                if scheduled:
                    run['release_fingerprint'] = schedule['release_fingerprint']
                if method == 'distance_eta':
                    run['distance_tolerance'] = distance_tolerance
                begin = perf_counter()
                try:
                    evaluation = evaluate_scenario(record['document'], method, distance_tolerance, **evaluation_options)
                    run['evaluation'] = evaluation
                    validate_evaluation(record['document'], evaluation, **evaluation_options)
                    digest = canonical_hash(evaluation)
                    if repeat and canonical_hash(evaluate_scenario(record['document'], method, distance_tolerance, **evaluation_options)) != digest:
                        raise ValueError('Repeat evaluation was not deterministic')
                    run.update(status='SUCCEEDED', evaluation=evaluation, deterministic_sha256=digest)
                    manifest['succeeded_runs'] += 1
                except Exception as error:
                    run.update(status='FAILED', error=str(error), traceback=traceback.format_exc())
                    manifest['failed_runs'] += 1
                run['evaluation_wall_seconds'] = perf_counter() - begin
                path = f"runs/{record['config_id']}-{record['seed']}-{method}.json"
                write_json(output / path, run)
                manifest['runs'].append({'path': path})
                runs.append(run)
            if len(runs) % 20 == 0:
                write_json(output / 'manifest.json', manifest, replace=True)
                print(f"Completed {len(runs)}/{manifest['expected_runs']} runs; failures={manifest['failed_runs']}", flush=True)
        analysis = aggregate(runs, strategies)
        write_json(output / 'analysis.json', analysis)
        for key, name in (('runs', 'run_metrics.csv'), ('summary', 'summary.csv'),
                          ('pairs', 'paired_differences.csv'), ('paired_summary', 'paired_summary.csv')):
            write_csv(output / name, analysis[key])
        if 'common_service' in analysis:
            write_csv(output / 'common_service.csv', analysis['common_service'])
        (output / 'report.md').write_text(report_markdown(analysis, dataset, repeated=repeat, strategies=strategies,
                                                        distance_tolerance=distance_tolerance,
                                                        release_interval_seconds=release_interval_seconds), encoding='utf-8')
        # Catch source changes during a long batch; a mixed implementation is not valid evidence.
        if any(file_hash(ROOT / item['path']) != item['sha256'] for item in source_files):
            raise ValueError('Source changed during the batch')
        manifest.update(status='FAILED' if manifest['failed_runs'] else 'SUCCEEDED', finished_at=now(),
                        files=[{'path': p.relative_to(output).as_posix(), 'sha256': file_hash(p)}
                               for p in sorted(output.rglob('*')) if p.is_file() and p.name != 'manifest.json'])
        write_json(output / 'manifest.json', manifest, replace=True)
        return manifest
    except BaseException as error:
        manifest.update(status='INTERRUPTED' if isinstance(error, (KeyboardInterrupt, SystemExit)) else 'FAILED',
                        error=str(error), finished_at=now(), traceback=traceback.format_exc())
        write_json(output / 'manifest.json', manifest, replace=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path, help='New directory; existing directories are never overwritten')
    parser.add_argument('--seed', type=int, default=42, help='First seed when generating inputs')
    parser.add_argument('--seeds', type=int, choices=range(1, 101), default=20)
    parser.add_argument('--inputs', type=Path, help='Reuse a frozen inputs/ dataset instead of generating')
    parser.add_argument('--repeat', action='store_true', help='Evaluate each run twice and check deterministic fields')
    parser.add_argument('--strategies', nargs='+', choices=METHODS, default=list(STRATEGIES))
    parser.add_argument('--distance-tolerance', type=float, default=.05)
    parser.add_argument('--configs', nargs='+', help='Select configurations from a frozen input dataset, e.g. M0')
    parser.add_argument('--release-interval', type=float, help='Freeze scheduled arrivals at this many simulation seconds apart; omitted = static batch')
    args = parser.parse_args()
    if args.seed < 0 or args.seed + args.seeds - 1 > 2147483647:
        parser.error('Seeds must lie within 0..2147483647')
    manifest = run_batch(args.output, seeds=range(args.seed, args.seed + args.seeds),
                         inputs=args.inputs, repeat=args.repeat, strategies=args.strategies,
                         distance_tolerance=args.distance_tolerance, config_ids=args.configs,
                         release_interval_seconds=args.release_interval)
    print(f"{manifest['status']}: {manifest['succeeded_runs']}/{manifest['expected_runs']} runs; {args.output}", flush=True)
    if manifest['status'] != 'SUCCEEDED':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
