"""Regenerate publication figures from verified frozen experiment archives."""
import argparse
from datetime import datetime, timezone
import importlib.metadata
from pathlib import Path
import platform

from experiments.graduation_analysis import write_csv
from experiments.graduation_scenarios import file_hash, read_json, write_json
from experiments.graduation_verify import verify_batch

NAMES = {'M0': 'Baseline', 'orders-12': '12 orders', 'orders-60': '60 orders',
         'drones-2': '2 drones', 'drones-8': '8 drones', 'obstacles-0': '0 obstacles',
         'obstacles-8': '8 obstacles', 'deadline-20': '20 min limit', 'deadline-60': '60 min limit',
         'battery-30': '30% battery', 'battery-60': '60% battery'}


def paired_values(analysis, metric, *, scale=1):
    rows = []
    for row in analysis['paired_summary']:
        if row['left'] != 'shortest' or row['right'] != 'distance_eta' or row['metric'] != metric:
            continue
        if row['mean'] is None or row['ci95_low'] is None or row['ci95_high'] is None:
            raise ValueError('A plotted comparison is missing data')
        rows.append({'config_id': row['config_id'], 'metric': metric, 'n': row['n'],
                     'mean': -row['mean'] / scale, 'low': -row['ci95_high'] / scale,
                     'high': -row['ci95_low'] / scale})
    return rows


