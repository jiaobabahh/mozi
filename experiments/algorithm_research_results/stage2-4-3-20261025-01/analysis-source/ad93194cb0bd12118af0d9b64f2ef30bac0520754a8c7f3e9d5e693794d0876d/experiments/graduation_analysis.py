"""Seed-level paired statistics; missing observations never become zeroes."""
import csv
import math
import random
from collections import defaultdict
from statistics import mean, stdev

METRICS = ('delivered', 'rejected', 'rejection_rate', 'planned_distance_m',
           'average_wait_seconds', 'p95_wait_seconds', 'average_delivery_seconds',
           'p95_delivery_seconds', 'on_time_rate_all', 'on_time_rate_accepted')
LOWER_BETTER = set(METRICS) - {'delivered', 'on_time_rate_all', 'on_time_rate_accepted'}


def percentile95(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1] if values else None


def describe(values):
    present = [v for v in values if v is not None]
    if any(not math.isfinite(v) for v in present):
        raise ValueError('Nonfinite metric')
    return {'n': len(present), 'missing': len(values) - len(present),
            'mean': mean(present) if present else None,
            'sd': stdev(present) if len(present) > 1 else None}


def bootstrap_mean_interval(values, *, seed=20261018, samples=2000):
    if not values:
        return None, None
    rng = random.Random(seed)
    draws = sorted(mean(rng.choices(values, k=len(values))) for _ in range(samples))
    return draws[max(0, math.ceil(.025 * samples) - 1)], draws[math.ceil(.975 * samples) - 1]


def run_metrics(evaluation):
    metrics = evaluation['metrics']
    jobs = evaluation['plan']['optimized']['jobs']
    count = metrics['order_count']
    return {**metrics, 'rejection_rate': metrics['rejected'] / count if count else None,
            'p95_wait_seconds': percentile95([j['start'] - j['created_at'] for j in jobs])}


def compare_pair(left, right):
    """Differences use left minus right; subset metrics do not replace service totals."""
    if (left['config_id'], left['seed'], left['input_fingerprint']) != (
            right['config_id'], right['seed'], right['input_fingerprint']):
        raise ValueError('Pair input mismatch')
    if left.get('release_fingerprint') != right.get('release_fingerprint'):
        raise ValueError('Pair release schedule mismatch')
    lm, rm = run_metrics(left['evaluation']), run_metrics(right['evaluation'])
    row = {'config_id': left['config_id'], 'seed': left['seed'],
           'left': left['strategy'], 'right': right['strategy'],
           'input_fingerprint': left['input_fingerprint']}
    if 'release_fingerprint' in left:
        row['release_fingerprint'] = left['release_fingerprint']
    for name in METRICS:
        row[name] = lm[name] - rm[name] if lm[name] is not None and rm[name] is not None else None
    lj = {j['id']: j for j in left['evaluation']['plan']['optimized']['jobs']}
    rj = {j['id']: j for j in right['evaluation']['plan']['optimized']['jobs']}
    common = sorted(lj.keys() & rj.keys())
    row['common_delivered'] = len(common)
    row['common_distance_delta_m'] = sum(lj[i]['distance_m'] - rj[i]['distance_m'] for i in common)
    for field, key in (('common_delivery_delta_seconds', 'delivered_at'), ('common_wait_delta_seconds', 'start')):
        row[field] = mean((lj[i][key] - lj[i]['created_at']) - (rj[i][key] - rj[i]['created_at'])
                          for i in common) if common else None
    row['left_only_delivered'] = len(lj.keys() - rj.keys())
    row['right_only_delivered'] = len(rj.keys() - lj.keys())
    return row


