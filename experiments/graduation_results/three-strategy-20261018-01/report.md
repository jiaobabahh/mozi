# 毕设配送仿真：策略批量比较

冻结输入 220 份；种子 [42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61]；成功运行 660 次，失败 0 次，存在单边成功的输入 0 份。

所有订单在 t=0 到达；共享同一场景、顺序、载重、电量、时限和绕障模型，执行至全部受理任务返站。
策略：shortest、nearest、distance_eta。shortest 为完整往返距离优先；nearest 为站点至取货点直线距离优先。distance_eta 为距离容差内优先早送达，ε=0.050；不提供全局航程增幅上界。全部为合成仿真，无真机控制。

## 按种子汇总

下表为每配置的种子均值；标准差、有效样本数和缺失数见 summary.csv。时间均以分钟计，航程以公里计。

| 配置 | 策略 | 送达数 | 拒单率 | 往返 km | 平均等待 min | 平均送达 min | 单次运行 P95 送达的均值 min |
|---|---|---:|---:|---:|---:|---:|---:|
| M0 | shortest | 9.75 | 67.5% | 93.83 | 9.19 | 17.95 | 28.79 |
| M0 | nearest | 9.45 | 68.5% | 95.22 | 8.79 | 17.24 | 28.52 |
| M0 | distance_eta | 9.70 | 67.7% | 92.90 | 9.11 | 17.72 | 28.46 |
| orders-12 | shortest | 8.90 | 25.8% | 89.11 | 7.86 | 16.97 | 27.97 |
| orders-12 | nearest | 9.05 | 24.6% | 93.01 | 8.15 | 16.74 | 27.90 |
| orders-12 | distance_eta | 8.90 | 25.8% | 88.40 | 7.84 | 16.78 | 27.51 |
| orders-60 | shortest | 10.05 | 83.2% | 95.17 | 9.73 | 18.32 | 29.29 |
| orders-60 | nearest | 9.60 | 84.0% | 95.94 | 9.04 | 17.42 | 28.73 |
| orders-60 | distance_eta | 9.95 | 83.4% | 93.72 | 9.52 | 18.02 | 28.97 |
| drones-2 | shortest | 4.75 | 84.2% | 47.62 | 9.40 | 18.23 | 27.88 |
| drones-2 | nearest | 4.85 | 83.8% | 48.58 | 9.58 | 18.07 | 28.19 |
| drones-2 | distance_eta | 4.80 | 84.0% | 47.60 | 9.53 | 18.30 | 28.01 |
| drones-8 | shortest | 19.15 | 36.2% | 186.77 | 8.82 | 17.72 | 28.94 |
| drones-8 | nearest | 18.80 | 37.3% | 191.15 | 8.73 | 17.14 | 29.40 |
| drones-8 | distance_eta | 19.15 | 36.2% | 185.64 | 8.85 | 17.55 | 29.10 |
| obstacles-0 | shortest | 9.80 | 67.3% | 94.03 | 9.22 | 17.94 | 28.78 |
| obstacles-0 | nearest | 9.50 | 68.3% | 95.16 | 8.84 | 17.25 | 28.47 |
| obstacles-0 | distance_eta | 9.70 | 67.7% | 92.70 | 9.07 | 17.65 | 28.36 |
| obstacles-8 | shortest | 9.65 | 67.8% | 93.82 | 9.11 | 17.84 | 28.48 |
| obstacles-8 | nearest | 9.40 | 68.7% | 95.06 | 8.73 | 17.22 | 28.36 |
| obstacles-8 | distance_eta | 9.65 | 67.8% | 92.93 | 9.04 | 17.71 | 28.46 |
| deadline-20 | shortest | 6.40 | 78.7% | 61.40 | 4.11 | 12.83 | 18.78 |
| deadline-20 | nearest | 6.35 | 78.8% | 61.00 | 3.69 | 12.04 | 18.03 |
| deadline-20 | distance_eta | 6.45 | 78.5% | 61.52 | 4.14 | 12.64 | 18.77 |
| deadline-60 | shortest | 18.60 | 38.0% | 184.10 | 23.53 | 32.65 | 58.29 |
| deadline-60 | nearest | 18.00 | 40.0% | 184.43 | 23.13 | 31.68 | 58.42 |
| deadline-60 | distance_eta | 18.80 | 37.3% | 183.32 | 23.72 | 32.74 | 58.26 |
| battery-30 | shortest | 7.95 | 73.5% | 76.70 | 12.40 | 20.90 | 28.99 |
| battery-30 | nearest | 7.80 | 74.0% | 75.29 | 12.10 | 20.20 | 28.78 |
| battery-30 | distance_eta | 7.95 | 73.5% | 76.63 | 12.31 | 20.69 | 28.93 |
| battery-60 | shortest | 9.35 | 68.8% | 85.50 | 8.82 | 17.36 | 27.67 |
| battery-60 | nearest | 9.45 | 68.5% | 87.76 | 9.03 | 17.18 | 27.78 |
| battery-60 | distance_eta | 9.45 | 68.5% | 86.37 | 8.93 | 17.34 | 27.81 |

