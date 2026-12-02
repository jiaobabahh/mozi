"""Run paired city-delivery comparisons without either web service."""
import argparse
import csv
import json
from pathlib import Path
from algorithms.city_delivery import CITIES, simulate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--orders', type=int, choices=range(1, 31), default=12)
    parser.add_argument('--output', type=Path, default=Path('experiments/delivery_results'))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    scenarios, rows = [], []
    for index, city in enumerate(CITIES):
        result = simulate(city['lon'], city['lat'], args.seed + index, args.orders)
        result['city_name'] = city['name']
        scenarios.append(result)
        optimized, baseline = result['optimized'], result['baseline']
        rows.append({'city': city['name'], 'seed': args.seed + index, 'orders': args.orders,
                     'optimized_km': round(optimized['total_distance_m'] / 1000, 4),
                     'baseline_km': round(baseline['total_distance_m'] / 1000, 4),
                     'saved_km': round((baseline['total_distance_m'] - optimized['total_distance_m']) / 1000, 4),
                     'optimized_average_minutes': round(optimized['average_delivery_seconds'] / 60, 4) if optimized['average_delivery_seconds'] is not None else None,
                     'baseline_average_minutes': round(baseline['average_delivery_seconds'] / 60, 4) if baseline['average_delivery_seconds'] is not None else None,
                     'optimized_rejected': len(optimized['rejected']), 'baseline_rejected': len(baseline['rejected'])})
    (args.output / 'scenarios.json').write_text(json.dumps(scenarios, ensure_ascii=False, indent=2), encoding='utf-8')
    with (args.output / 'comparison.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)
    lines = ['# 多城市配送仿真对比', '', '合成订单与障碍，固定种子。每城采用相同的站点/障碍相对布局，订单种子依次递增；不能用于比较真实城市配送效率。', '',
             '| 城市 | 种子 | 最短航程优先 km | 就近取货 km | 节省 km | 平均送达 min（优化 / 基线） |',
             '|---|---:|---:|---:|---:|---:|']
    for row in rows:
        lines.append(f"| {row['city']} | {row['seed']} | {row['optimized_km']:.2f} | {row['baseline_km']:.2f} | {row['saved_km']:.2f} | {row['optimized_average_minutes']:.1f} / {row['baseline_average_minutes']:.1f} |")
    lines += ['', '总路程包含取货、送货与返站；平均送达从统一下单时刻计算，包含排队、充电及取送停留。两种方法共享订单、机队、障碍、最短绕障路径、电量规则。', '',
              '每单独立返回固定站点，不拼单、无截止时间、无充电位容量限制；任务间按顺序执行。所选方法在这一独立往返模型内按完整往返距离派单，不声称解决一般动态车辆路径问题。', '',
              '固定巡航高度、点质量机体、矩形障碍投影；不模拟地形、实际建筑、天气、实时航空管制、感知误差或动态障碍。速度、载重、电耗、储备与充电速率均为演示假设。']
    (args.output / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'Wrote {len(rows)} paired scenarios to {args.output}')


if __name__ == '__main__':
    main()
