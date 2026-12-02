"""Paired dynamic-order experiments using the same server runtime as the API."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean
from time import perf_counter

from algorithms.city_delivery import make_scenario
from backend.delivery_runtime import DeliveryRun


def evaluate(seed, count, interval, deadline, method):
    wall = [0.0]
    run = DeliveryRun(114.0579, 22.5431, seed, 0, '合成城市', method=method, clock=lambda: wall[0])
    source = make_scenario(114.0579, 22.5431, seed, count)['orders']
    run.control('start', 1)
    latencies = []
    for index, order in enumerate(source):
        wall[0] = index * interval
        begin = perf_counter()
        run.add_order(order['pickup'], order['dropoff'], order['payload'], deadline)
        latencies.append((perf_counter() - begin) * 1000)
    wall[0] = max(wall[0], max((j['return_at'] for j in run.jobs), default=0)) + 1
    metrics = run.snapshot()['metrics']
    accepted = metrics['accepted']
    return {'seed': seed, 'strategy': method, 'orders': count, 'release_interval_seconds': interval,
            'deadline_seconds': deadline, **metrics,
            'rejection_rate': metrics['rejected'] / count,
            'on_time_rate_accepted': metrics['on_time'] / accepted if accepted else None,
            'on_time_rate_all_orders': metrics['on_time'] / count,
            'average_wait_seconds': mean(j['start'] - j['created_at'] for j in run.jobs) if accepted else None,
            'p95_planning_ms': sorted(latencies)[math.ceil(len(latencies) * .95) - 1]}, run.export()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--seeds', type=int, choices=range(1, 101), default=5)
    parser.add_argument('--orders', type=int, choices=range(1, 201), default=30)
    parser.add_argument('--interval', type=float, default=120)
    parser.add_argument('--deadline', type=float, default=1800)
    parser.add_argument('--output', type=Path, default=Path('experiments/dynamic_delivery_results'))
    args = parser.parse_args()
    if not math.isfinite(args.interval) or args.interval < 0 or not math.isfinite(args.deadline) or not 60 <= args.deadline <= 86400:
        parser.error('interval must be nonnegative; deadline must be 60–86400 seconds')
    args.output.mkdir(parents=True, exist_ok=True)
    rows = []
    for seed in range(args.seed, args.seed + args.seeds):
        for method in ('shortest', 'nearest'):
            row, recording = evaluate(seed, args.orders, args.interval, args.deadline, method)
            rows.append(row)
            (args.output / f'{seed}-{method}.json').write_text(json.dumps(recording, ensure_ascii=False, indent=2), encoding='utf-8')
    with (args.output / 'comparison.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    lines = ['# 动态订单成对实验', '', '同种子共享订单、释放时刻、障碍、机队、时限和电量规则。'
             '距离优先与就近基线都执行时限检查；模型不含拼单、共享充电位和多机时空避碰。', '',
             '拒单会改变实际服务的订单集合，因此总航程必须与送达数和拒单率一起比较，不能单凭航程宣布算法更优。', '',
             '| 种子 | 策略 | 已送达/订单 | 拒单率 | 航程 km | 平均送达 min | P95送达 min | P95派单 ms |',
             '|---|---|---|---|---|---|---|---|']
    for row in rows:
        average = '—' if row['average_delivery_seconds'] is None else f"{row['average_delivery_seconds']/60:.2f}"
        p95 = '—' if row['p95_delivery_seconds'] is None else f"{row['p95_delivery_seconds']/60:.2f}"
        lines.append(f"| {row['seed']} | {row['strategy']} | {row['delivered']}/{row['orders']} | "
                     f"{row['rejection_rate']:.1%} | {row['planned_distance_m']/1000:.2f} | {average} | {p95} | {row['p95_planning_ms']:.2f} |")
    lines += ['', '送达时间从各订单实际释放时刻计算，含等待、充电与取送停留；P95采用最近秩。'
              '派单耗时为本机测量，重跑会波动。JSON保存可导入场景与事件，CSV包含等待时间和两种准时率分母。']
    (args.output / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'Wrote {len(rows)} paired dynamic runs to {args.output}')


if __name__ == '__main__': main()