def make_figures(static_batch, dynamic_batches, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    static_batch, output = Path(static_batch), Path(output)
    dynamic_batches = [Path(p) for p in dynamic_batches]
    sources = [static_batch, *dynamic_batches]
    verified = [verify_batch(path) for path in sources]
    if any(result['status'] != 'PASSED' for result in verified):
        raise ValueError('Unverified figure source')
    manifests = [read_json(path / 'manifest.json') for path in sources]
    if 'release_interval_seconds' in manifests[0]:
        raise ValueError('Static figure requires a static batch')
    if [m.get('release_interval_seconds') for m in manifests[1:]] != [0, 60, 120]:
        raise ValueError('Dynamic figure requires 0, 60 and 120 second batches in that order')
    output.mkdir(parents=True, exist_ok=False)
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.spines.top': False,
                         'axes.spines.right': False, 'svg.fonttype': 'none', 'pdf.fonttype': 42})
    data = read_json(static_batch / 'analysis.json')
    configs = [c['id'] for c in read_json(static_batch / 'inputs/dataset.json')['configs']]
    static_rows = []
    fig, axes = plt.subplots(3, 1, figsize=(11.5, 9), sharex=True, layout='constrained')
    for ax, (metric, unit, scale) in zip(axes, (
            ('delivered', 'Delivered orders (C - A)', 1),
            ('planned_distance_m', 'Total distance, km (C - A)', 1000),
            ('average_wait_seconds', 'Mean wait, seconds (C - A)', 1))):
        rows = {r['config_id']: r for r in paired_values(data, metric, scale=scale)}
        ordered = [rows[c] for c in configs]
        static_rows.extend(ordered)
        averages = [r['mean'] for r in ordered]
        errors = [[r['mean'] - r['low'] for r in ordered], [r['high'] - r['mean'] for r in ordered]]
        ax.errorbar(range(len(configs)), averages, yerr=errors, fmt='o', capsize=4,
                    color='#235789', elinewidth=1.4, markersize=5)
        ax.axhline(0, color='#777777', linewidth=.8, linestyle='--')
        ax.set_ylabel(unit)
        ax.grid(axis='y', color='#dddddd', linewidth=.5)
    axes[-1].set_xticks(range(len(configs)), [NAMES[c] for c in configs], rotation=35, ha='right')
    fig.suptitle('Static scenario comparison: distance-tolerance ETA policy vs distance-first\n'
                 '20 paired seeds per configuration; 95% bootstrap intervals; epsilon = 0.05', fontsize=12)
    for suffix in ('png', 'svg', 'pdf'):
        fig.savefig(output / f'static-paired-effects.{suffix}', dpi=220)
    plt.close(fig)
    write_csv(output / 'static-paired-values.csv', static_rows)

    analyses = [read_json(path / 'analysis.json') for path in dynamic_batches]
    mean_rows, paired_rows = [], []
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.7), layout='constrained')
    methods = ('shortest', 'nearest', 'distance_eta')
    labels = ('A: distance-first', 'B: nearest pickup', 'C: tolerance + ETA')
    colors = ('#235789', '#bd672b', '#3f8060')
    for i, (method, label, color) in enumerate(zip(methods, labels, colors)):
        means = []
        for interval, analysis in zip((0, 60, 120), analyses):
            row = next(r for r in analysis['summary'] if r['config_id'] == 'M0' and
                       r['strategy'] == method and r['metric'] == 'delivered')
            means.append(row['mean'])
            mean_rows.append({'release_interval_seconds': interval, 'strategy': method, **row})
        axes[0].bar([x + (i - 1) * .24 for x in range(3)], means, width=.23, label=label, color=color)
    axes[0].set_xticks(range(3), ['0 s', '60 s', '120 s'])
    axes[0].set_xlabel('Order release interval')
    axes[0].set_ylabel('Mean delivered orders / 30')
    axes[0].set_ylim(0, 30)
    axes[0].legend(frameon=False, fontsize=9, loc='upper left')
    axes[0].grid(axis='y', color='#dddddd', linewidth=.5)
    for interval, analysis in zip((0, 60, 120), analyses):
        row = paired_values(analysis, 'average_wait_seconds')[0]
        paired_rows.append({'release_interval_seconds': interval, **row})
    averages = [r['mean'] for r in paired_rows]
    errors = [[r['mean'] - r['low'] for r in paired_rows], [r['high'] - r['mean'] for r in paired_rows]]
    axes[1].errorbar(range(3), averages, yerr=errors, fmt='o', capsize=5, color='#235789', markersize=6)
    axes[1].axhline(0, color='#777777', linewidth=.8, linestyle='--')
    axes[1].set_xticks(range(3), ['0 s', '60 s', '120 s'])
    axes[1].set_xlabel('Order release interval')
    axes[1].set_ylabel('Mean wait difference, seconds (C - A)')
    axes[1].grid(axis='y', color='#dddddd', linewidth=.5)
    fig.suptitle('Scheduled arrivals: service counts and paired waiting-time differences\n'
                 '20 seeds; release spans differ across intervals; 95% intervals on right panel', fontsize=11)
    for suffix in ('png', 'svg', 'pdf'):
        fig.savefig(output / f'dynamic-arrivals.{suffix}', dpi=220)
    plt.close(fig)
    write_csv(output / 'dynamic-mean-values.csv', mean_rows)
    write_csv(output / 'dynamic-paired-values.csv', paired_rows)
    manifest = {'format': 'graduation-figures-v1', 'created_at': datetime.now(timezone.utc).isoformat(),
                'matplotlib': matplotlib.__version__, 'python': platform.python_version(),
                'packages': sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions()),
                'generator_sha256': file_hash(Path(__file__)),
                'sources': [{'directory': path.as_posix(), 'manifest_sha256': file_hash(path / 'manifest.json'),
                             'analysis_sha256': file_hash(path / 'analysis.json'), 'verification': check}
                            for path, check in zip(sources, verified)],
                'files': [{'path': p.name, 'sha256': file_hash(p)} for p in sorted(output.iterdir()) if p.is_file()]}
    write_json(output / 'figures.json', manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--static', required=True, type=Path)
    parser.add_argument('--dynamic', required=True, nargs=3, type=Path, metavar=('I0', 'I60', 'I120'))
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    result = make_figures(args.static, args.dynamic, args.output)
    print(f"Wrote {len(result['files'])} figure/data files to {args.output}")


if __name__ == '__main__':
    main()
