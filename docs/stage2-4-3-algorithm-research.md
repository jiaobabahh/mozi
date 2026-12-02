# 阶段 2.4.3：配送算法性能研究与评价报告

本报告由已保存的真实软件仿真结果自动生成；不新增策略，不给三种算法做跨场景总排名。

## 1. 研究问题与代码检查

- shortest：先筛选载重、电量、可规划航线与时限可行的候选，再依次最小化完整往返距离、预计送达时刻、稳定飞机 ID。
- nearest：使用相同可行性筛选，依次最小化站点至取货点直线距离、预计送达时刻、稳定飞机 ID；不是当前空中位置的就近插单。
- distance_eta：先找可行候选最短往返距离 d_min，保留 d ≤ (1+ε)d_min，再依次最小化预计送达时刻、往返距离、飞机 ID。默认 ε=0.05。
- shortest 已经在距离相同时优先早送达，因此同站、同速的多个候选通常不会让第三策略产生差异。需要容差内较长路线具有更早 ETA 才可能改变选择。
- 单步 5% 距离容差不是整批总航程的 5% 增幅保证，也不是全局最优保证。
- 复用现有冻结场景/比较引擎、固定种子生成器、基础均值与样本标准差函数，并直接调用阶段 2.4.2 的 TypeScript 可比性与决策观察函数。旧研究脚本把受理 jobs 当送达交集的假设不适用于新故障结果，本轮按实际 DELIVERED 事件和失败终态提取交集，未修改旧脚本或核心策略。

## 2. 运行环境与原始证据

- 研究协议：algorithm-research-v1；运行内核：delivery-benchmark-v1；Python：3.11.9。
- 后端/算法源码指纹：`f0cd30e5e47d27e1622cd6e10afeba4ae67267e41b78b1317009cbbcf3acb86a`。研究程序、原生成器、针对性场景及 2.4.2 检查模块的实际 SHA-256 和源码副本见 manifest.json / source/。
- 新实验位于 `experiments/algorithm_research_results/stage2-4-3-20261025-01/`；重新研究应使用新的输出路径，程序拒绝覆盖已有目录。
- `research.sqlite3` 保存不可变场景、独立运行及历史轨迹；`raw-results.json` 保存每次原始比较，含订单候选、选择解释、完整航线/事件/故障和关联运行 ID。
- `analysis.json` 保存逐次指标、配对差值、描述统计、排除记录及共同送达交集；`summary.csv`、`paired-summary.csv`、`fault-summary.csv` 可用 Pandas 读取，字段单位见下表。
- `observations.json` 直接来自阶段 2.4.2 的可比性和策略观察函数；`decision-evidence.json` 逐单保留不同选择两侧的全部候选、policy、解释和任务航线。

- 统计与报告生成源码单独存档：`ad93194cb0bd12118af0d9b64f2ef30bac0520754a8c7f3e9d5e693794d0876d`；见 analysis-provenance.json / analysis-source/。source/ 保留执行前版本；后续完善报告不会冒充原实验执行版本。

## 3. 冻结协议、资源与样本数

- 预先声明种子：[42, 43, 44, 45, 46, 47, 48, 49, 50, 51]。
- small：3 单；medium：16 单、每 20 仿真秒释放一单；complex：12 单、25 分钟送达时限、t=20 秒尝试对首单注入飞行故障。均沿用两站、四机、示例四个矩形障碍，起点 0、步长 5 秒、最大仿真时长 14400 秒。
- 每个场景/种子都独立运行三种策略，订单顺序、释放计划、机队、环境和故障条件相同。complex 另运行相同输入但删除故障计划的配对对照。
- 首个种子的三个主场景、无故障对照以及 ε=0.05 针对性案例各再运行一次；重复只用于一致性检查。针对性案例不加入随机场景统计。
- 预期上限 47 组比较 / 141 次运行；实际 47 组 / 141 次。批次状态：FINISHED。
- 主统计保留 30 个场景/种子配对、90 条策略观测；每个规模的实际独立输入数见下表。
- 确定性重复核对 5 组比较（每组含三策略），全部一致：True。这些重复未增加任何统计样本量。
- 未通过可比性检查 0 组，未完整完成 0 组，跨种子有效输入重复排除 0 组。排除项含比较 ID 和原因，见 analysis.json。
- 执行预算：600 秒、384 MiB；每个比较前检查，执行阶段实测 158.52 秒。单组计算不中途强杀，存在最多一组的预算检查粒度；生成分析文件另需少量时间和存储。

| 场景 | 保留种子数 | 不含种子标签的实际输入数 | 订单输入数 | 释放计划数 | 环境配置数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| complex | 10 | 10 | 10 | 1 | 1 |
| medium | 10 | 10 | 10 | 1 | 1 |
| small | 10 | 10 | 10 | 1 | 1 |

种子改变订单取送坐标和重量；释放时间、站点、机队、障碍、故障规则由协议固定，不宣称它们随种子随机变化。去除 seed、显示名称及场景版本 UUID 后仍核验实际输入变化。相同输入换一个种子标签不算独立样本。不同规模沿用同一生成规则，存在订单前缀相关性，不能跨规模合并为更多独立样本。

## 4. 指标定义与统计口径

| 指标 | 分母、单位与范围 |
| --- | --- |
| 送达率 | 成功送达（含迟到）/全部冻结订单 |
| 全单准时率 | 准时送达/全部冻结订单；另外保留准时送达/已受理订单 |
| 拒单率、失败率 | 分别为拒单/全部订单、受理后失败/全部订单 |
| 平均配送时间、P95 | 仅实际成功送达订单，从释放到送达的仿真时间，报告为分钟；P95 为单次运行的最近秩统计 |
| 总飞行距离 | 已执行的模型水平航程，公里；不含取消/未来航段，不是计划总航程或真实三维航程 |
| 完成时间 | 包含返站、应急处理的自然结束时刻，仿真分钟；未完成为 null，不填 0 |
| 故障影响 | 相同种子/场景/策略下，有故障减无故障的配对差，另记录触发/跳过的实际事件 |
| 标准差 | 跨不同有效种子输入的样本标准差（n−1）；n<2 为 N/A |

先得到每个种子的单次运行指标，再对种子等权计算均值、最小值、最大值、样本标准差。平均 P95 是各次 P95 的均值，不是混合所有订单后重新算的总体 P95。比率的跨种子均值不是把所有规模混合后的总体率。零分母、缺失或无成功订单均保留 null/N/A；每项统计明确 n 和缺失数。
配对差方向为左策略减右策略，率的差为百分点、时间为分钟、距离为公里。只有同一场景与种子且实际输入/版本相同才能配对。不计算显著性检验、置信区间或 Bootstrap；十个合成输入只支持描述性结论。Wh 能耗不支持。

## 5. 主实验核心均值