def aggregate(runs, strategies=('shortest', 'nearest')):
    grouped, pairs_by_input = defaultdict(list), defaultdict(dict)
    rows = []
    failures = []
    for run in runs:
        if run['status'] != 'SUCCEEDED':
            failures.append(run)
            continue
        key = run['config_id'], run['seed']
        if run['strategy'] in pairs_by_input[key]:
            raise ValueError('Duplicate run')
        pairs_by_input[key][run['strategy']] = run
        row = {'config_id': run['config_id'], 'seed': run['seed'], 'strategy': run['strategy'],
               'input_fingerprint': run['input_fingerprint'], **run_metrics(run['evaluation'])}
        if 'release_fingerprint' in run:
            row['release_fingerprint'] = run['release_fingerprint']
        rows.append(row)
        grouped[(run['config_id'], run['strategy'])].append(row)
    summaries = []
    for (config, strategy), values in sorted(grouped.items()):
        for metric in METRICS:
            summaries.append({'config_id': config, 'strategy': strategy, 'metric': metric,
                              **describe([v[metric] for v in values])})
    pairs = []
    incomplete = []
    for key, values in sorted(pairs_by_input.items()):
        if set(values) != set(strategies):
            incomplete.append({'config_id': key[0], 'seed': key[1]})
            continue
        for i, left in enumerate(strategies):
            for right in strategies[i + 1:]:
                pairs.append(compare_pair(values[left], values[right]))
    paired_groups = defaultdict(list)
    for pair in pairs:
        paired_groups[(pair['config_id'], pair['left'], pair['right'])].append(pair)
    paired_summaries = []
    for (config, left, right), values in sorted(paired_groups.items()):
        for metric in METRICS:
            present = [v[metric] for v in values if v[metric] is not None]
            low, high = bootstrap_mean_interval(present)
            signed = [v if metric in LOWER_BETTER else -v for v in present]
            paired_summaries.append({'config_id': config, 'left': left, 'right': right, 'metric': metric,
                                    **describe([v[metric] for v in values]), 'ci95_low': low, 'ci95_high': high,
                                    'left_better': sum(v < -1e-9 for v in signed),
                                    'equal': sum(abs(v) <= 1e-9 for v in signed),
                                    'left_worse': sum(v > 1e-9 for v in signed)})
    result = {'runs': rows, 'summary': summaries, 'pairs': pairs, 'paired_summary': paired_summaries,
              'failures': failures, 'incomplete_pairs': incomplete}
    if len(strategies) > 2:
        common_rows = []
        for (config, seed), values in sorted(pairs_by_input.items()):
            if set(values) != set(strategies):
                continue
            jobs = {method: {j['id']: j for j in values[method]['evaluation']['plan']['optimized']['jobs']}
                    for method in strategies}
            common = sorted(set.intersection(*(set(jobs[method]) for method in strategies)))
            row = {'config_id': config, 'seed': seed, 'input_fingerprint': values[strategies[0]]['input_fingerprint'],
                   'common_count': len(common), 'common_order_ids': ';'.join(common)}
            if 'release_fingerprint' in values[strategies[0]]:
                row['release_fingerprint'] = values[strategies[0]]['release_fingerprint']
            for method in strategies:
                row[f'{method}_distance_m'] = sum(jobs[method][i]['distance_m'] for i in common)
                for label, key in (('delivery', 'delivered_at'), ('wait', 'start')):
                    row[f'{method}_mean_{label}_seconds'] = mean(
                        jobs[method][i][key] - jobs[method][i]['created_at'] for i in common) if common else None
            common_rows.append(row)
        result['common_service'] = common_rows
    return result


