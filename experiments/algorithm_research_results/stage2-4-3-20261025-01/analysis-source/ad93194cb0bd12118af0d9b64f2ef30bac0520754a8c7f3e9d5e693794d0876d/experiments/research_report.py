"""Deterministic Markdown rendering of measured research artifacts."""
from collections import Counter
import json

from experiments.algorithm_research import METRICS


def number(value, scale=1):
    return 'N/A' if value is None else f'{value / scale:.3f}'


def render_report(manifest, entries, analysis, observations, evidence, validation, provenance=None):
    primary = [r for r in analysis['rows'] if r['role'] == 'main']
    main_ids = {r['comparison_id'] for r in primary}
    main_observations = [o for o in observations if o['comparison_id'] in main_ids]
    counts = Counter(o['observation']['kind'] for o in main_observations)
    lookup = {(r['role'], r['family'], r['algorithm'], r['metric']): r for r in analysis['summary']}
    runtime = manifest['runtime_version']
    lines = ['# 阶段 2.4.3：配送算法性能研究与评价报告', '',
        '本报告由已保存的真实软件仿真结果自动生成；不新增策略，不给三种算法做跨场景总排名。', '',
        '## 1. 研究问题与代码检查', '',
        '- shortest：先筛选载重、电量、可规划航线与时限可行的候选，再依次最小化完整往返距离、预计送达时刻、稳定飞机 ID。',
        '- nearest：使用相同可行性筛选，依次最小化站点至取货点直线距离、预计送达时刻、稳定飞机 ID；不是当前空中位置的就近插单。',
        '- distance_eta：先找可行候选最短往返距离 d_min，保留 d ≤ (1+ε)d_min，再依次最小化预计送达时刻、往返距离、飞机 ID。默认 ε=0.05。',
        '- shortest 已经在距离相同时优先早送达，因此同站、同速的多个候选通常不会让第三策略产生差异。需要容差内较长路线具有更早 ETA 才可能改变选择。',
        '- 单步 5% 距离容差不是整批总航程的 5% 增幅保证，也不是全局最优保证。',
        '- 复用现有冻结场景/比较引擎、固定种子生成器、基础均值与样本标准差函数，并直接调用阶段 2.4.2 的 TypeScript 可比性与决策观察函数。旧研究脚本把受理 jobs 当送达交集的假设不适用于新故障结果，本轮按实际 DELIVERED 事件和失败终态提取交集，未修改旧脚本或核心策略。', '',
        '## 2. 运行环境与原始证据', '',
        f"- 研究协议：{manifest['research_version']}；运行内核：{runtime['engine']}；Python：{runtime['python']}。",
        f"- 后端/算法源码指纹：`{runtime['runtime_source_sha256']}`。研究程序、原生成器、针对性场景及 2.4.2 检查模块的实际 SHA-256 和源码副本见 manifest.json / source/。",
        '- 新实验位于 `experiments/algorithm_research_results/stage2-4-3-20261025-01/`；重新研究应使用新的输出路径，程序拒绝覆盖已有目录。',
        '- `research.sqlite3` 保存不可变场景、独立运行及历史轨迹；`raw-results.json` 保存每次原始比较，含订单候选、选择解释、完整航线/事件/故障和关联运行 ID。',
        '- `analysis.json` 保存逐次指标、配对差值、描述统计、排除记录及共同送达交集；`summary.csv`、`paired-summary.csv`、`fault-summary.csv` 可用 Pandas 读取，字段单位见下表。',
        '- `observations.json` 直接来自阶段 2.4.2 的可比性和策略观察函数；`decision-evidence.json` 逐单保留不同选择两侧的全部候选、policy、解释和任务航线。', '',
        f"- 统计与报告生成源码单独存档：`{(provenance or {}).get('analysis_version', '未记录')}`；见 analysis-provenance.json / analysis-source/。source/ 保留执行前版本；后续完善报告不会冒充原实验执行版本。", '',
        '## 3. 冻结协议、资源与样本数', '',
        f"- 预先声明种子：{manifest['seeds']}。",
        '- small：3 单；medium：16 单、每 20 仿真秒释放一单；complex：12 单、25 分钟送达时限、t=20 秒尝试对首单注入飞行故障。均沿用两站、四机、示例四个矩形障碍，起点 0、步长 5 秒、最大仿真时长 14400 秒。',
        '- 每个场景/种子都独立运行三种策略，订单顺序、释放计划、机队、环境和故障条件相同。complex 另运行相同输入但删除故障计划的配对对照。',
        '- 首个种子的三个主场景、无故障对照以及 ε=0.05 针对性案例各再运行一次；重复只用于一致性检查。针对性案例不加入随机场景统计。',
        f"- 预期上限 {manifest['expected_comparisons']} 组比较 / {manifest['expected_raw_runs']} 次运行；实际 {len(entries)} 组 / {sum(len(e['report']['result']) for e in entries)} 次。批次状态：{manifest['status']}。",
        f"- 主统计保留 {len(main_ids)} 个场景/种子配对、{len(primary)} 条策略观测；每个规模的实际独立输入数见下表。",
        f"- 确定性重复核对 {len(analysis['repeat_checks'])} 组比较（每组含三策略），全部一致：{all(x['equal'] for x in analysis['repeat_checks'])}。这些重复未增加任何统计样本量。",
        f"- 未通过可比性检查 {len(analysis['invalid'])} 组，未完整完成 {len(analysis['incomplete'])} 组，跨种子有效输入重复排除 {len(analysis['duplicate_inputs'])} 组。排除项含比较 ID 和原因，见 analysis.json。",
        f"- 执行预算：{manifest['max_wall_seconds']} 秒、{manifest['max_storage_mb']} MiB；每个比较前检查，执行阶段实测 {manifest['wall_seconds']:.2f} 秒。单组计算不中途强杀，存在最多一组的预算检查粒度；生成分析文件另需少量时间和存储。", '',
        '| 场景 | 保留种子数 | 不含种子标签的实际输入数 | 订单输入数 | 释放计划数 | 环境配置数 |',
        '| --- | ---: | ---: | ---: | ---: | ---: |']
    for v in analysis['variation']:
        lines.append(f"| {v['family']} | {len(v['retained_seeds'])} | {v['distinct_effective_inputs']} | {v['distinct_orders']} | {v['distinct_releases']} | {v['distinct_environment']} |")
    lines += ['', '种子改变订单取送坐标和重量；释放时间、站点、机队、障碍、故障规则由协议固定，不宣称它们随种子随机变化。去除 seed、显示名称及场景版本 UUID 后仍核验实际输入变化。相同输入换一个种子标签不算独立样本。不同规模沿用同一生成规则，存在订单前缀相关性，不能跨规模合并为更多独立样本。', '',
        '## 4. 指标定义与统计口径', '',
        '| 指标 | 分母、单位与范围 |', '| --- | --- |',
        '| 送达率 | 成功送达（含迟到）/全部冻结订单 |',
        '| 全单准时率 | 准时送达/全部冻结订单；另外保留准时送达/已受理订单 |',
        '| 拒单率、失败率 | 分别为拒单/全部订单、受理后失败/全部订单 |',
        '| 平均配送时间、P95 | 仅实际成功送达订单，从释放到送达的仿真时间，报告为分钟；P95 为单次运行的最近秩统计 |',
        '| 总飞行距离 | 已执行的模型水平航程，公里；不含取消/未来航段，不是计划总航程或真实三维航程 |',
        '| 完成时间 | 包含返站、应急处理的自然结束时刻，仿真分钟；未完成为 null，不填 0 |',
        '| 故障影响 | 相同种子/场景/策略下，有故障减无故障的配对差，另记录触发/跳过的实际事件 |',
        '| 标准差 | 跨不同有效种子输入的样本标准差（n−1）；n<2 为 N/A |', '',
        '先得到每个种子的单次运行指标，再对种子等权计算均值、最小值、最大值、样本标准差。平均 P95 是各次 P95 的均值，不是混合所有订单后重新算的总体 P95。比率的跨种子均值不是把所有规模混合后的总体率。零分母、缺失或无成功订单均保留 null/N/A；每项统计明确 n 和缺失数。',
        '配对差方向为左策略减右策略，率的差为百分点、时间为分钟、距离为公里。只有同一场景与种子且实际输入/版本相同才能配对。不计算显著性检验、置信区间或 Bootstrap；十个合成输入只支持描述性结论。Wh 能耗不支持。', '',
        '## 5. 主实验核心均值', '',
        '| 场景 | 策略 | 送达率 % | 全单准时率 % | 拒单率 % | 失败率 % | 平均送达 min | P95 min | 航程 km | 完成 min |',
        '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    core = ['delivery_rate_all', 'on_time_rate_all', 'rejection_rate_all', 'failure_rate_all', 'average_delivery_seconds',
            'p95_delivery_seconds', 'executed_horizontal_distance_m', 'simulation_end_time_seconds']
    for family in ('small', 'medium', 'complex'):
        for method in ('shortest', 'nearest', 'distance_eta'):
            values = [number(lookup.get(('main', family, method, k), {}).get('mean'), METRICS[k][2]) for k in core]
            lines.append('| ' + ' | '.join([family, method, *values]) + ' |')
    lines += ['', '以下为逐规模、逐策略的完整描述统计；n 为实际有效种子数，不含确定性重复。', '',
              '| 场景 | 策略 | 指标（单位） | n | 缺失 | 均值 | 最小 | 最大 | 样本 SD |',
              '| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for s in analysis['summary']:
        if s['role'] != 'main': continue
        label, unit, scale = METRICS[s['metric']]
        lines.append('| ' + ' | '.join([s['family'], s['algorithm'], f'{label} ({unit})', str(s['n']), str(s['missing']),
            *[number(s[k], scale) for k in ('mean', 'min', 'max', 'sd')]]) + ' |')
    lines += ['', '## 6. 同种子配对差值', '',
              '| 场景 | 左 − 右 | 指标（单位） | n | 缺失 | 平均差 | 最小差 | 最大差 | 差值 SD |',
              '| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for s in analysis['paired_summary']:
        if s['metric'] not in core: continue
        label, unit, scale = METRICS[s['metric']]
        lines.append('| ' + ' | '.join([s['family'], f"{s['left']} − {s['right']}", f'{label} ({unit})', str(s['n']), str(s['missing']),
            *[number(s[k], scale) for k in ('mean', 'min', 'max', 'sd')]]) + ' |')
    lines += ['', '### 本批输入中的具体取舍', '']
    for family in ('small', 'medium', 'complex'):
        stats = {s['metric']: s for s in analysis['paired_summary'] if s['family'] == family
                 and s['left'] == 'shortest' and s['right'] == 'distance_eta'}
        if stats:
            def eta_delta(key):
                value = stats[key]['mean']
                return number(-value if value is not None else None, METRICS[key][2])
            lines.append(f"- {family}：distance_eta 相对 shortest 的配对平均差为：送达率 {eta_delta('delivery_rate_all')} 个百分点，成功订单平均送达时间 {eta_delta('average_delivery_seconds')} 分钟，已执行航程 {eta_delta('executed_horizontal_distance_m')} 公里。应结合上表范围和 SD 解读，不能认定所有种子均改善。")
    lines += ['', '中规模三策略的送达数量也应先核对；复杂场景的均值只对幸存送达订单定义。若少送货而时间或航程下降，这不是自动的性能提升。所有数值只描述本批输入，不给算法做普遍优劣结论。']
    lines += ['', '### 有故障与无故障对照', '',
              '| 策略 | 指标（单位） | n | 有故障 − 无故障均值 | 最小差 | 最大差 | SD |',
              '| --- | --- | ---: | ---: | ---: | ---: | ---: |']
    for s in analysis['fault_summary']:
        if s['metric'] not in ('delivery_rate_all', 'failure_rate_all', 'executed_horizontal_distance_m', 'simulation_end_time_seconds'): continue
        label, unit, scale = METRICS[s['metric']]
        lines.append('| ' + ' | '.join([s['algorithm'], f'{label} ({unit})', str(s['n']),
            *[number(s[k], scale) for k in ('mean', 'min', 'max', 'sd')]]) + ' |')
    lines += ['', f"未匹配的故障对照：{len(analysis['unmatched_fault_controls'])}。同一故障计划可能因算法时序不同而跳过；这是真实条件结果，不强求相同故障后果。少送货导致的航程下降不能解释为效率提高。", '',
              '## 7. 两种距离策略为何相同或不同', '',
              f'主实验复用 2.4.2 检查器的分类：`{dict(sorted(counts.items()))}`。完整单次分类与比较 ID 见 observations.json。',
              f"主实验在 shortest 的实际决策历史中，存在容差内更早 ETA 候选的订单检查点共 {sum(len(e['shortest_history_tolerance_opportunities']) for e in evidence if e['comparison_id'] in main_ids)} 个。该核查使用当时真实候选，不重新派单；两策略一旦分岔，后续候选队列也可能变化，不能把这些检查点当独立统计样本。",
              '同速、同站的候选具有相同路线；shortest 的距离相同决胜规则已采用 ETA。只有存在距离在容差内、但 ETA 更早的不同选择，distance_eta 才会改变决策。对具体原因应查看保存的候选，而非仅凭最终均值推断。', '',
              '| 主实验场景 | 种子 | 选择或时序/路线不同的订单数 | 比较 ID |',
              '| --- | ---: | ---: | --- |']
    changed_main = [e for e in evidence if e['comparison_id'] in main_ids and e['changed_order_count']]
    for e in changed_main:
        lines.append(f"| {e['family']} | {e['seed']} | {e['changed_order_count']} | `{e['comparison_id']}` |")
    if not changed_main:
        lines.append('| 本批未观察到 | — | 0 | — |')
    opportunity_case = next((e for e in changed_main if e['shortest_history_tolerance_opportunities']), None)
    if opportunity_case:
        point = opportunity_case['shortest_history_tolerance_opportunities'][0]
        chosen = point['shortest_choice']
        other = min(point['earlier_eta_candidates'], key=lambda c: (c['delivered_at'], c['distance_m'], c['drone_id']))
        lines += ['', f"实际候选例：{opportunity_case['family']} / seed={opportunity_case['seed']} / `{point['order_id']}`，比较 `{opportunity_case['comparison_id']}`。shortest 当时选择 `{chosen['drone_id']}`：往返 {number(chosen['distance_m'])}m、等待 {number(chosen['wait_seconds'])}s、预计送达时刻 {number(chosen['delivered_at'])}s。容差内候选 `{other['drone_id']}`：往返 {number(other['distance_m'])}m、等待 {number(other['wait_seconds'])}s、预计送达时刻 {number(other['delivered_at'])}s，距离上限为 {number(point['distance_limit_m'])}m。",
                  '这说明普通同速机队也可能因站点方向和任务队列出现差异，不需要修改策略或强制引入异速飞机。不同选择之后的任务队列可能继续分岔；不同订单数不是独立样本数。']
    lines += ['',
              '### 预先指定的合法针对性案例', '',
              '复用仓库既有 `docs/distance_eta_tradeoff.json`：西站 −1000m 的 D1 速度 7m/s，东站 1050m 的 D2 速度 14m/s；取货 −500m、送货 500m，重量 1kg、时限 60 分钟、无障碍。只改变冻结场景中的合法机队参数，未修改算法。另以 ε=3% 作阈值对照。', '',
              '| 配置 | 策略 | 选中飞机 | 送达 min | 航程 km | 比较 ID |',
              '| --- | --- | --- | ---: | ---: | --- |']
    for e in entries:
        if e['role'] != 'target' or e['repetition']: continue
        c = e['report']
        for r in c['result']:
            lines.append(f"| {e['family']} | {r['algorithm']} | {r['orders'][0].get('drone_id', '未派出')} | {number(r['metrics']['average_delivery_seconds'], 60)} | {number(r['metrics']['executed_horizontal_distance_m'], 1000)} | `{c['id']}` |")
    for item in evidence:
        if item['role'] != 'target' or item['repetition'] or not item['changed_orders']: continue
        order = item['changed_orders'][0]['distance_eta']['order']
        lines += ['', f"比较 `{item['comparison_id']}`，订单 `{order['id']}` 的 distance_eta 候选：", '',
                  '| 飞机 | 可行 | 往返 m | 预计送达 s | 等待 s | 容差内 |', '| --- | --- | ---: | ---: | ---: | --- |']
        for candidate in order['candidates']:
            lines.append('| ' + ' | '.join([candidate['drone_id'], str(candidate['eligible']), number(candidate.get('distance_m')),
                number(candidate.get('delivered_at')), number(candidate.get('wait_seconds')), str(candidate.get('within_distance_limit'))]) + ' |')
        policy = order.get('policy', {})
        lines.append(f"最短可行航程 {number(policy.get('minimum_distance_m'))}m，上限 {number(policy.get('distance_limit_m'))}m；完整解释、候选与路线保存在 decision-evidence.json 对应比较中。")
    lines += ['', '该针对性案例用于说明触发机制，不是随机抽样，不能加入总体均值或宣称现实机队必然受益。若两策略在某批随机场景无差异，只能说这批输入没有观察到不同决策。', '',
              '## 8. 典型成功、失败与选择偏差', '']
    successful = next((r for r in primary if r['metrics']['delivery_rate_all'] == 1), None)
    failure = next((e for e in entries if e['role'] == 'main' and e['family'] == 'complex' and any(r['metrics']['failed_count'] for r in e['report']['result'])), None)
    if successful:
        lines.append(f"成功案例：{successful['family']} / seed={successful['seed']} / {successful['algorithm']}，送达率 100%；比较 `{successful['comparison_id']}`，运行 `{successful['associated_run_id']}`。")
    if failure:
        c = failure['report']
        r = next(x for x in c['result'] if x['metrics']['failed_count'])
        faults = [f for f in r['faults'] if f['status'] == 'TRIGGERED']
        failed = [o for o in r['orders'] if o.get('outcome') == 'FAILED']
        rejected = [o for o in r['orders'] if not o['accepted']]
        lines += ['', f"失败案例：complex / seed={c['seed']} / {r['algorithm']}，比较 `{c['id']}`，运行 `{r['associated_run_id']}`。",
                  f"实际触发故障 {[f['id'] for f in faults]}；失败订单 {[o['id'] for o in failed]}；拒单 {[o['id'] for o in rejected]}。故障引起的排队任务取消不算成功送达；模拟应急结束不是已返站。"]
        if rejected: lines.append(f"拒单例 `{rejected[0]['id']}`：{rejected[0]['explanation']}")
    bias_cases = []
    for pair in analysis['pairs']:
        if pair['deltas']['delivery_rate_all'] and pair['deltas']['average_delivery_seconds'] is not None and pair['deltas']['delivery_rate_all'] * pair['deltas']['average_delivery_seconds'] > 0:
            bias_cases.append(pair)
    if bias_cases:
        p = bias_cases[0]
        lines += ['', f"选择偏差例：比较 `{p['comparison_id']}`，{p['left']}−{p['right']} 的送达率差为 {number(p['deltas']['delivery_rate_all'], .01)} 个百分点，条件平均送达时间差为 {number(p['deltas']['average_delivery_seconds'], 60)} 分钟。少送达的一侧即使平均时间较短，也不能判为更优。",
                  f"共同实际送达 {len(p['common_delivered_ids'])} 单，交集平均送达时间差为 {number(p['common_delivery_delta_seconds'], 60)} 分钟；两侧独有送达 ID 和完整交集在 analysis.json。"]
    lines += ['', '## 9. 结论的证据范围与后续建议', '',
              '- 只在同一规模和冻结输入下比较配对差值；不对小、中、复杂场景的原始总航程做混合排名。各算法的服务数量、时间与航程取舍应同时读取表格。',
              '- 上述合法反例及阈值对照说明两种距离策略并非实现成同一策略；本轮没有据此修改核心代码。如果后续发现候选记录与规则不一致，应先独立登记缺陷，再另轮修复。',
              '- 合成场景只有固定两站、四机和四个矩形障碍；订单空间分布由同一生成器给出。不同种子是伪随机输入重复，不代表真实全国城市、天气、建筑或独立业务日。',
              '- 送达时间仅对成功订单定义；共同送达交集也仍是条件子集，不能消除所有选择偏差。无成功订单时不产生均值/P95 观测。',
              '- 运行模型是独立往返、固定高度层和距离耗电；故障均为软件模拟，不等于真实飞行安全或多机时空避碰能力。Wh 能耗不可计算。',
              '- 下一步建议保持本轮冻结基线，优先独立研究异速机队、站点位置与充电排队；再引入有来源的订单分布校准。预先声明协议、配对种子和资源预算后再运行，避免反复挑选有利案例。', '',
              '## 10. 全量证据索引', '',
              '| 角色 | 场景 | 种子 | 重复序号 | 比较 ID | 场景指纹 |',
              '| --- | --- | ---: | ---: | --- | --- |']
    for e in entries:
        c = e['report']
        lines.append(f"| {e['role']} | {e['family']} | {c['seed']} | {e['repetition']} | `{c['id']}` | `{c['scenario_fingerprint']}` |")
    lines += ['', '每份比较 result[] 的 associated_run_id 定位 SQLite 的独立原始运行；均值和每个配对差均可追溯至 analysis.json 的 rows/pairs/fault_pairs。', '',
              '## 11. 修改文件、测试与复现', '',
              '- 新增 `experiments/algorithm_research.py`、`run_algorithm_research.py`、`research_report.py`、`verify_algorithm_research.py`、`check_research_decisions.mjs` 和 `backend/tests/test_algorithm_research.py`。',
              '- 未修改调度器、运行状态机、地图、前端 UI、现有数据库或环境文件；8001 服务不操作。', '',
              '```powershell', r"$env:PYTHONPATH='E:\mozi;E:\mozi\backend'",
              'backend/.venv/Scripts/python.exe -m experiments.run_algorithm_research `',
              '  --output experiments/algorithm_research_results/新目录 --seeds 42 43 44 45 46 47 48 49 50 51',
              '# 只重建已保存数据的统计和报告，不运行算法，不写数据库：',
              'backend/.venv/Scripts/python.exe -m experiments.run_algorithm_research `',
              '  --output experiments/algorithm_research_results/stage2-4-3-20261025-01 --render-only',
              'npm --prefix frontend run build', 'npm --prefix frontend run lint', 'npm --prefix frontend test',
              'backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q', '```', '',
              '实际质量验证结果（缺少记录时不预填通过）：', '', '```json', json.dumps(validation, ensure_ascii=False, indent=2), '```', '',
              '未解决边界：未使用真实业务数据、没有显著性/因果外推结论；未新增研究批次的 UI 来源入口或重新验收三维页面。运行上限按组检查，不能声称严格的每毫秒/每字节中断限额。', '']
    return '\n'.join(lines)