| 场景 | 策略 | 送达率 % | 全单准时率 % | 拒单率 % | 失败率 % | 平均送达 min | P95 min | 航程 km | 完成 min |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| small | shortest | 100.000 | 100.000 | 0.000 | 0.000 | 10.327 | 15.829 | 28.314 | 19.758 |
| small | nearest | 100.000 | 100.000 | 0.000 | 0.000 | 8.420 | 11.484 | 29.648 | 17.986 |
| small | distance_eta | 100.000 | 100.000 | 0.000 | 0.000 | 10.168 | 15.352 | 28.370 | 19.825 |
| medium | shortest | 100.000 | 100.000 | 0.000 | 0.000 | 27.290 | 54.036 | 163.338 | 62.671 |
| medium | nearest | 99.375 | 99.375 | 0.625 | 0.000 | 27.052 | 52.248 | 170.703 | 62.566 |
| medium | distance_eta | 100.000 | 100.000 | 0.000 | 0.000 | 27.068 | 52.072 | 163.073 | 60.026 |
| complex | shortest | 45.000 | 45.000 | 35.833 | 19.167 | 15.430 | 23.779 | 58.554 | 28.995 |
| complex | nearest | 43.333 | 43.333 | 37.500 | 19.167 | 14.214 | 23.022 | 56.747 | 28.629 |
| complex | distance_eta | 44.167 | 44.167 | 36.667 | 19.167 | 15.298 | 23.779 | 57.755 | 28.507 |

以下为逐规模、逐策略的完整描述统计；n 为实际有效种子数，不含确定性重复。