def write_csv(path, rows):
    if not rows:
        path.write_text('', encoding='utf-8-sig')
        return
    with path.open('x', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def report_markdown(analysis, dataset, *, repeated=False, strategies=('shortest', 'nearest'), distance_tolerance=.05,
                    release_interval_seconds=None):
    def number(value, scale=1):
        return '—' if value is None else f'{value / scale:.2f}'

    lines = ['# 毕设配送仿真：策略批量比较', '',
             f"冻结输入 {len(dataset['inputs'])} 份；种子 {dataset['seeds']}；成功运行 {len(analysis['runs'])} 次，"
             f"失败 {len(analysis['failures'])} 次，存在单边成功的输入 {len(analysis['incomplete_pairs'])} 份。", '',
             ('所有订单在 t=0 到达；' if release_interval_seconds is None else
              f'订单按冻结时间表每 {release_interval_seconds:g} 仿真秒释放；每单时限从其自身释放时刻计算；')
             + '共享同一场景、顺序、载重、电量、时限和绕障模型，执行至全部受理任务返站。',
             '策略：' + '、'.join(strategies) + '。shortest 为完整往返距离优先；nearest 为站点至取货点直线距离优先。'
             + (f'distance_eta 为距离容差内优先早送达，ε={distance_tolerance:.3f}；不提供全局航程增幅上界。' if 'distance_eta' in strategies else '')
             + '全部为合成仿真，无真机控制。', '',
             '## 按种子汇总', '',
             '下表为每配置的种子均值；标准差、有效样本数和缺失数见 summary.csv。时间均以分钟计，航程以公里计。', '',
             '| 配置 | 策略 | 送达数 | 拒单率 | 往返 km | 平均等待 min | 平均送达 min | 单次运行 P95 送达的均值 min |',
             '|---|---|---:|---:|---:|---:|---:|---:|']
    lookup = {(r['config_id'], r['strategy'], r['metric']): r['mean'] for r in analysis['summary']}
    for config in dataset['configs']:
        for strategy in strategies:
            def value(metric):
                return lookup.get((config['id'], strategy, metric))
            rejection = value('rejection_rate')
            lines.append(f"| {config['id']} | {strategy} | {number(value('delivered'))} | "
                         f"{'—' if rejection is None else f'{rejection:.1%}'} | "
                         f"{number(value('planned_distance_m'), 1000)} | {number(value('average_wait_seconds'), 60)} | "
                         f"{number(value('average_delivery_seconds'), 60)} | {number(value('p95_delivery_seconds'), 60)} |")
    lines += ['', '## 成对差值与不确定性', '',
              '每行差值为左策略减右策略；送达数为正表示左策略服务更多，航程或时间为负表示该项更低。',
              '95% 区间按同种子的差值重采样，固定统计种子 20261018、2000 次 percentile bootstrap。'
              '小样本区间只描述本组合成输入的不确定性，不是效果保证或真实城市结论。', '',
              '| 配置与左−右策略 | 指标 | 有效配对数 | 平均差 | 95% 区间 | 左策略更好 / 持平 / 更差 |',
              '|---|---|---:|---:|---|---|']
    for row in analysis['paired_summary']:
        if row['metric'] not in ('delivered', 'planned_distance_m', 'average_wait_seconds'):
            continue
        lines.append(f"| {row['config_id']} · {row['left']} − {row['right']} | {row['metric']} | {row['n']} | {number(row['mean'])} | "
                     f"[{number(row['ci95_low'])}, {number(row['ci95_high'])}] | "
                     f"{row['left_better']} / {row['equal']} / {row['left_worse']} |")
    ab = [r for r in analysis['pairs'] if r['left'] == 'shortest' and r['right'] == 'nearest']
    differences = [r for r in ab if r['delivered'] != 0]
    tradeoffs = [r for r in ab if r['planned_distance_m'] < 0 and
                r['average_wait_seconds'] is not None and r['average_wait_seconds'] > 0]
    lines += ['', '## 结果解读边界', '',
              f'- 本批次 shortest/nearest 可用配对 {len(ab)} 份，其中 {len(differences)} 份送达数量不同。'
              '更低航程可能来自更少服务，不能单凭航程排名。',
              f'- shortest/nearest 配对中 {len(tradeoffs)} 份出现 shortest 总航程更低、平均等待更长；'
              '需结合服务集合解释，不能视为因果证明。',
              '- paired_differences.csv 同时保存共同送达订单的航程/时间差和各自独有送达数。'
              '这是诊断子集，不替代全量服务指标。',
              '- 三策略模式另保存 common_service.csv，使用三组共同送达交集，而非将两两子集混作同一组。',
              '- 时限在受理前检查，因此本模型无扰动时已受理准时率通常为 100%；不能用它证明策略收益。',
              '- 全拒单时航程为 0，时间和已受理准时率缺失；统计中保留该次服务结果，不把缺失时间填 0。',
              '- 详细拒单原因、候选、任务航线和相对时间见 runs/，运行异常单列，不伪装成拒单。',
              '- 独立返站、距离耗电、无限共享充电容量、固定高度层与二维障碍投影均为仿真假设；'
              '没有多机时空避碰、天气、真实订单或实飞验证。', '',
              '## 复现证据', '',
              '- inputs/dataset.json 记录矩阵、输入字节校验值和指纹；pools/ 保留同种子嵌套订单/障碍池。',
              '- 如采用分时到达，arrivals.json 单独冻结订单编号、释放时刻和时间表指纹；不同释放间隔不合并为同一输入。',
              '- manifest.json 记录实际源码快照、文件哈希、Git 状态、依赖和执行状态。',
              '- analysis.json、summary.csv、paired_summary.csv 可追溯到逐种子运行。',
              '- verifier 的逐运行重算结果另存 verification.json；本报告生成时不预设它已通过。',
              f"- 本批次{'启用' if repeated else '未启用'}执行时第二次逐运行确定性核对。", '']
    return '\n'.join(lines)
