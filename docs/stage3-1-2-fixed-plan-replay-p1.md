# 任务28：3.1.2-FR2 固定计划重演 P1 同机连续任务链

日期：2026-10-28。版本 `fixed-plan-replay-p1-v1`。本轮仍为阶段3.1的独立合成研究，不接入正式配送运行、真实历史或浏览器控制。

**P1已实现一个站点、两架无人机、每机1–2项固定任务的全链执行。COMPLETE是执行结束，不等于避让约束满足，更不等于真实历史可行或真实飞行安全。旧3.1.2的UNVERIFIED结果未改变。**

## 1. P0审计与最小改动

审计了任务26资源协议、P0交付、执行器、P0合成夹具、固定重演接口草案、旧可执行性评估器、3.1.1错峰及现有轨迹检测、充电预约和距离能耗实现。

| 可复用的事实 | P1需要补齐的状态 |
|---|---|
| P0明确取货30秒、起飞资源、首次运动、交付30秒、到站、降落、周转和READY | 同机必须以真实完成的前一任务事件为下一任务门禁，不能只看return_at |
| P0稳定事件堆、半开区间、多池原子申请和body互斥 | 任务间等待不再每任务独占至窗口末端，需在任务链内保持连续占位并衔接充电 |
| P0用每任务独立初始电量计算单任务轨迹 | P1每机只初始化一次；逐事件推进距离、电量、充电增益，下一单继承实际结果 |
| Task26是独立切点容量参考，不是动态执行器 | 拟执行表与成功申请产生的实际表分别核对；另用手写窗口作为独立真值 |
| 3.1.1延迟平移不执行任务链；旧评估器非空链UNVERIFIED | P1只接受完整、版本化、显式固定任务时刻，不把旧候选自动迁移成执行计划 |

新增文件：

- `backend/fixed_plan_replay_p1.py`：P1校验、任务链动作编译、独立时钟和持久机体状态、全链检测与结果。
- `experiments/fixed_plan_p1_fixtures.py`：16组独立合成配置和手写算术预期。
- `experiments/run_fixed_plan_p1.py`：隔离证据、重复测量、输入不变性与显式候选修订对照。
- `backend/tests/test_fixed_plan_replay_p1.py`：26项新增测试。
- 本报告和新的任务28输出目录。

**未修改P0文件。** 新入口仅在明确收到旧P0格式时直接调用原P0接口，结果逐字典一致；P1格式缺链不会退回P0执行。复用P0纯位置/距离、单任务里程碑和验证助手；不执行P0按单任务生成的地面预约或电量初始化，不改正式调度器。

## 2. 输入协议和支持范围

```python
from backend.fixed_plan_replay_p1 import evaluate_fixed_plan
result = evaluate_fixed_plan(plan, candidate, resource_model, limits=None)
```

P1格式：`mozi-fixed-plan-p1-v1`；候选格式：`mozi-fixed-plan-candidate-p1-v1`。完整样本在本轮每个`*-input.json`，并非生产ScenarioDocument格式。

范围：一个声明的合成站点、两架无人机，P1原生模式总共3–4个任务、每机1–2项且至少一机有两项；旧两机各一项由原P0模式处理。一个任务对应一个不可变订单、无人机和唯一attempt。无故障、动态提交、重新派单、航路规划和真实历史转换。

继承P0字段：场景ID/version、种子、显式合成来源、WGS84度/椭球高度米、0起点仿真秒窗口、检测配置、初始机队、全部订单、固定空间节点、服务与起降/周转时长、资源库存和共享关系、固定归属及指纹。

P1补充/变化：

| 字段 | 规则 |
|---|---|
| task_order | 每机完整顺序，必须与所有tasks恰好一一覆盖；不能漏掉第二任务 |
| predecessor_id / successors | 首项无前驱，第二项精确指向同机首项；循环、跨机或错误前驱拒绝 |
| orders.release_at | 全部静态释放时刻预先给定；不是动态接单，执行到该时刻只登记ORDER_RELEASE |
| drone.battery_percent | 每架机仅一个初始值；任务中不得携带“重新初始化电量”字段 |
| task.charge | 原固定计划的完整充电窗口或显式null；不能默认自动充电 |
| timing_policy | 必须为EXPLICIT_PER_TASK_DELAY_AND_CHARGE_NO_AUTO_PROPAGATION |
| wait_seconds_by_task | 全部任务的显式0–120秒偏移，新起点=原task_start+该项偏移 |
| charge_windows_by_task | 候选全部任务的显式充电窗口/null；若修改，必须成为候选输入的一部分 |
| change_reasons_by_task | 每项变化的作者说明，随候选指纹保存；不是执行器自动生成的“修复” |