| 场景 | 策略 | 指标（单位） | n | 缺失 | 均值 | 最小 | 最大 | 样本 SD |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| complex | distance_eta | 全部订单数量 (单) | 10 | 0 | 12.000 | 12.000 | 12.000 | 0.000 |
| complex | distance_eta | 受理数量 (单) | 10 | 0 | 7.600 | 6.000 | 9.000 | 1.174 |
| complex | distance_eta | 送达数量 (单) | 10 | 0 | 5.300 | 4.000 | 7.000 | 1.059 |
| complex | distance_eta | 拒单数量 (单) | 10 | 0 | 4.400 | 3.000 | 6.000 | 1.174 |
| complex | distance_eta | 准时送达数量 (单) | 10 | 0 | 5.300 | 4.000 | 7.000 | 1.059 |
| complex | distance_eta | 送达率（全部订单） (%) | 10 | 0 | 44.167 | 33.333 | 58.333 | 8.828 |
| complex | distance_eta | 准时率（全部订单） (%) | 10 | 0 | 44.167 | 33.333 | 58.333 | 8.828 |
| complex | distance_eta | 准时率（受理订单） (%) | 10 | 0 | 69.444 | 57.143 | 77.778 | 5.974 |
| complex | distance_eta | 拒单率（全部订单） (%) | 10 | 0 | 36.667 | 25.000 | 50.000 | 9.782 |
| complex | distance_eta | 失败率（全部订单） (%) | 10 | 0 | 19.167 | 16.667 | 25.000 | 4.025 |
| complex | distance_eta | 平均成功送达时长 (min) | 10 | 0 | 15.298 | 11.996 | 17.124 | 1.495 |
| complex | distance_eta | 单次 P95 送达时长 (min) | 10 | 0 | 23.779 | 20.547 | 24.956 | 1.296 |
| complex | distance_eta | 已执行水平航程 (km) | 10 | 0 | 57.755 | 53.925 | 64.166 | 3.243 |
| complex | distance_eta | 自然结束时刻 (min) | 10 | 0 | 28.507 | 25.706 | 31.488 | 2.430 |
| complex | distance_eta | 实际故障事件 (次) | 10 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| complex | distance_eta | 失败数量 (单) | 10 | 0 | 2.300 | 2.000 | 3.000 | 0.483 |
| complex | nearest | 全部订单数量 (单) | 10 | 0 | 12.000 | 12.000 | 12.000 | 0.000 |
| complex | nearest | 受理数量 (单) | 10 | 0 | 7.500 | 6.000 | 9.000 | 0.972 |
| complex | nearest | 送达数量 (单) | 10 | 0 | 5.200 | 4.000 | 7.000 | 0.919 |
| complex | nearest | 拒单数量 (单) | 10 | 0 | 4.500 | 3.000 | 6.000 | 0.972 |
| complex | nearest | 准时送达数量 (单) | 10 | 0 | 5.200 | 4.000 | 7.000 | 0.919 |
| complex | nearest | 送达率（全部订单） (%) | 10 | 0 | 43.333 | 33.333 | 58.333 | 7.658 |
| complex | nearest | 准时率（全部订单） (%) | 10 | 0 | 43.333 | 33.333 | 58.333 | 7.658 |
| complex | nearest | 准时率（受理订单） (%) | 10 | 0 | 69.147 | 57.143 | 77.778 | 6.057 |
| complex | nearest | 拒单率（全部订单） (%) | 10 | 0 | 37.500 | 25.000 | 50.000 | 8.099 |
| complex | nearest | 失败率（全部订单） (%) | 10 | 0 | 19.167 | 16.667 | 25.000 | 4.025 |
| complex | nearest | 平均成功送达时长 (min) | 10 | 0 | 14.214 | 11.996 | 16.687 | 1.284 |
| complex | nearest | 单次 P95 送达时长 (min) | 10 | 0 | 23.022 | 20.477 | 24.388 | 1.383 |
| complex | nearest | 已执行水平航程 (km) | 10 | 0 | 56.747 | 52.060 | 64.166 | 4.140 |
| complex | nearest | 自然结束时刻 (min) | 10 | 0 | 28.629 | 23.279 | 31.936 | 2.728 |
| complex | nearest | 实际故障事件 (次) | 10 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| complex | nearest | 失败数量 (单) | 10 | 0 | 2.300 | 2.000 | 3.000 | 0.483 |
| complex | shortest | 全部订单数量 (单) | 10 | 0 | 12.000 | 12.000 | 12.000 | 0.000 |
| complex | shortest | 受理数量 (单) | 10 | 0 | 7.700 | 6.000 | 9.000 | 1.160 |
| complex | shortest | 送达数量 (单) | 10 | 0 | 5.400 | 4.000 | 7.000 | 0.966 |
| complex | shortest | 拒单数量 (单) | 10 | 0 | 4.300 | 3.000 | 6.000 | 1.160 |
| complex | shortest | 准时送达数量 (单) | 10 | 0 | 5.400 | 4.000 | 7.000 | 0.966 |
| complex | shortest | 送达率（全部订单） (%) | 10 | 0 | 45.000 | 33.333 | 58.333 | 8.051 |
| complex | shortest | 准时率（全部订单） (%) | 10 | 0 | 45.000 | 33.333 | 58.333 | 8.051 |
| complex | shortest | 准时率（受理订单） (%) | 10 | 0 | 69.980 | 62.500 | 77.778 | 4.891 |
| complex | shortest | 拒单率（全部订单） (%) | 10 | 0 | 35.833 | 25.000 | 50.000 | 9.663 |
| complex | shortest | 失败率（全部订单） (%) | 10 | 0 | 19.167 | 16.667 | 25.000 | 4.025 |
| complex | shortest | 平均成功送达时长 (min) | 10 | 0 | 15.430 | 11.996 | 17.124 | 1.561 |
| complex | shortest | 单次 P95 送达时长 (min) | 10 | 0 | 23.779 | 20.547 | 24.956 | 1.296 |
| complex | shortest | 已执行水平航程 (km) | 10 | 0 | 58.554 | 55.003 | 64.166 | 3.178 |
| complex | shortest | 自然结束时刻 (min) | 10 | 0 | 28.995 | 25.831 | 31.488 | 2.292 |
| complex | shortest | 实际故障事件 (次) | 10 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| complex | shortest | 失败数量 (单) | 10 | 0 | 2.300 | 2.000 | 3.000 | 0.483 |
| medium | distance_eta | 全部订单数量 (单) | 10 | 0 | 16.000 | 16.000 | 16.000 | 0.000 |
| medium | distance_eta | 受理数量 (单) | 10 | 0 | 16.000 | 16.000 | 16.000 | 0.000 |
| medium | distance_eta | 送达数量 (单) | 10 | 0 | 16.000 | 16.000 | 16.000 | 0.000 |
| medium | distance_eta | 拒单数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | distance_eta | 准时送达数量 (单) | 10 | 0 | 16.000 | 16.000 | 16.000 | 0.000 |
| medium | distance_eta | 送达率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| medium | distance_eta | 准时率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| medium | distance_eta | 准时率（受理订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| medium | distance_eta | 拒单率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | distance_eta | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | distance_eta | 平均成功送达时长 (min) | 10 | 0 | 27.068 | 23.747 | 32.001 | 2.419 |
| medium | distance_eta | 单次 P95 送达时长 (min) | 10 | 0 | 52.072 | 47.915 | 56.426 | 2.621 |
| medium | distance_eta | 已执行水平航程 (km) | 10 | 0 | 163.073 | 146.440 | 182.456 | 12.829 |
| medium | distance_eta | 自然结束时刻 (min) | 10 | 0 | 60.026 | 54.473 | 63.312 | 3.020 |
| medium | distance_eta | 实际故障事件 (次) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | distance_eta | 失败数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | nearest | 全部订单数量 (单) | 10 | 0 | 16.000 | 16.000 | 16.000 | 0.000 |
| medium | nearest | 受理数量 (单) | 10 | 0 | 15.900 | 15.000 | 16.000 | 0.316 |
| medium | nearest | 送达数量 (单) | 10 | 0 | 15.900 | 15.000 | 16.000 | 0.316 |
| medium | nearest | 拒单数量 (单) | 10 | 0 | 0.100 | 0.000 | 1.000 | 0.316 |
| medium | nearest | 准时送达数量 (单) | 10 | 0 | 15.900 | 15.000 | 16.000 | 0.316 |
| medium | nearest | 送达率（全部订单） (%) | 10 | 0 | 99.375 | 93.750 | 100.000 | 1.976 |
| medium | nearest | 准时率（全部订单） (%) | 10 | 0 | 99.375 | 93.750 | 100.000 | 1.976 |
| medium | nearest | 准时率（受理订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| medium | nearest | 拒单率（全部订单） (%) | 10 | 0 | 0.625 | 0.000 | 6.250 | 1.976 |
| medium | nearest | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | nearest | 平均成功送达时长 (min) | 10 | 0 | 27.052 | 23.221 | 32.228 | 2.912 |
| medium | nearest | 单次 P95 送达时长 (min) | 10 | 0 | 52.248 | 46.580 | 59.634 | 4.211 |
| medium | nearest | 已执行水平航程 (km) | 10 | 0 | 170.703 | 149.941 | 193.349 | 14.815 |
| medium | nearest | 自然结束时刻 (min) | 10 | 0 | 62.566 | 54.597 | 72.280 | 6.500 |
| medium | nearest | 实际故障事件 (次) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | nearest | 失败数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest | 全部订单数量 (单) | 10 | 0 | 16.000 | 16.000 | 16.000 | 0.000 |
| medium | shortest | 受理数量 (单) | 10 | 0 | 16.000 | 16.000 | 16.000 | 0.000 |
| medium | shortest | 送达数量 (单) | 10 | 0 | 16.000 | 16.000 | 16.000 | 0.000 |
| medium | shortest | 拒单数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest | 准时送达数量 (单) | 10 | 0 | 16.000 | 16.000 | 16.000 | 0.000 |
| medium | shortest | 送达率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| medium | shortest | 准时率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| medium | shortest | 准时率（受理订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| medium | shortest | 拒单率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest | 平均成功送达时长 (min) | 10 | 0 | 27.290 | 23.747 | 32.001 | 2.504 |
| medium | shortest | 单次 P95 送达时长 (min) | 10 | 0 | 54.036 | 47.915 | 59.822 | 3.970 |
| medium | shortest | 已执行水平航程 (km) | 10 | 0 | 163.338 | 146.440 | 182.456 | 13.082 |
| medium | shortest | 自然结束时刻 (min) | 10 | 0 | 62.671 | 57.281 | 70.958 | 4.823 |
| medium | shortest | 实际故障事件 (次) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest | 失败数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | distance_eta | 全部订单数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | distance_eta | 受理数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | distance_eta | 送达数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | distance_eta | 拒单数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | distance_eta | 准时送达数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | distance_eta | 送达率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| small | distance_eta | 准时率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| small | distance_eta | 准时率（受理订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| small | distance_eta | 拒单率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | distance_eta | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | distance_eta | 平均成功送达时长 (min) | 10 | 0 | 10.168 | 6.016 | 15.885 | 3.830 |
| small | distance_eta | 单次 P95 送达时长 (min) | 10 | 0 | 15.352 | 6.840 | 28.544 | 7.438 |
| small | distance_eta | 已执行水平航程 (km) | 10 | 0 | 28.370 | 12.348 | 38.128 | 8.476 |
| small | distance_eta | 自然结束时刻 (min) | 10 | 0 | 19.825 | 11.369 | 30.058 | 6.493 |
| small | distance_eta | 实际故障事件 (次) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | distance_eta | 失败数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | nearest | 全部订单数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | nearest | 受理数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | nearest | 送达数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | nearest | 拒单数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | nearest | 准时送达数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | nearest | 送达率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| small | nearest | 准时率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| small | nearest | 准时率（受理订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| small | nearest | 拒单率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | nearest | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | nearest | 平均成功送达时长 (min) | 10 | 0 | 8.420 | 6.016 | 10.595 | 1.758 |
| small | nearest | 单次 P95 送达时长 (min) | 10 | 0 | 11.484 | 6.840 | 17.686 | 3.192 |
| small | nearest | 已执行水平航程 (km) | 10 | 0 | 29.648 | 12.348 | 41.895 | 9.381 |
| small | nearest | 自然结束时刻 (min) | 10 | 0 | 17.986 | 11.369 | 22.738 | 4.125 |
| small | nearest | 实际故障事件 (次) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | nearest | 失败数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest | 全部订单数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | shortest | 受理数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | shortest | 送达数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | shortest | 拒单数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest | 准时送达数量 (单) | 10 | 0 | 3.000 | 3.000 | 3.000 | 0.000 |
| small | shortest | 送达率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| small | shortest | 准时率（全部订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| small | shortest | 准时率（受理订单） (%) | 10 | 0 | 100.000 | 100.000 | 100.000 | 0.000 |
| small | shortest | 拒单率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest | 平均成功送达时长 (min) | 10 | 0 | 10.327 | 6.016 | 15.885 | 3.847 |
| small | shortest | 单次 P95 送达时长 (min) | 10 | 0 | 15.829 | 6.840 | 28.544 | 7.514 |
| small | shortest | 已执行水平航程 (km) | 10 | 0 | 28.314 | 12.348 | 38.090 | 8.406 |
| small | shortest | 自然结束时刻 (min) | 10 | 0 | 19.758 | 11.369 | 30.058 | 6.463 |
| small | shortest | 实际故障事件 (次) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest | 失败数量 (单) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |

## 6. 同种子配对差值

| 场景 | 左 − 右 | 指标（单位） | n | 缺失 | 平均差 | 最小差 | 最大差 | 差值 SD |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| complex | nearest − distance_eta | 送达率（全部订单） (%) | 10 | 0 | -0.833 | -8.333 | 8.333 | 4.730 |
| complex | nearest − distance_eta | 准时率（全部订单） (%) | 10 | 0 | -0.833 | -8.333 | 8.333 | 4.730 |
| complex | nearest − distance_eta | 拒单率（全部订单） (%) | 10 | 0 | 0.833 | -8.333 | 8.333 | 4.730 |
| complex | nearest − distance_eta | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| complex | nearest − distance_eta | 平均成功送达时长 (min) | 10 | 0 | -1.084 | -2.681 | 0.000 | 1.064 |
| complex | nearest − distance_eta | 单次 P95 送达时长 (min) | 10 | 0 | -0.757 | -4.479 | 0.469 | 1.424 |
| complex | nearest − distance_eta | 已执行水平航程 (km) | 10 | 0 | -1.008 | -4.861 | 1.659 | 2.187 |
| complex | nearest − distance_eta | 自然结束时刻 (min) | 10 | 0 | 0.122 | -2.879 | 3.426 | 1.515 |
| complex | shortest − distance_eta | 送达率（全部订单） (%) | 10 | 0 | 0.833 | 0.000 | 8.333 | 2.635 |
| complex | shortest − distance_eta | 准时率（全部订单） (%) | 10 | 0 | 0.833 | 0.000 | 8.333 | 2.635 |
| complex | shortest − distance_eta | 拒单率（全部订单） (%) | 10 | 0 | -0.833 | -8.333 | 0.000 | 2.635 |
| complex | shortest − distance_eta | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| complex | shortest − distance_eta | 平均成功送达时长 (min) | 10 | 0 | 0.132 | 0.000 | 1.320 | 0.418 |
| complex | shortest − distance_eta | 单次 P95 送达时长 (min) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| complex | shortest − distance_eta | 已执行水平航程 (km) | 10 | 0 | 0.798 | 0.000 | 7.985 | 2.525 |
| complex | shortest − distance_eta | 自然结束时刻 (min) | 10 | 0 | 0.489 | 0.000 | 4.887 | 1.545 |
| complex | shortest − nearest | 送达率（全部订单） (%) | 10 | 0 | 1.667 | -8.333 | 8.333 | 5.270 |
| complex | shortest − nearest | 准时率（全部订单） (%) | 10 | 0 | 1.667 | -8.333 | 8.333 | 5.270 |
| complex | shortest − nearest | 拒单率（全部订单） (%) | 10 | 0 | -1.667 | -8.333 | 8.333 | 5.270 |
| complex | shortest − nearest | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| complex | shortest − nearest | 平均成功送达时长 (min) | 10 | 0 | 1.216 | 0.000 | 2.681 | 0.994 |
| complex | shortest − nearest | 单次 P95 送达时长 (min) | 10 | 0 | 0.757 | -0.469 | 4.479 | 1.424 |
| complex | shortest − nearest | 已执行水平航程 (km) | 10 | 0 | 1.806 | -1.659 | 7.985 | 3.061 |
| complex | shortest − nearest | 自然结束时刻 (min) | 10 | 0 | 0.367 | -3.426 | 4.887 | 2.195 |
| medium | nearest − distance_eta | 送达率（全部订单） (%) | 10 | 0 | -0.625 | -6.250 | 0.000 | 1.976 |
| medium | nearest − distance_eta | 准时率（全部订单） (%) | 10 | 0 | -0.625 | -6.250 | 0.000 | 1.976 |
| medium | nearest − distance_eta | 拒单率（全部订单） (%) | 10 | 0 | 0.625 | 0.000 | 6.250 | 1.976 |
| medium | nearest − distance_eta | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | nearest − distance_eta | 平均成功送达时长 (min) | 10 | 0 | -0.016 | -2.627 | 1.613 | 1.426 |
| medium | nearest − distance_eta | 单次 P95 送达时长 (min) | 10 | 0 | 0.176 | -5.390 | 5.421 | 3.515 |
| medium | nearest − distance_eta | 已执行水平航程 (km) | 10 | 0 | 7.629 | -7.189 | 14.411 | 6.364 |
| medium | nearest − distance_eta | 自然结束时刻 (min) | 10 | 0 | 2.539 | -6.635 | 9.331 | 5.952 |
| medium | shortest − distance_eta | 送达率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest − distance_eta | 准时率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest − distance_eta | 拒单率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest − distance_eta | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest − distance_eta | 平均成功送达时长 (min) | 10 | 0 | 0.222 | -0.525 | 1.175 | 0.518 |
| medium | shortest − distance_eta | 单次 P95 送达时长 (min) | 10 | 0 | 1.964 | 0.000 | 6.150 | 2.621 |
| medium | shortest − distance_eta | 已执行水平航程 (km) | 10 | 0 | 0.265 | -0.946 | 4.261 | 1.436 |
| medium | shortest − distance_eta | 自然结束时刻 (min) | 10 | 0 | 2.645 | 0.000 | 11.303 | 4.087 |
| medium | shortest − nearest | 送达率（全部订单） (%) | 10 | 0 | 0.625 | 0.000 | 6.250 | 1.976 |
| medium | shortest − nearest | 准时率（全部订单） (%) | 10 | 0 | 0.625 | 0.000 | 6.250 | 1.976 |
| medium | shortest − nearest | 拒单率（全部订单） (%) | 10 | 0 | -0.625 | -6.250 | 0.000 | 1.976 |
| medium | shortest − nearest | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| medium | shortest − nearest | 平均成功送达时长 (min) | 10 | 0 | 0.238 | -2.138 | 3.294 | 1.681 |
| medium | shortest − nearest | 单次 P95 送达时长 (min) | 10 | 0 | 1.788 | -5.421 | 9.904 | 4.754 |
| medium | shortest − nearest | 已执行水平航程 (km) | 10 | 0 | -7.365 | -14.411 | 11.449 | 7.543 |
| medium | shortest − nearest | 自然结束时刻 (min) | 10 | 0 | 0.106 | -9.331 | 13.889 | 7.877 |
| small | nearest − distance_eta | 送达率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | nearest − distance_eta | 准时率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | nearest − distance_eta | 拒单率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | nearest − distance_eta | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | nearest − distance_eta | 平均成功送达时长 (min) | 10 | 0 | -1.748 | -6.505 | 0.000 | 2.619 |
| small | nearest − distance_eta | 单次 P95 送达时长 (min) | 10 | 0 | -3.869 | -15.850 | 0.000 | 6.329 |
| small | nearest − distance_eta | 已执行水平航程 (km) | 10 | 0 | 1.278 | 0.000 | 5.579 | 1.937 |
| small | nearest − distance_eta | 自然结束时刻 (min) | 10 | 0 | -1.840 | -8.620 | 0.734 | 3.570 |
| small | shortest − distance_eta | 送达率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest − distance_eta | 准时率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest − distance_eta | 拒单率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest − distance_eta | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest − distance_eta | 平均成功送达时长 (min) | 10 | 0 | 0.159 | 0.000 | 1.588 | 0.502 |
| small | shortest − distance_eta | 单次 P95 送达时长 (min) | 10 | 0 | 0.476 | 0.000 | 4.763 | 1.506 |
| small | shortest − distance_eta | 已执行水平航程 (km) | 10 | 0 | -0.056 | -0.562 | 0.000 | 0.178 |
| small | shortest − distance_eta | 自然结束时刻 (min) | 10 | 0 | -0.067 | -0.669 | 0.000 | 0.211 |
| small | shortest − nearest | 送达率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest − nearest | 准时率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest − nearest | 拒单率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest − nearest | 失败率（全部订单） (%) | 10 | 0 | 0.000 | 0.000 | 0.000 | 0.000 |
| small | shortest − nearest | 平均成功送达时长 (min) | 10 | 0 | 1.907 | 0.000 | 6.505 | 2.548 |
| small | shortest − nearest | 单次 P95 送达时长 (min) | 10 | 0 | 4.345 | 0.000 | 15.850 | 6.183 |
| small | shortest − nearest | 已执行水平航程 (km) | 10 | 0 | -1.334 | -5.579 | 0.000 | 1.904 |
| small | shortest − nearest | 自然结束时刻 (min) | 10 | 0 | 1.773 | -0.734 | 8.620 | 3.614 |