## 成对差值与不确定性

每行差值为左策略减右策略；送达数为正表示左策略服务更多，航程或时间为负表示该项更低。
95% 区间按同种子的差值重采样，固定统计种子 20261018、2000 次 percentile bootstrap。小样本区间只描述本组合成输入的不确定性，不是效果保证或真实城市结论。

| 配置与左−右策略 | 指标 | 有效配对数 | 平均差 | 95% 区间 | 左策略更好 / 持平 / 更差 |
|---|---|---:|---:|---|---|
| M0 · nearest − distance_eta | delivered | 20 | -0.25 | [-0.55, 0.00] | 1 / 14 / 5 |
| M0 · nearest − distance_eta | planned_distance_m | 20 | 2319.98 | [-229.41, 4880.25] | 4 / 4 / 12 |
| M0 · nearest − distance_eta | average_wait_seconds | 20 | -19.11 | [-42.30, 6.25] | 12 / 5 / 3 |
| M0 · shortest − distance_eta | delivered | 20 | 0.05 | [-0.10, 0.20] | 2 / 17 / 1 |
| M0 · shortest − distance_eta | planned_distance_m | 20 | 931.71 | [-1037.92, 3173.73] | 3 / 14 / 3 |
| M0 · shortest − distance_eta | average_wait_seconds | 20 | 5.01 | [-2.76, 14.23] | 2 / 15 / 3 |
| M0 · shortest − nearest | delivered | 20 | 0.30 | [0.00, 0.60] | 7 / 11 / 2 |
| M0 · shortest − nearest | planned_distance_m | 20 | -1388.27 | [-4099.77, 1495.96] | 12 / 1 / 7 |
| M0 · shortest − nearest | average_wait_seconds | 20 | 24.12 | [-1.18, 48.89] | 3 / 3 / 14 |
| battery-30 · nearest − distance_eta | delivered | 20 | -0.15 | [-0.35, 0.05] | 1 / 15 / 4 |
| battery-30 · nearest − distance_eta | planned_distance_m | 20 | -1342.04 | [-3662.47, 882.72] | 8 / 9 / 3 |
| battery-30 · nearest − distance_eta | average_wait_seconds | 20 | -12.62 | [-42.56, 11.30] | 7 / 10 / 3 |
| battery-30 · shortest − distance_eta | delivered | 20 | 0.00 | [-0.15, 0.15] | 1 / 18 / 1 |
| battery-30 · shortest − distance_eta | planned_distance_m | 20 | 68.88 | [-1687.92, 1644.42] | 1 / 17 / 2 |
| battery-30 · shortest − distance_eta | average_wait_seconds | 20 | 4.99 | [0.00, 13.12] | 0 / 18 / 2 |
| battery-30 · shortest − nearest | delivered | 20 | 0.15 | [-0.10, 0.40] | 5 / 13 / 2 |
| battery-30 · shortest − nearest | planned_distance_m | 20 | 1410.92 | [-1422.49, 4078.26] | 4 / 7 / 9 |
| battery-30 · shortest − nearest | average_wait_seconds | 20 | 17.60 | [-6.78, 47.08] | 2 / 9 / 9 |
| battery-60 · nearest − distance_eta | delivered | 20 | 0.00 | [-0.20, 0.20] | 2 / 16 / 2 |
| battery-60 · nearest − distance_eta | planned_distance_m | 20 | 1388.24 | [350.25, 2651.57] | 4 / 7 / 9 |
| battery-60 · nearest − distance_eta | average_wait_seconds | 20 | 5.85 | [-16.73, 29.74] | 7 / 7 / 6 |
| battery-60 · shortest − distance_eta | delivered | 20 | -0.10 | [-0.30, 0.00] | 0 / 19 / 1 |
| battery-60 · shortest − distance_eta | planned_distance_m | 20 | -869.25 | [-2269.39, 0.00] | 3 / 17 / 0 |
| battery-60 · shortest − distance_eta | average_wait_seconds | 20 | -7.07 | [-17.56, 0.00] | 3 / 17 / 0 |
| battery-60 · shortest − nearest | delivered | 20 | -0.10 | [-0.40, 0.15] | 2 / 15 / 3 |
| battery-60 · shortest − nearest | planned_distance_m | 20 | -2257.49 | [-3835.64, -904.48] | 11 / 5 / 4 |
| battery-60 · shortest − nearest | average_wait_seconds | 20 | -12.93 | [-38.09, 11.93] | 9 / 5 / 6 |
| deadline-20 · nearest − distance_eta | delivered | 20 | -0.10 | [-0.30, 0.10] | 1 / 16 / 3 |
| deadline-20 · nearest − distance_eta | planned_distance_m | 20 | -520.26 | [-1482.22, 376.10] | 6 / 11 / 3 |
| deadline-20 · nearest − distance_eta | average_wait_seconds | 20 | -27.05 | [-62.54, 3.65] | 3 / 15 / 2 |
| deadline-20 · shortest − distance_eta | delivered | 20 | -0.05 | [-0.15, 0.00] | 0 / 19 / 1 |
| deadline-20 · shortest − distance_eta | planned_distance_m | 20 | -127.03 | [-278.99, 0.00] | 3 / 17 / 0 |
| deadline-20 · shortest − distance_eta | average_wait_seconds | 20 | -1.90 | [-5.70, 0.00] | 1 / 19 / 0 |
| deadline-20 · shortest − nearest | delivered | 20 | 0.05 | [-0.15, 0.25] | 3 / 15 / 2 |
| deadline-20 · shortest − nearest | planned_distance_m | 20 | 393.22 | [-469.01, 1313.54] | 5 / 9 / 6 |
| deadline-20 · shortest − nearest | average_wait_seconds | 20 | 25.15 | [-6.18, 60.88] | 3 / 14 / 3 |
| deadline-60 · nearest − distance_eta | delivered | 20 | -0.80 | [-1.35, -0.30] | 2 / 6 / 12 |
| deadline-60 · nearest − distance_eta | planned_distance_m | 20 | 1105.51 | [-1276.14, 3383.93] | 8 / 1 / 11 |
| deadline-60 · nearest − distance_eta | average_wait_seconds | 20 | -35.61 | [-86.02, 11.39] | 10 / 1 / 9 |
| deadline-60 · shortest − distance_eta | delivered | 20 | -0.20 | [-0.45, 0.00] | 1 / 14 / 5 |
| deadline-60 · shortest − distance_eta | planned_distance_m | 20 | 778.85 | [-749.00, 2485.73] | 6 / 10 / 4 |
| deadline-60 · shortest − distance_eta | average_wait_seconds | 20 | -11.84 | [-33.90, 7.18] | 5 / 10 / 5 |
| deadline-60 · shortest − nearest | delivered | 20 | 0.60 | [0.05, 1.20] | 11 / 4 / 5 |
| deadline-60 · shortest − nearest | planned_distance_m | 20 | -326.66 | [-2627.64, 1953.84] | 8 / 0 / 12 |
| deadline-60 · shortest − nearest | average_wait_seconds | 20 | 23.78 | [-26.69, 77.25] | 10 / 0 / 10 |
| drones-2 · nearest − distance_eta | delivered | 20 | 0.05 | [0.00, 0.15] | 1 / 19 / 0 |
| drones-2 · nearest − distance_eta | planned_distance_m | 20 | 978.94 | [185.73, 1951.05] | 1 / 14 / 5 |
| drones-2 · nearest − distance_eta | average_wait_seconds | 20 | 2.99 | [-8.06, 16.88] | 3 / 15 / 2 |
| drones-2 · shortest − distance_eta | delivered | 20 | -0.05 | [-0.15, 0.00] | 0 / 19 / 1 |
| drones-2 · shortest − distance_eta | planned_distance_m | 20 | 18.41 | [0.00, 55.23] | 0 / 19 / 1 |
| drones-2 · shortest − distance_eta | average_wait_seconds | 20 | -7.66 | [-22.99, 0.00] | 1 / 19 / 0 |
| drones-2 · shortest − nearest | delivered | 20 | -0.10 | [-0.25, 0.00] | 0 / 18 / 2 |
| drones-2 · shortest − nearest | planned_distance_m | 20 | -960.53 | [-1951.05, -171.93] | 5 / 14 / 1 |
| drones-2 · shortest − nearest | average_wait_seconds | 20 | -10.65 | [-30.39, 5.81] | 3 / 15 / 2 |
| drones-8 · nearest − distance_eta | delivered | 20 | -0.35 | [-0.70, 0.00] | 2 / 11 / 7 |
| drones-8 · nearest − distance_eta | planned_distance_m | 20 | 5515.86 | [1378.80, 9950.83] | 5 / 3 / 12 |
| drones-8 · nearest − distance_eta | average_wait_seconds | 20 | -7.00 | [-23.32, 9.49] | 8 / 4 / 8 |
| drones-8 · shortest − distance_eta | delivered | 20 | 0.00 | [-0.30, 0.35] | 3 / 13 / 4 |
| drones-8 · shortest − distance_eta | planned_distance_m | 20 | 1133.96 | [-1568.51, 4170.84] | 4 / 7 / 9 |
| drones-8 · shortest − distance_eta | average_wait_seconds | 20 | -1.53 | [-16.08, 13.98] | 6 / 7 / 7 |
| drones-8 · shortest − nearest | delivered | 20 | 0.35 | [-0.05, 0.75] | 9 / 7 / 4 |
| drones-8 · shortest − nearest | planned_distance_m | 20 | -4381.89 | [-8917.26, -25.64] | 13 / 0 / 7 |
| drones-8 · shortest − nearest | average_wait_seconds | 20 | 5.47 | [-13.20, 23.49] | 9 / 0 / 11 |
| obstacles-0 · nearest − distance_eta | delivered | 20 | -0.20 | [-0.50, 0.05] | 1 / 15 / 4 |
| obstacles-0 · nearest − distance_eta | planned_distance_m | 20 | 2464.29 | [63.94, 4924.14] | 4 / 5 / 11 |
| obstacles-0 · nearest − distance_eta | average_wait_seconds | 20 | -13.95 | [-35.74, 9.78] | 10 / 5 / 5 |
| obstacles-0 · shortest − distance_eta | delivered | 20 | 0.10 | [-0.10, 0.35] | 2 / 17 / 1 |
| obstacles-0 · shortest − distance_eta | planned_distance_m | 20 | 1335.74 | [-226.00, 3470.38] | 3 / 13 / 4 |
| obstacles-0 · shortest − distance_eta | average_wait_seconds | 20 | 8.58 | [-2.75, 24.26] | 2 / 15 / 3 |
| obstacles-0 · shortest − nearest | delivered | 20 | 0.30 | [0.00, 0.65] | 6 / 12 / 2 |
| obstacles-0 · shortest − nearest | planned_distance_m | 20 | -1128.55 | [-3781.36, 1432.00] | 11 / 1 / 8 |
| obstacles-0 · shortest − nearest | average_wait_seconds | 20 | 22.53 | [-3.31, 49.84] | 5 / 3 / 12 |
| obstacles-8 · nearest − distance_eta | delivered | 20 | -0.25 | [-0.55, 0.00] | 1 / 15 / 4 |
| obstacles-8 · nearest − distance_eta | planned_distance_m | 20 | 2135.31 | [-334.57, 4462.10] | 6 / 4 / 10 |
| obstacles-8 · nearest − distance_eta | average_wait_seconds | 20 | -18.90 | [-42.26, 6.00] | 11 / 5 / 4 |
| obstacles-8 · shortest − distance_eta | delivered | 20 | 0.00 | [-0.20, 0.20] | 2 / 16 / 2 |
| obstacles-8 · shortest − distance_eta | planned_distance_m | 20 | 888.39 | [-1075.32, 3113.47] | 2 / 15 / 3 |
| obstacles-8 · shortest − distance_eta | average_wait_seconds | 20 | 4.06 | [-4.70, 13.92] | 2 / 15 / 3 |
| obstacles-8 · shortest − nearest | delivered | 20 | 0.25 | [-0.10, 0.60] | 6 / 11 / 3 |
| obstacles-8 · shortest − nearest | planned_distance_m | 20 | -1246.92 | [-3887.83, 1439.40] | 10 / 2 / 8 |
| obstacles-8 · shortest − nearest | average_wait_seconds | 20 | 22.96 | [-2.85, 49.18] | 5 / 2 / 13 |
| orders-12 · nearest − distance_eta | delivered | 20 | 0.15 | [-0.10, 0.40] | 5 / 13 / 2 |
| orders-12 · nearest − distance_eta | planned_distance_m | 20 | 4610.50 | [1589.80, 7710.62] | 4 / 4 / 12 |
| orders-12 · nearest − distance_eta | average_wait_seconds | 20 | 18.49 | [-6.04, 44.08] | 7 / 4 / 9 |
| orders-12 · shortest − distance_eta | delivered | 20 | 0.00 | [-0.15, 0.15] | 1 / 18 / 1 |
| orders-12 · shortest − distance_eta | planned_distance_m | 20 | 707.45 | [-1460.42, 3262.72] | 4 / 14 / 2 |
| orders-12 · shortest − distance_eta | average_wait_seconds | 20 | 1.32 | [-7.20, 11.41] | 3 / 15 / 2 |
| orders-12 · shortest − nearest | delivered | 20 | -0.15 | [-0.40, 0.10] | 2 / 13 / 5 |
| orders-12 · shortest − nearest | planned_distance_m | 20 | -3903.05 | [-7188.68, -569.12] | 13 / 1 / 6 |
| orders-12 · shortest − nearest | average_wait_seconds | 20 | -17.17 | [-44.50, 8.22] | 9 / 2 / 9 |
| orders-60 · nearest − distance_eta | delivered | 20 | -0.35 | [-0.60, -0.10] | 0 / 14 / 6 |
| orders-60 · nearest − distance_eta | planned_distance_m | 20 | 2215.66 | [335.47, 4212.54] | 5 / 4 / 11 |
| orders-60 · nearest − distance_eta | average_wait_seconds | 20 | -29.14 | [-58.21, -2.86] | 10 / 5 / 5 |
| orders-60 · shortest − distance_eta | delivered | 20 | 0.10 | [-0.20, 0.45] | 4 / 14 / 2 |
| orders-60 · shortest − distance_eta | planned_distance_m | 20 | 1444.65 | [57.85, 3223.13] | 1 / 14 / 5 |
| orders-60 · shortest − distance_eta | average_wait_seconds | 20 | 12.27 | [-11.14, 37.82] | 2 / 14 / 4 |
| orders-60 · shortest − nearest | delivered | 20 | 0.45 | [0.05, 0.80] | 9 / 10 / 1 |
| orders-60 · shortest − nearest | planned_distance_m | 20 | -771.01 | [-2887.05, 1206.59] | 10 / 1 / 9 |
| orders-60 · shortest − nearest | average_wait_seconds | 20 | 41.42 | [8.48, 74.46] | 6 / 2 / 12 |