绑定验证覆盖原计划、候选、空间节点、完整分配与资源指纹。未知来源、缺参数、缺链、断点/缺节点和错误前驱返回UNVERIFIED；超范围不简化为单任务。资源库存只允许空的输入活动/预约数组，由动作编译生成，不信任输入预期预约。

## 3. 固定时刻、任务链与因果门禁

每项任务的服务、航行、降落和周转里程碑先由P0纯规则计算；完整固定时间表随后检查：

1. 当前task_start不能早于前任务turnaround_complete。
2. 当前任务有充电时，charge.start不能早于前任务周转完成；charge.end不能晚于当前固定task_start。
3. 前任务ready_at为其周转完成时刻，或其后显式准备给下一项任务的charging_complete时刻。
4. 不满足时在`FIXED_TIMETABLE_PRECHECK`明确FAILED，不构造负时长等待、不移晚任务、不生成虚假的候选执行轨迹。此类结果是时间表拒绝证据，不声称候选第一任务实际执行完成。

合法表进入执行后，每次TASK_START还核验**已实际发生**的前驱送达→返站→降落→周转事件，charging_complete记录、当前READY phase和普通地面占用；以及订单已释放、载重和同一停留点的坐标连续性。gate记录实际phase、电量、returned/landed/completed/charged证据。

同刻顺序版本化为：释放0 → 周转完成5 → 静态订单释放8 → 充电完成10 → READY12 → 原子取得资源20 → 降落完成25 → 充电开始30 → 任务/服务/飞行里程碑40–46 → 采样100。再按task_id及稳定序号排序。

这个顺序允许恰在周转完成时刻准备下一任务；也允许充电结束、释放C、取得W、READY与下一TASK_START在同一时刻形成无正时长重叠的交接。没有用Python字典偶然顺序或真实时钟决定任务归属。

## 4. 原候选与显式新版候选

`fixed_too_early`与`explicit_successor`共用**完全相同的冻结plan和资源指纹**，基准执行结果相等：

- 原任务1：10开始、111到站、112降落完成、113周转完成。
- 原任务2：固定113开始，基准合法。
- 原候选只给任务1等待2秒：前任务115才准备好，任务2仍113开始，FAILED。
- 新版候选显式给任务2也声明2秒偏移：115开始，COMPLETE；没有执行器自动传播。

同一plan指纹为 `b206fad81ade7be79a1eefb3216dff24fa4aba8e037ef16341b6c7d4aac7be19`。不同候选指纹、相等基准及自动传播=false保存在`explicit-revision-evidence.json`。两任务各偏移2秒，其“总声明偏移”是4秒，**不是额外地面等待量4秒的独立证明**，不能对因果传播重复计费。

## 5. 跨任务电量、充电与资源

沿用原模型：1.5个百分点/km、返站储备25%、充电0.2个百分点/秒、静止非充电无额外距离耗电；不计算Wh、待机功率或真实电池效率。

每架机一份长期状态：battery、累计distance/drain/gain、active_task、context_task、phase、charging。每次事件时间推进，先用当前实际任务的连续运动计算新增路程并扣电，再按实际CHARGING阶段持续时间增加电量。TASK_START只更换当前任务和任务内路程计数，不改电量。

每次TAKEOFF检查当前电量−完整往返耗电≥25%；RETURN再次检查实际值。充电采用已有满充口径：开始时用**实际继承电量**计算 `(100-current)/0.2`，与锁定时长核对。时长不符失败，不补满、不缩短/延长，不自动预约。

全链输出 `initial+charged-drain-final` 守恒误差。主例A：50→49.4→48.8%，800米；B：50→49.4%，400米。浮点误差约4.3e-14个百分点，未把任务2重置到50%。

资源动作从链语义产生：

- 首次起飞前的等待/必要充电、起飞占用、返站降落；
- 从降落完成持续到下一任务起飞，或持续到下一充电开始的普通地面占位；
- 明确充电及充电后的等待；
- 最后降落后一直停留到分析窗口末端。