### 本批输入中的具体取舍

- small：distance_eta 相对 shortest 的配对平均差为：送达率 -0.000 个百分点，成功订单平均送达时间 -0.159 分钟，已执行航程 0.056 公里。应结合上表范围和 SD 解读，不能认定所有种子均改善。
- medium：distance_eta 相对 shortest 的配对平均差为：送达率 -0.000 个百分点，成功订单平均送达时间 -0.222 分钟，已执行航程 -0.265 公里。应结合上表范围和 SD 解读，不能认定所有种子均改善。
- complex：distance_eta 相对 shortest 的配对平均差为：送达率 -0.833 个百分点，成功订单平均送达时间 -0.132 分钟，已执行航程 -0.798 公里。应结合上表范围和 SD 解读，不能认定所有种子均改善。

中规模三策略的送达数量也应先核对；复杂场景的均值只对幸存送达订单定义。若少送货而时间或航程下降，这不是自动的性能提升。所有数值只描述本批输入，不给算法做普遍优劣结论。

### 有故障与无故障对照

| 策略 | 指标（单位） | n | 有故障 − 无故障均值 | 最小差 | 最大差 | SD |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| distance_eta | 送达率（全部订单） (%) | 10 | -19.167 | -25.000 | -16.667 | 4.025 |
| distance_eta | 失败率（全部订单） (%) | 10 | 19.167 | 16.667 | 25.000 | 4.025 |
| distance_eta | 已执行水平航程 (km) | 10 | -18.836 | -23.366 | -15.172 | 2.848 |
| distance_eta | 自然结束时刻 (min) | 10 | -0.805 | -5.443 | 0.000 | 1.747 |
| nearest | 送达率（全部订单） (%) | 10 | -19.167 | -25.000 | -16.667 | 4.025 |
| nearest | 失败率（全部订单） (%) | 10 | 19.167 | 16.667 | 25.000 | 4.025 |
| nearest | 已执行水平航程 (km) | 10 | -20.258 | -23.366 | -16.281 | 2.019 |
| nearest | 自然结束时刻 (min) | 10 | -1.240 | -5.681 | 0.000 | 2.313 |
| shortest | 送达率（全部订单） (%) | 10 | -19.167 | -25.000 | -16.667 | 4.025 |
| shortest | 失败率（全部订单） (%) | 10 | 19.167 | 16.667 | 25.000 | 4.025 |
| shortest | 已执行水平航程 (km) | 10 | -18.836 | -23.366 | -15.172 | 2.848 |
| shortest | 自然结束时刻 (min) | 10 | -0.316 | -1.984 | 0.000 | 0.635 |

未匹配的故障对照：0。同一故障计划可能因算法时序不同而跳过；这是真实条件结果，不强求相同故障后果。少送货导致的航程下降不能解释为效率提高。

## 7. 两种距离策略为何相同或不同

主实验复用 2.4.2 检查器的分类：`{'different': 6, 'same-decisions': 24}`。完整单次分类与比较 ID 见 observations.json。
主实验在 shortest 的实际决策历史中，存在容差内更早 ETA 候选的订单检查点共 8 个。该核查使用当时真实候选，不重新派单；两策略一旦分岔，后续候选队列也可能变化，不能把这些检查点当独立统计样本。
同速、同站的候选具有相同路线；shortest 的距离相同决胜规则已采用 ETA。只有存在距离在容差内、但 ETA 更早的不同选择，distance_eta 才会改变决策。对具体原因应查看保存的候选，而非仅凭最终均值推断。