## 结果解读边界

- 本批次 shortest/nearest 可用配对 220 份，其中 91 份送达数量不同。更低航程可能来自更少服务，不能单凭航程排名。
- shortest/nearest 配对中 51 份出现 shortest 总航程更低、平均等待更长；需结合服务集合解释，不能视为因果证明。
- paired_differences.csv 同时保存共同送达订单的航程/时间差和各自独有送达数。这是诊断子集，不替代全量服务指标。
- 三策略模式另保存 common_service.csv，使用三组共同送达交集，而非将两两子集混作同一组。
- 时限在受理前检查，因此本静态模型的已受理准时率通常为 100%；不能用它证明策略收益。
- 全拒单时航程为 0，时间和已受理准时率缺失；统计中保留该次服务结果，不把缺失时间填 0。
- 详细拒单原因、候选、任务航线和相对时间见 runs/，运行异常单列，不伪装成拒单。
- 独立返站、距离耗电、无限共享充电容量、固定高度层与二维障碍投影均为仿真假设；没有多机时空避碰、天气、真实订单或实飞验证。

## 复现证据

- inputs/dataset.json 记录矩阵、输入字节校验值和指纹；pools/ 保留同种子嵌套订单/障碍池。
- manifest.json 记录实际源码快照、文件哈希、Git 状态、依赖和执行状态。
- analysis.json、summary.csv、paired_summary.csv 可追溯到逐种子运行。
- verifier 的逐运行重算结果另存 verification.json；本报告生成时不预设它已通过。
- 本批次启用执行时第二次逐运行确定性核对。
