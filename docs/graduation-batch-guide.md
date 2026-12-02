# 毕设批量实验工具

更新：2026-10-18。已实现两策略基线、第三策略、阈值消融和冻结到达时间的动态扩展，已有论文内容初稿；最终论文与答辩验收仍未完成。当前按纯仿真研究推进；见[第三策略报告](graduation-policy-results.md)和[动态结果](graduation-dynamic-results.md)。

## 运行与复现

从 `E:\mozi` 的 PowerShell 执行。仅使用 Python 及项目虚拟环境，不启动前端或后端服务，不访问正在运行的 SQLite 数据库。

```powershell
Set-Location E:\mozi
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING = 'utf-8'
backend\.venv\Scripts\python.exe -m experiments.run_graduation --output experiments/graduation_results/my-baseline-01 --seed 42 --seeds 20 --repeat
backend\.venv\Scripts\python.exe -m experiments.graduation_verify experiments/graduation_results/my-baseline-01 --rerun
```

`--output` 必须指向尚不存在的目录；工具拒绝覆盖。`--repeat` 在执行时立即重算每项，对比分配、路线、事件与相对时间的确定性哈希；实测墙钟耗时不纳入该哈希。`--rerun` 先验证快照与当前源文件一致，再独立重算全部运行和统计。不加 `--rerun` 也会检查归档哈希、输入版本、矩阵完整性、几何/资源约束以及统计汇总。

复用已有冻结输入，而非重新抽样：

```powershell
backend\.venv\Scripts\python.exe -m experiments.run_graduation --output experiments/graduation_results/my-baseline-repeated --inputs experiments/graduation_results/my-baseline-01/inputs --repeat
```

后续更改源码时，旧归档仍可做静态核验；在新源码上直接 `--rerun` 会拒绝，避免用不同实现冒充旧实验复现。可查看 `source/` 快照在隔离目录恢复对应代码与依赖；此恢复步骤尚未做跨环境实测。

## 输入与公平性

默认命令仍比较 A/B；三策略及固定输入的参数敏感性可用：

```powershell
backend\.venv\Scripts\python.exe -m experiments.run_graduation --output experiments/graduation_results/my-three-01 --inputs experiments/graduation_results/baseline-ab-20261018-02/inputs --strategies shortest nearest distance_eta --distance-tolerance 0.05 --repeat
backend\.venv\Scripts\python.exe -m experiments.graduation_verify experiments/graduation_results/my-three-01 --rerun
backend\.venv\Scripts\python.exe -m experiments.run_graduation --output experiments/graduation_results/my-eps000-01 --inputs experiments/graduation_results/baseline-ab-20261018-02/inputs --configs M0 --strategies distance_eta --distance-tolerance 0 --repeat
```

`--configs` 从已校验冻结输入中复制子集，保留原池与字节，不重新生成订单；例如 M0 共 20 份。参数属于策略配置，写入清单与运行记录，不更改共享场景指纹。核验 `--rerun` 会额外检查 ε=0 的任务安排与 A 一致。三组共同服务集合另存 `common_service.csv`。

动态扩展使用 `--release-interval 0`、`60` 或 `120`，完整命令见[动态复现](graduation-dynamic-results.md)。不传参数仍按原静态模型执行；传入0也会创建新格式 v2 的冻结释放时间表。空间指纹不变，时间表另有绑定指纹，指标从每单释放时刻起算。

每个种子固定 60 单订单池、8 个障碍池；所有普通订单端点在全部障碍及 30m 缓冲之外。原四障碍为前缀，另四障碍随机但不与其他缓冲区或站点重叠。增减订单、障碍取池前缀；机队编号及交替归属站点固定。主矩阵见[实验设计](graduation-experiment-matrix.md)。

生成器版本 `graduation-pools-v1`，数据集格式 `graduation-dataset-v1`。完整场景仍使用工作台 `delivery-scenario-v1`，输入指纹仍由同一个 `fingerprint()` 计算。载入时校验输入字节、指纹、编号唯一、覆盖完整，以及输入是否来自其冻结池和配置；绝不以“同种子”代替内容校验。

`backend/delivery_evaluation.py` 是网页与离线批量共享的同时下单评估入口，内部复用 `DeliveryRun`，没有新增另一套派单公式。`backend/delivery_workbench.py` 保留原导入位置兼容，已有 API、两策略顺序及输出格式不变。

## 输出

| 文件或目录 | 内容 |
|---|---|
| `manifest.json` | 状态、版本、开始结束时间、策略、源码哈希、环境依赖、Git 状态、逐运行清单和归档文件哈希 |
| `source/` | 本次实际 Python 源码、后端测试和依赖声明快照；含工作区未提交实现，不只依赖 Git 提交号 |
| `inputs/` | 池、220 份场景、矩阵和完整性索引 |
| `runs/` | 440 份运行；逐单原因、候选、路径、时间、结果哈希及错误详情 |
| `analysis.json` | 可从原始运行重新计算的完整统计 |
| `run_metrics.csv` | 逐种子指标 |
| `summary.csv` | 每配置/策略/指标的均值、样本标准差、有效与缺失数 |
| `paired_differences.csv` | 同输入两策略差值、共同送达子集与独有服务数量 |
| `paired_summary.csv` | 差值均值、标准差、种子 bootstrap 区间和更好/持平/更差计数 |
| `report.md` | 人可读报告、指标解释与限制 |
| `verification.json` | 独立归档核验结果；只有实际核验通过才生成 PASSED |

结果包含最近 200 条运行事件快照；完整任务、逐单原因和航线另保存在计划及订单中，不能将截取的事件窗口称为完整事件日志。`evaluation_wall_seconds` 包括评估、核验以及启用后的重复计算，不是单次派单耗时；本批次不报告派单耗时比较。

## 失败与证据

业务不可行仍是正常运行结果，保留拒单原因；代码异常、约束核验失败或重复不一致标记为失败，不能伪装成业务拒单。失败运行不计入正常样本，报告明确失败数量和缺失配对；整个批次存在失败则不标记成功。运行中断保留清单与已写记录，复跑使用新批次目录。

独立核验覆盖输入与结果绑定、订单顺序、任务去重、全部受理订单送达、指标分母、时间统计、载重、储备电量、充电连续性、同机不重叠、站点往返、取送点经过、路线长度、速度/停留时间及障碍缓冲。它不能证明模型符合现实，也不验证多机之间的时空避碰。

首轮 `baseline-ab-20261018-01` 保留为失败记录：核验器曾对不同求和顺序的平均时间做严格相等检查，产生约 10⁻¹³ 秒的舍入差异误报。修复后用同一批冻结输入运行 `baseline-ab-20261018-02`；修正没有改动调度算法或场景。平均时间核验使用相对容差 10⁻¹²、绝对容差 10⁻⁸ 秒，另有回归测试确保 0.01 秒错误仍被检出。

已验证批次及后续状态见[毕设进度与证据](graduation-progress.md)。