| 主实验场景 | 种子 | 选择或时序/路线不同的订单数 | 比较 ID |
| --- | ---: | ---: | --- |
| medium | 45 | 11 | `6e77762f736b4237a0c812bc66db6d29` |
| medium | 47 | 8 | `5321dffa2a454492898b97b2a82cd94f` |
| small | 48 | 2 | `202258be11dd4c9c9de5ae83981aebf6` |
| medium | 48 | 15 | `02d23d616c0b4022b8bb971e3ce56fe1` |
| complex | 48 | 5 | `f37e7ad2b6eb467f83f7d0add37a76b9` |
| medium | 50 | 4 | `0088680d0b404e799b2a3f2bf85bdd6c` |

实际候选例：medium / seed=45 / `订单-006`，比较 `6e77762f736b4237a0c812bc66db6d29`。shortest 当时选择 `配送机-01`：往返 17928.977m、等待 1417.302s、预计送达时刻 2743.052s。容差内候选 `配送机-02`：往返 18246.857m、等待 0.000s、预计送达时刻 954.125s，距离上限为 18825.426m。
这说明普通同速机队也可能因站点方向和任务队列出现差异，不需要修改策略或强制引入异速飞机。不同选择之后的任务队列可能继续分岔；不同订单数不是独立样本数。

### 预先指定的合法针对性案例

复用仓库既有 `docs/distance_eta_tradeoff.json`：西站 −1000m 的 D1 速度 7m/s，东站 1050m 的 D2 速度 14m/s；取货 −500m、送货 500m，重量 1kg、时限 60 分钟、无障碍。只改变冻结场景中的合法机队参数，未修改算法。另以 ε=3% 作阈值对照。

| 配置 | 策略 | 选中飞机 | 送达 min | 航程 km | 比较 ID |
| --- | --- | --- | ---: | ---: | --- |
| tradeoff-eps0.05 | shortest | D1 | 4.571 | 3.000 | `be803f6f73ab4af4964e18ba5f56cdc3` |
| tradeoff-eps0.05 | nearest | D1 | 4.571 | 3.000 | `be803f6f73ab4af4964e18ba5f56cdc3` |
| tradeoff-eps0.05 | distance_eta | D2 | 4.036 | 3.100 | `be803f6f73ab4af4964e18ba5f56cdc3` |
| tradeoff-eps0.03 | shortest | D1 | 4.571 | 3.000 | `638be78871d04e1f82c237ee4251672f` |
| tradeoff-eps0.03 | nearest | D1 | 4.571 | 3.000 | `638be78871d04e1f82c237ee4251672f` |
| tradeoff-eps0.03 | distance_eta | D1 | 4.571 | 3.000 | `638be78871d04e1f82c237ee4251672f` |

比较 `be803f6f73ab4af4964e18ba5f56cdc3`，订单 `O1` 的 distance_eta 候选：

| 飞机 | 可行 | 往返 m | 预计送达 s | 等待 s | 容差内 |
| --- | --- | ---: | ---: | ---: | --- |
| D1 | True | 3000.000 | 274.286 | 0.000 | True |
| D2 | True | 3100.000 | 242.143 | 0.000 | True |
最短可行航程 3000.000m，上限 3150.000m；完整解释、候选与路线保存在 decision-evidence.json 对应比较中。

该针对性案例用于说明触发机制，不是随机抽样，不能加入总体均值或宣称现实机队必然受益。若两策略在某批随机场景无差异，只能说这批输入没有观察到不同决策。

## 8. 典型成功、失败与选择偏差

成功案例：medium / seed=42 / shortest，送达率 100%；比较 `ced476424c4d486d9194022f3a1e9bb7`，运行 `ca0c7227f52f55e49fd9111eb2059d35`。

失败案例：complex / seed=42 / shortest，比较 `306f7ad50ec9457c839702c3546e14a1`，运行 `ab2957b4baac5e699a6044574c98c2a4`。
实际触发故障 ['fixed-flight-failure']；失败订单 ['订单-001', '订单-003']；拒单 ['订单-006', '订单-009', '订单-011', '订单-012']。故障引起的排队任务取消不算成功送达；模拟应急结束不是已返站。
拒单例 `订单-006`：未派出：排队、充电和飞行后将超过送达时限

选择偏差例：比较 `306f7ad50ec9457c839702c3546e14a1`，shortest−nearest 的送达率差为 8.333 个百分点，条件平均送达时间差为 1.782 分钟。少送达的一侧即使平均时间较短，也不能判为更优。
共同实际送达 4 单，交集平均送达时间差为 -3.263 分钟；两侧独有送达 ID 和完整交集在 analysis.json。

## 9. 结论的证据范围与后续建议

- 只在同一规模和冻结输入下比较配对差值；不对小、中、复杂场景的原始总航程做混合排名。各算法的服务数量、时间与航程取舍应同时读取表格。
- 上述合法反例及阈值对照说明两种距离策略并非实现成同一策略；本轮没有据此修改核心代码。如果后续发现候选记录与规则不一致，应先独立登记缺陷，再另轮修复。
- 合成场景只有固定两站、四机和四个矩形障碍；订单空间分布由同一生成器给出。不同种子是伪随机输入重复，不代表真实全国城市、天气、建筑或独立业务日。
- 送达时间仅对成功订单定义；共同送达交集也仍是条件子集，不能消除所有选择偏差。无成功订单时不产生均值/P95 观测。
- 运行模型是独立往返、固定高度层和距离耗电；故障均为软件模拟，不等于真实飞行安全或多机时空避碰能力。Wh 能耗不可计算。
- 下一步建议保持本轮冻结基线，优先独立研究异速机队、站点位置与充电排队；再引入有来源的订单分布校准。预先声明协议、配对种子和资源预算后再运行，避免反复挑选有利案例。

## 10. 全量证据索引