普通等待可连续跨越上一任务周转、READY与下一任务取货服务；这是同一机体连续占位，不是两项任务重复预约。同机空中/充电/等待/起降不并行；起飞和降落资源依规则释放，不能把return_at当空闲。

保留多池原子申请：任何池不足都整项拒绝，不产生半成功占用。台账含事件、预约、机/任务/站点/池、申请/释放、前后占用及容量；中断后未释放资源如实保留。完整拟执行表和实际成功取得表分别交给任务26参考器，另有手工窗口对照。窗口末端闭合台账不代表无人机物理离开，也不证明窗口外站点空置。

## 6. 手工时间表与真值

全部是显式合成模型，沿用P0的一个虚拟站点、两处不同停留点及固定椭球高度100米，非真实站点测量。T/L/W/C/PAD均为明确容量；正常例共享PAD=2，基准与候选均资源合法。30秒取货、1秒起飞、往返各20秒、30秒交付、1秒降落、1秒周转。

主例A2固定130开始；候选仅A1等待2秒，第二项不自动后移：

| 里程碑（仿真秒） | A1基准 | A1候选 | A2基准和候选 |
|---|---:|---:|---:|
| 任务/取货开始 | 10 | 12 | 130 |
| 起飞资源开始 | 40 | 42 | 160 |
| 首次空中运动 | 41 | 43 | 161 |
| 到投递点 | 61 | 63 | 181 |
| 已送达 | 91 | 93 | 211 |
| 到站 | 111 | 113 | 231 |
| 降落完成 | 112 | 114 | 232 |
| 周转完成/READY | 113 | 115 | 233 |

候选A地面表：W[0,42)、T[42,43)、L[113,114)、W[114,160)、T[160,161)、L[231,232)、W[232,280)。B保持W[0,40)、T[40,41)、L[111,112)、W[112,280)。该手写表与实际预约完全一致。全链准时3/3，资源参考PASS。

充电主例A初始26.1%，首任务400m后25.5%，第二任务若不充电返站仅24.9%，在第二次起飞时明确失败。合法充电例：

| 检查点 | 基准 | 显式候选 |
|---|---:|---:|
| A1周转完成 | 113 | 115 |
| 充电开始 | 113 | 115 |
| 满充时长（秒） | 372.5 | 372.5 |
| 充电完成 / A2固定开始 | 485.5 | 487.5 |
| A2送达 | 566.5 | 568.5 |
| A2返站 | 586.5 | 588.5 |
| A2降落完成 | 587.5 | 589.5 |
| A2周转完成/READY | 588.5 | 590.5 |
| A2起飞/返站电量 | 100% / 99.4% | 100% / 99.4% |

守恒：26.1+74.5−1.2=99.4个百分点。窗口650秒。候选的充电开始115和A2起点487.5都是作者显式输入，不是运行时找出的最早可行值。充电从W切换C，满充后从C切换W，半开边界没有同机重复占位。

独立预期由夹具中的数值和人工算术编写，没有调用执行器生成预期答案。任务26参考检查和实际执行之间还断言全部活动覆盖、时刻、claims结果和守恒。

## 7. 全链轨迹、冲突与UNKNOWN

使用原检测器与相同配置：水平10m、垂直5m、最大采样间隔5秒、连续性速度保护200m/s。未修改阈值。

保留全部有效运动节点，增加全部执行/释放/充电/任务变化时间点及最多5秒的网格检查点；没有删事件或降低采样。每帧保留实际task/order/attempt、业务phase、电量、累计路程及所有订单状态。

解析轨迹使用与P0相同的连续运动phase/run签名，P1在检测输入中将订单/attempt关联留空；**原始执行帧仍保留这些标识**。原因是本合成执行模型已逐事件证明同机交接位于同一停留点、运动连续且无故障/缺口，任务标识变化不是物理瞬移。没有给真实历史改标签或忽略历史断点；不支持的数据在进入执行前拒绝。检测器速度保护如仍报告unknown，将返回UNVERIFIED，不视为安全。

| 对照案例 | 接近事件基准→候选 | 新事件 | unknown设备对秒变化 | 准时订单 |
|---|---:|---:|---:|---|
| chain | 2→0 | 0 | 0→0 | 3/3→3/3 |
| explicit_successor | 2→0 | 0 | 0→0 | 3/3→3/3 |
| charging | 2→0 | 0 | 0→0 | 3/3→3/3 |
| second_late | 2→0 | 0 | 0→0 | 3/3→2/3，FAILED |
| new_second_conflict | 2→2 | 2 | 0→0 | 4/4→4/4，执行COMPLETE但避让约束不满足 |

