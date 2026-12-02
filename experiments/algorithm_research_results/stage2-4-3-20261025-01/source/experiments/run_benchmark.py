"""Reproducible stage 2.4.1 acceptance matrix; stores EVERY repetition.

Run from the repository root with `python -m experiments.run_benchmark --help`.
"""
import argparse
import csv
import json
from pathlib import Path

from backend.delivery_benchmark import BenchmarkScenario, create_comparison
from backend.delivery_scenarios import example_document, fingerprint
from backend.delivery_store import DeliveryStore


def fixed_scenarios(seed):
    for name, count in [('small', 3), ('medium', 16), ('complex', 12)]:
        document = example_document(114.0579, 22.5431, name, seed, count).model_dump(mode='json')
        options = {}
        if name == 'medium':
            options['release_schedule'] = [{'order_id': o['id'], 'released_at': i * 20}
                                           for i, o in enumerate(document['orders'])]
        if name == 'complex':
            for order in document['orders']:
                order['deadline_minutes'] = 25
            options['fault_plan'] = [dict(id='fixed-flight-failure', kind='DRONE_FAILURE', at=20,
                                          order_id=document['orders'][0]['id'])]
        yield name, document, options


def run_matrix(database, output, seeds, repetitions=2):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    store = DeliveryStore(database)
    reports = []
    try:
        for seed in seeds:
            for name, document, options in fixed_scenarios(seed):
                version, _ = store.workbench_create('scenario', f'benchmark-{name}-{seed}', document,
                    {'format': 'saved-delivery-scenario-v1', 'name': document['name'],
                     'city_name': document['city_name'], 'parent_id': None,
                     'input_fingerprint': fingerprint(document), 'document': document})
                spec = BenchmarkScenario(scenario_id=version['id'], document=version['document'], **options)
                prior = None
                for repetition in range(repetitions):
                    report = create_comparison(store, f'benchmark-{name}-{seed}-repeat-{repetition}', spec)
                    if report['status'] != 'FINISHED':
                        raise RuntimeError(f"Benchmark failed: {report['error']}")
                    hashes = [r['result_fingerprint'] for r in report['result']]
                    if prior is not None and hashes != prior:
                        raise RuntimeError('Repeated strategy results differ')
                    prior = hashes
                    if store.workbench_get('comparison', report['id']) != report:
                        raise RuntimeError('Stored report differs')
                    reports.append({'name': name, 'seed': seed, 'repetition': repetition, 'report': report})
        data = {'schema_version': 1, 'repetitions': repetitions, 'seeds': list(seeds),
                'deterministic_repeats_match': True, 'comparisons': reports}
        (output / 'results.json').write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding='utf8')
        columns = ['name', 'seed', 'repetition', 'comparison_id', 'associated_run_id', 'algorithm', 'completion_status',
                   'scenario_fingerprint', 'result_fingerprint'] + list(reports[0]['report']['metric_definitions'])
        with (output / 'metrics.csv').open('w', encoding='utf-8-sig', newline='') as file:
            writer = csv.DictWriter(file, fieldnames=columns)
            writer.writeheader()
            for item in reports:
                for result in item['report']['result']:
                    writer.writerow({**{k: item[k] for k in ('name', 'seed', 'repetition')},
                                     **{k: result[k] for k in columns[3:9]}, **result['metrics']})
        return data
    finally:
        store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True, help='Independent SQLite path; never use the live database')
    parser.add_argument('--output', required=True)
    parser.add_argument('--seeds', type=int, nargs='+', default=[42])
    parser.add_argument('--repetitions', type=int, choices=range(1, 11), default=2)
    args = parser.parse_args()
    if len(args.seeds) > 20 or len(set(args.seeds)) != len(args.seeds):
        parser.error('Use 1..20 distinct seeds')
    result = run_matrix(args.db, args.output, args.seeds, args.repetitions)
    print(json.dumps({'comparisons': len(result['comparisons']), 'strategy_runs': 3 * len(result['comparisons']),
                      'repeated_results_equal': result['deterministic_repeats_match']}))


if __name__ == '__main__':
    main()