| 角色 | 场景 | 种子 | 重复序号 | 比较 ID | 场景指纹 |
| --- | --- | ---: | ---: | --- | --- |
| main | small | 42 | 0 | `ee26dc4ee9ca4679a15bc04174d60d2b` | `efa89cec4d9446f9f754fc0d8a6d1f2b8293e9f480ea6acc3da4e16131e521f9` |
| main | small | 42 | 1 | `187be17b0b0a4f3c899dd0a197cc0511` | `efa89cec4d9446f9f754fc0d8a6d1f2b8293e9f480ea6acc3da4e16131e521f9` |
| main | medium | 42 | 0 | `ced476424c4d486d9194022f3a1e9bb7` | `b81ee5ba518e64f3b11f681994d75ae8fc892dc10976cc95942ee4fdaecb01a8` |
| main | medium | 42 | 1 | `601cb400ad2e48bb9ab2601a9fe7a07f` | `b81ee5ba518e64f3b11f681994d75ae8fc892dc10976cc95942ee4fdaecb01a8` |
| main | complex | 42 | 0 | `306f7ad50ec9457c839702c3546e14a1` | `9f275653251b5126e01d4494d494ecf1d5919b0a1317dfd40cf1486f89092c82` |
| main | complex | 42 | 1 | `02912e24646f46e5861ab09c2bc63974` | `9f275653251b5126e01d4494d494ecf1d5919b0a1317dfd40cf1486f89092c82` |
| control | complex | 42 | 0 | `a6fe19a61eab4881958a7f60dbfd9925` | `4c45cf464d035da459210aeb053fdd71187b55ea84b5969a1bd53a4bb4bc162c` |
| control | complex | 42 | 1 | `f1c163561fec49b182aad02c86f5c4b1` | `4c45cf464d035da459210aeb053fdd71187b55ea84b5969a1bd53a4bb4bc162c` |
| main | small | 43 | 0 | `78eb89b4690243a18bfecc99dc73c831` | `c4778d5bd38acfeb993903613f486ee2b8ff138c90d62d5b0b4574973c3e0dc7` |
| main | medium | 43 | 0 | `38ce0bdc30c7420d8cb7ea644ac7a2d6` | `c34d689b8495651cc82618a9526c2e651a7408de2d035e49b233609286796476` |
| main | complex | 43 | 0 | `92ae4b46dd7341798bd713666be2102f` | `cfa1365da2f60d12f1ea81ef020e0dd3c405954658616dd46e411d1cde780455` |
| control | complex | 43 | 0 | `4d4c799cc6884b068f57dcbe0bed6bd5` | `ae74ac128edfdacfacf4452461d11cdba5e4be829a1d638ef864ec62e66a636d` |
| main | small | 44 | 0 | `e7aee8656da040d795094af245f2f77e` | `6df60aaa3e766c80651bd10877885c6b5f906250cdf4dcd6f6288e3e7f9f8126` |
| main | medium | 44 | 0 | `dd1d452aac084b819c26c033ea5c4701` | `926773335495ac878f00a0e21c19f1463df7efb7b5dc2670bf735e4aaeed729d` |
| main | complex | 44 | 0 | `fdaafe9466e94ebb903ed54e0a01fdde` | `3b9bd571e5c503e79a5faf6b8ee1a4c56044ddb31653e0d160a8248626f91ada` |
| control | complex | 44 | 0 | `dfe89cbc1ff84d43a1c736b60aa4a9c7` | `8de55eee6374b0fddcce5be6c82a25de0c11a1a75ab1995893103c49460db217` |
| main | small | 45 | 0 | `d4bb6d5c820b468ea8394870d3930b9b` | `6bccd9dd1acb9a5e57b9ecf90e88dcd210154f16626addc6a6a83f2b655b4552` |
| main | medium | 45 | 0 | `6e77762f736b4237a0c812bc66db6d29` | `62bd3f10ed4b002f36f906671c7641d2b351c89e61f0bab2c8eff372d2374f57` |
| main | complex | 45 | 0 | `61262000319641c1bbcf6b00d0cac493` | `d4ad278e22887bef7ae8bb506046da918ee043025f4798f7d4311281d9f37d55` |
| control | complex | 45 | 0 | `f0843f94007a4889bc8ce127de27f40c` | `505c46701cd622e71459be84da34800a954b4b340a5e8ed001575bf8db6a4019` |
| main | small | 46 | 0 | `17b4a04dc54243afab44f36fc23c6c01` | `9df4a890d80fde35884c90e0d19f12e5efa2a1a03e3107bd58718f0442d5b075` |
| main | medium | 46 | 0 | `4a98f7af5d89449f8d541db97305e1b8` | `24e82c9663990f3dfdfa27e8f47d593f211f4feeb923f6153e4b0b14dbec4248` |
| main | complex | 46 | 0 | `a05fa2708a584bc8a4260d7be892918a` | `fc2329d4b1c33827e2958e1b113d16647da9ef3b8596bad42c2c7c61a42bb717` |
| control | complex | 46 | 0 | `ec6476d622ea44e7aa75b42f2f63eec1` | `d1f4a7ecf9bc3b37b235e71e0aed779a2989733be8a20853020c458be032975d` |
| main | small | 47 | 0 | `e629cc09d1474205a4396f2c96c87ff5` | `3d57f86799d79c7fa6ed7c82f12c5897a9c8dc5de267aa8b6928ed9b6a4d0f33` |
| main | medium | 47 | 0 | `5321dffa2a454492898b97b2a82cd94f` | `3de1bfd76c14a034bb3bad5b22189abf81bcc9c3d256b567f41f5a26eee0c207` |
| main | complex | 47 | 0 | `0f5e556fe2a54bd9a45a9d9917bfd6fb` | `a4217fea640f33b712beaaa16b776902e1593be154af4d2ff079af7a892e7f22` |
| control | complex | 47 | 0 | `9f05720cb6d443c7a2cec6d70c64b1f9` | `4dae3762dd42b9be052030fd4d333cb8c13dd3a2366f133d9d8d48688e2e6e91` |
| main | small | 48 | 0 | `202258be11dd4c9c9de5ae83981aebf6` | `11ad66030246c275323f10da0d3b0e7580868bd0ebeb99172d10ed0e5dee4aee` |
| main | medium | 48 | 0 | `02d23d616c0b4022b8bb971e3ce56fe1` | `556870ba3a3baf2c83a351735b2ec5d3cc956fe21d1e422402109a219ea3b246` |
| main | complex | 48 | 0 | `f37e7ad2b6eb467f83f7d0add37a76b9` | `319423f18edd3a7e1c4cf356c5510fa5fea754a97a61dd6c675c130ec96b69fb` |
| control | complex | 48 | 0 | `02df5de2a86e40f5b5822009d678350f` | `a3fe2395d7e3e49ebdbe6ec0a5720aca89079e76ff465fb4224958c62db78415` |
| main | small | 49 | 0 | `ae0b2a58b97046e9b8a9b7587789a917` | `a72b9927b714f9d150d157c2e4b6ebda4ec67001ca91d249c49c5c207ecb579d` |
| main | medium | 49 | 0 | `10d30c1ba8e04b8db0a2c83dc44dcd1c` | `1066f361e7a5049cea33b9479af4b724b0941b34cf5693d59ffe3f53d93eea48` |
| main | complex | 49 | 0 | `249d68599a184a0fa03c13f8f114a4cf` | `c8554df4973c8ada0855f0e0d9f09e1f5944d2f18847126737155511c17a5746` |
| control | complex | 49 | 0 | `31acdc10dd904c4e8a6aba9f519d43c1` | `25461f84f1de2dbab4d937ab86c36779ced127ebe4f5dd3d55d07d8228dd3df0` |
| main | small | 50 | 0 | `8b5ea6dd1aa64af4991be678c7b83b25` | `782c157e7e852aedd9ebbecb83f4a0b2352ebc434dc58c24826260fe6bf4e001` |
| main | medium | 50 | 0 | `0088680d0b404e799b2a3f2bf85bdd6c` | `51269cf524e58b172ff868534060874f90115bea375e41ac7aa90c2504693569` |
| main | complex | 50 | 0 | `d8083847735b4b129b7144a51f3424f8` | `0553463c04349648c586efab861955e131632c50f3e932485b96a2058c61a5d3` |
| control | complex | 50 | 0 | `45f3034ecf0f4016a23914f4d30dc6b8` | `90d5014cfe035fc8002b2296c331bc58e06bd514b308937eeef3184f8ec4dec5` |
| main | small | 51 | 0 | `97619f59622e4aba82eaa81efc158dce` | `bfff5bc269a0c031cd31e8da90b4f101fc5237181ad30c7d91b33fbba0ce38e3` |
| main | medium | 51 | 0 | `986c3dfbb01b46cb9de5fb7696d2e5ed` | `1ad5003b8d9dacacff4a423e0eaa2827e45787ac900c6ea09eb5cbdef281ba6b` |
| main | complex | 51 | 0 | `e0289c68c7f646249dbb6f8be46ad940` | `eb67b625366ebac856bdfab1463e1e0d0a2e4a938e367867bf18d4a8fe0c0836` |
| control | complex | 51 | 0 | `ee9fa0e78764477499c9b9f8922a9786` | `fab52bfc5a5d2220fa9c354c2121dc0499067e6fd491cb2fa8fea05021c621a4` |
| target | tradeoff-eps0.05 | 42 | 0 | `be803f6f73ab4af4964e18ba5f56cdc3` | `2a34749ffef760ba2210a470d6b258f925a4f1357bb40b0a0d2d9e7cb2a202b5` |
| target | tradeoff-eps0.05 | 42 | 1 | `7ccb3bf03e674b33864095a20186d0b8` | `2a34749ffef760ba2210a470d6b258f925a4f1357bb40b0a0d2d9e7cb2a202b5` |
| target | tradeoff-eps0.03 | 42 | 0 | `638be78871d04e1f82c237ee4251672f` | `438c395c100ba6691f83fab391b9720cf09801d1ef056d179f61977dbfd8fb38` |