主例接近持续时间2.828382630设备对秒→0。新增冲突例：A2基准113开始、B2基准115开始，本来错开；新版候选A2也推迟至115，与B2同时通过，第一项旧冲突消失、第二项产生2个新事件。设备对仍为A/B，`new_event_pairs=[]`不代表没有新事件；按同对且时间区间重叠进行事件对应，`new_event_count=2`才是这里的结论。

另有两机均两任务且第二项保持错开的成功单测，全部4单送达、两机末电量48.8%、全链无冲突无unknown。它不是20机压力实验。

## 8. 结果状态与边界场景

结果独立保留baseline/candidate、COMPLETE/FAILED/UNVERIFIED/ABORTED、实际订单结果与子约束摘要。根status指候选执行。摘要分别报告时间、储备、资源、轨迹覆盖、proximity、unknown时间、固定归属及送达分母；`declared_model_constraints_satisfied`还要求无接近、无unknown且所有必要检查满足。

| 合成案例 | 结果 | 独立预期依据 |
|---|---|---|
| chain | COMPLETE | A两单50→49.4→48.8，第二单130开始，前单115已准备好 |
| fixed_too_early | FAILED | 候选第二单113早于前单115；不执行负时长时间表 |
| explicit_successor | COMPLETE | 同一plan，新候选第二项显式115开始 |
| landing_not_clear | FAILED | 111到站不等于112降落、113周转完成；不能111开始下一单 |
| second_low_battery | FAILED | 第二项继承25.5%，返站需24.9%，不是初始化50% |
| charging | COMPLETE | 明确372.5秒充电及完整资源衔接 |
| charge_contention | FAILED | A/B在113申请C，容量1，第二个原子请求失败 |
| charge_too_early | FAILED | 延迟后周转115才完成，原充电113不合法；不自动挪晚 |
| bad_charge_duration | FAILED | 实际电量需372.5秒，却锁定372秒；不补足或重置电量 |
| order_unreleased | FAILED | A2固定130开始，订单140才释放；不等到140再执行 |
| second_late | FAILED | A2基准211≤212，候选213>212；仍保留3单DELIVERED，只有准时数下降 |
| new_second_conflict | COMPLETE | 任务链执行完，但第二项新冲突使proximity=FAIL、接受标志false |
| half_open | COMPLETE | 113周转→READY→下一TASK_START的稳定顺序；仍有基准接近，不称安全 |
| missing_successor | UNVERIFIED | 链清单声明第二项而任务数据缺失，不丢弃 |
| bad_predecessor | UNVERIFIED | 跨机错误前驱 |
| cycle | UNVERIFIED | 同机循环或不符完整链序列 |

16组矩阵，5 COMPLETE、8 FAILED、3 UNVERIFIED；另有预算ABORTED单测。失败中途不生成虚假完成轨迹，未释放资源和最终物理/电量状态保留。没有完整基准/候选轨迹时，comparison=null，不用0冒充检测结论。

## 9. 确定性、性能与资源测量

每场景3次普通计时，另1次tracemalloc测量，共64次比较调用；每个支持的调用内部独立执行原始与候选，不共享运行状态。四次结果字典相等，输入SHA不变。测量值单独存储，不加入确定性结果。

Windows 10.0.26200、AMD64 Family25 Model116、Python3.11.9；environment.json记录方法。墙钟是perf_counter实际耗时，不是仿真秒；tracemalloc只表示Python分配峰值。进程RSS/峰值RSS、浏览器内存和绘制频率未测量。

| 案例 | 中位墙钟ms（三次范围） | Python峰值KiB | 基准/候选事件数 | 候选完整轨迹点 | 池级取得/释放 |
|---|---|---:|---|---:|---|
| chain | 11.266（11.164–12.153） | 997.34 | 126/132 | 150 | 17/17 |
| explicit_successor | 12.066（11.625–12.856） | 950.93 | 126/132 | 150 | 17/17 |
| charging | 20.104（19.748–20.453） | 1800.73 | 208/214 | 302 | 19/19 |
| new_second_conflict | 12.377（12.295–13.281） | 991.72 | 148/149 | 150 | 22/22 |
| second_late | 11.423（10.853–11.549） | 1005.06 | 126/133 | 152 | 17/17 |
| second_low_battery | 2.573（2.307–2.731） | 249.57 | 82/88 | 88，部分 | 14/11，部分 |