每份比较 result[] 的 associated_run_id 定位 SQLite 的独立原始运行；均值和每个配对差均可追溯至 analysis.json 的 rows/pairs/fault_pairs。

## 11. 修改文件、测试与复现

- 新增 `experiments/algorithm_research.py`、`run_algorithm_research.py`、`research_report.py`、`verify_algorithm_research.py`、`check_research_decisions.mjs` 和 `backend/tests/test_algorithm_research.py`。
- 未修改调度器、运行状态机、地图、前端 UI、现有数据库或环境文件；8001 服务不操作。

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
backend/.venv/Scripts/python.exe -m experiments.run_algorithm_research `
  --output experiments/algorithm_research_results/新目录 --seeds 42 43 44 45 46 47 48 49 50 51
# 只重建已保存数据的统计和报告，不运行算法，不写数据库：
backend/.venv/Scripts/python.exe -m experiments.run_algorithm_research `
  --output experiments/algorithm_research_results/stage2-4-3-20261025-01 --render-only
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q
```

实际质量验证结果（缺少记录时不预填通过）：

```json
{
  "frontend_build": {
    "exit_code": 0,
    "typescript_errors": 0,
    "log": "logs/stage2-4-3/frontend-build.log"
  },
  "frontend_lint": {
    "exit_code": 0,
    "errors": 0,
    "existing_warnings": 2,
    "locations": [
      "ScenarioWorkbench.tsx:77",
      "ScenarioWorkbench.tsx:145"
    ],
    "log": "logs/stage2-4-3/frontend-lint.log"
  },
  "frontend_tests": {
    "passed": 93,
    "failed": 0,
    "log": "logs/stage2-4-3/frontend-test.log"
  },
  "backend_unittest": {
    "exit_code": 0,
    "passed": 276,
    "new_research_tests": 18,
    "log": "logs/stage2-4-3/backend-test.log"
  },
  "trusted_environment": {
    "frontend": 5175,
    "backend": 8002,
    "builds": {
      "local": "f0cd30e5e47d27e1622cd6e10afeba4ae67267e41b78b1317009cbbcf3acb86a",
      "backend": "f0cd30e5e47d27e1622cd6e10afeba4ae67267e41b78b1317009cbbcf3acb86a",
      "frontend_proxy": "f0cd30e5e47d27e1622cd6e10afeba4ae67267e41b78b1317009cbbcf3acb86a"
    },
    "vite_config": "logs/stage2-1/vite-verification.config.mts",
    "node": "v24.16.0",
    "service_8001": "Not requested or changed",
    "default_vite_config": "Legacy frontend/vite.config.ts still defaults to 5173 -> 8001; not used or modified for this research"
  },
  "archive_integrity": {
    "comparisons_equal_after_reopen": 47,
    "independent_run_archives": 141,
    "verified_history_frames": 64485,
    "read_only_database_unchanged": true,
    "frozen_source_copies_verified": 39,
    "protected_tables_unchanged": true
  },
  "protected_database_records": {
    "workspace_runs_before_and_after": 23,
    "archive_runs_before_and_after": 36,
    "archive_comparisons_before_and_after": 12,
    "verification": "archive-verification.json"
  },
  "actual_trials": {
    "raw_runs": 141,
    "main_unique_runs": 90,
    "unique_inputs_each_family": 10,
    "deterministic_repeat_runs": 15,
    "repeat_comparisons_matching": 5,
    "fault_control_unique_runs": 30,
    "target_unique_runs": 6
  },
  "independent_main_decision_observations": {
    "same-decisions": 24,
    "different": 6
  },
  "exclusions": {
    "invalid": 0,
    "incomplete": 0,
    "duplicate_inputs": 0
  },
  "csv_rows_verified": {
    "summary.csv": 192,
    "paired-summary.csv": 144,
    "fault-summary.csv": 48
  },
  "wh_energy": "Not supported; no estimated values generated",
  "browser": "Not rerun in 2.4.3; no frontend or Cesium changes",
  "verification_command": "backend/.venv/Scripts/python.exe -m experiments.verify_algorithm_research --output experiments/algorithm_research_results/stage2-4-3-20261025-01 --protected-baseline logs/stage2-4-3/protected-before.json --check-services",
  "report_reproduction": {
    "equal_outputs": true,
    "artifacts": [
      "report.md",
      "analysis.json",
      "summary.csv",
      "paired-summary.csv",
      "fault-summary.csv",
      "observations.json",
      "decision-evidence.json",
      "analysis-provenance.json"
    ],
    "database_unchanged": true,
    "record": "reproduction-verification.json"
  }
}
```

未解决边界：未使用真实业务数据、没有显著性/因果外推结论；未新增研究批次的 UI 来源入口或重新验收三维页面。运行上限按组检查，不能声称严格的每毫秒/每字节中断限额。