池级行数不等于原子动作次数：主例11项原子预约，每项可能claim多个池，共17条取得与17条释放。失败案例的低耗时不代表更好性能；其轨迹不完整，不参与完整避让效果比较。

预算沿用P0上限：3600仿真秒、每次执行10000事件/10000轨迹点、比较总墙钟30秒，只能收紧。超过ABORTED，不删轨迹或跳检测；墙钟为合作式中止，不是OS级强制资源隔离。窗口末端含已声明停留，所以主例分析时钟280，不把最后任务READY233或11ms墙钟混作同一指标。

## 10. 自动化回归与复现

新增26项P1测试，保留全部28项P0测试，并复测资源参考、旧可执行性、错峰和冲突检测。最终相关150项通过（2.046秒）；**完整后端542项通过，53.796秒**。这都是本轮最终源码重新执行的结果，不引用旧516项成绩。此前541/542项中间回归保留在其他日志，最终以backend-verified.txt为准。

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING='utf-8'
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_fixed_plan_replay_p1 backend.tests.test_fixed_plan_replay -v
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_fixed_plan_replay_p1 backend.tests.test_fixed_plan_replay backend.tests.test_resource_reference backend.tests.test_deconfliction_feasibility backend.tests.test_predeparture_delay backend.tests.test_trajectory_conflicts -v
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
backend\.venv\Scripts\python.exe -m experiments.run_fixed_plan_p1 --output logs/task28-repeat-new
```

输出目录必须不存在，脚本拒绝覆盖。seed记录冻结输入身份，没有随机行为；默认预算内事件顺序不依赖系统真实时间。只有预算触发中止使用墙钟，临界预算的中止点不作为业务确定性样本。

证据位于 `logs/task28-fixed-plan-p1-20261028-01/`：

- `final-results/*-input.json`：完整plan/candidate/资源和独立手写真值。
- `final-results/*-result.json`：每个事件、资源台账、全链轨迹、订单和检测原始证据。
- `final-results/summary.json`、`measurements.csv`：64次调用、原始计时、Python峰值、事件/轨迹量、状态及指纹。
- `final-results/explicit-revision-evidence.json`：相同冻结源与不同候选的对照。
- `targeted-verified.txt`、`backend-verified.txt`：最终回归日志。
- `protected-before.json`、`protection-final.json`、`artifact-manifest.json`：保护与交付SHA。

旧results/verified-results和中间日志仅为本轮过程记录，最终以final-results及上述verified测试日志为准。

## 11. 工程保护与真实性范围

本轮只新增上述离线文件和新的任务28目录，没有修改正式DeliveryRun、三种策略、故障恢复、Station、历史轨迹、SQLite、环境或代理；没有新增实时API，没有操作/重启8001、8002或其他服务。

保护集合包含159个既有SQLite、6个环境/代理文件、P0全部源码/报告及27个任务27原始输入/结果JSON等，共212个文件；**最终SHA全部不变，差异列表为空**，见protection-final.json。旧评估器再运行仍UNVERIFIED，不接收P1标志、不写回FEASIBLE。

前端未修改，**本轮未执行前端build、lint、test或浏览器验收**，不引用旧前端成绩。

## 12. 未解决边界与P2最小建议

仍未支持：每机三项以上、20机、动态订单提交、故障恢复链、跨站、部分充电模型、真实停机位几何、未知站点容量、真实轨迹适配、真实功率/Wh、升降动力学、真实飞行安全。固定高度、起降占用期间静止和满充是显式合成模型假设。

P1依赖P0少量纯函数的当前语义，尚未重构公共执行框架；未来更改这些助手需同时跑P0/P1全部回归。合成来源标签和完整性声明不是现实证据认证；任务链越长，外部历史适配与证据验证越重要。

P2最小建议：仍在独立固定计划模式，将链长小幅扩展为三任务并给出显式依赖/充电/候选修订证据；优先把同机串行状态、连续占位和能量守恒归纳为通用不变量，保留本轮严格时刻拒绝规则。不要先接入实时调度、其他避让策略或AI Agent，也不要把自动传播的新表冒充原表成功。
