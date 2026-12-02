# 任务29：3.1.2-FR3 固定计划重演 P2 多无人机多任务验证

日期：2026-10-28。执行版本 `fixed-plan-replay-p2-v1`。

**已完成单站3–5机、每机1–2项固定任务的独立合成执行和验证。未修改实时配送系统，未验收20机固定重演。COMPLETE仅表示本合成模型执行结束，不等于避让约束满足、真实历史可行或真实飞行安全。**

## 1. P1审计和最小修改

检查了P0/P1交付、任务26资源协议、`fixed_plan_replay.py`、`fixed_plan_replay_p1.py`、旧可执行性评估器、夹具/测试、充电队列和实际检测模块 `algorithms/trajectory_conflicts.py`。

| 审计项 | 代码确认 |
|---|---|
| 数量门禁 | P1校验固定两机、最多四任务且至少一项链；不能直接作为P2协议入口 |
| 隐式两机假设 | 轨迹预算两处写为乘/除2；扩容后必须按实际机数核算，不能漏算内存/输出量 |
| 事件时钟 | 所有机共享一个堆；时间、优先级、task_id、稳定序号排序；适用于多机，不需要新调度器 |
| 资源 | 单站全局used/active计数，body按无人机ID互斥，多池原子取得；不是每机独立容量 |
| 状态和能量 | 每机独立长期状态及任务内路程增量，无固定索引；无任务间电量重置 |
| 检测 | 现有检测器按全部ID组合遍历，支持2–20条轨迹；P1完整链后调用，失败不会送入不完整轨迹 |
| 身份与输入顺序 | P1原始数组顺序进入指纹；P2需要单独规范集合顺序，不能改变旧协议结果 |

改动共6个文件：

1. **修改** `backend/fixed_plan_replay_p1.py`：私有校验增加默认不启用的版本/数量profile；采样预算改用`len(drones)`；执行函数增加可选scope和计时侧通道。默认P1的条件、结果和错误语义不变，不重写状态机。
2. **新增** `backend/fixed_plan_replay_p2.py`：P2版本入口、集合规范化、3–5机profile、旧版本分发、覆盖状态及比较结果。
3. **新增** `experiments/fixed_plan_p2_fixtures.py`：22组合成输入、独立手算预期、容量见证。
4. **新增** `experiments/run_fixed_plan_p2.py`：有界重复、计时/内存、独立真值核对和输出。
5. **新增** `backend/tests/test_fixed_plan_replay_p2.py`：28项测试。
6. 本报告。

没有复制出另一套P2运动/电池/任务状态机。原P0文件、正式DeliveryRun/三策略/故障恢复/Station/检测器均未修改。共享P1的准确补丁保存在`shared-p1.diff`，不把计划内源码变化说成“所有文件未变”。

## 2. 版本协议与兼容

```python
from backend.fixed_plan_replay_p2 import evaluate_fixed_plan
result = evaluate_fixed_plan(plan, candidate, resource_model, limits=None)

# 可选性能侧通道；数值不会进入result、事件ID或结果指纹
measurements = {}
result = evaluate_fixed_plan(plan, candidate, resource_model,
                            measurements=measurements)
```

P2 plan格式 `mozi-fixed-plan-p2-v1`，候选格式 `mozi-fixed-plan-candidate-p2-v1`。沿用P1的完整字段：不可变机/单/attempt、逐机完整任务顺序、前驱/后继、原始空间节点、固定开始时刻、逐任务等待向量、锁定充电窗口、候选变化原因、资源库存/claims/共享关系和所有指纹。

P2原生仅接受：一个明确合成站点、3–5机、每机1–2任务、总共3–10项、无故障和动态输入。每项必须唯一归属；全部清单必须覆盖一致。P0/P1格式明确分发到各自原入口，不改旧版本身份或重解释旧计划。P2格式的两机、六机、多站、第三任务或缺链不会被截断后执行。

原有29份存档研究输出（P0的13份、P1的16份）与本轮重新运行结果的规范JSON摘要全部相等，见`legacy-compatibility.json`。另有不依赖日志目录的29夹具版本分发测试，以及全部28项P0和26项P1原有回归测试。

## 3. 集合顺序规范化与稳定ID

规范版本 `id-sets-v1-sequences-preserved`。P2深复制输入后只规范**无序集合**：

- drones/orders/tasks按id；assignments按task_id；
- 站点按id、每类claims按pool_id；
- 无向动作关系的a/b规范为有序对，关系行及shared_pool_ids排序；
- 普通字典键在既有digest中排序。

**不排序**逐机task_order、successors或motion_knots，不去重、不填缺失记录，也不自动重签指纹。指纹按规范化后的完整plan/candidate/resources计算；研究夹具的bind明确生成这些指纹，执行API只校验，不修复错误绑定。

因此反转机/单/任务/分配集合、字典键、claims或无向关系的表达顺序后，trial_id、事件ID和完整结果字典相同。反转任务链或空间节点属于语义改变，明确拒绝，不能被排序“修好”。原P0/P1继续保持原来的指纹规则。

## 4. 多机时钟与失败处理

直接复用P1同一时钟和稳定队列：资源释放0 → 周转完成5 → 静态订单释放8 → 充电完成10 → READY12 → 多池取得20 → 降落完成25 → 充电开始30 → 任务/服务/飞行40–46 → 采样100。相同时间和优先级再由task_id及稳定序号决定，不依赖字典遍历。

所有机按同一仿真时间推进，各自继承实际位置、路程、电量和充电状态。不会换机、换站、重新派单或静默推迟任务。

失败政策：

- 负因果时间表在`FIXED_TIMETABLE_PRECHECK`失败，标为NOT_EXECUTED，不声称候选已经飞过第一单。
- 容量、身体互斥、电量、释放时刻等致命失败，**停止这一组完整机队执行**，保留该时刻以前所有合法事件、最终物理状态、未释放资源及失败申请；不继续补出其他无人机的未来轨迹。
- 迟到仍保留真实模型DELIVERED事实；它是方案约束失败而非飞行致命错误，记录FAILED并依固定表继续返站及仍合法的后续任务，以形成完整证据，不重复统计送达。
- 原始与候选彼此独立；一组失败不污染另一组。
- 超出时间、事件、点数或墙钟预算返回ABORTED，不删轨迹后称成功。

每组coverage_status区分FULL/PARTIAL/NOT_EXECUTED。FULL仅表示已记录整个窗口；仍可能存在检测unknown或接近事件。PARTIAL和NOT_EXECUTED不进入全程检测；comparison=null，冲突和unknown指标为null而不是0。

## 5. 全机队资源台账与独立参考

资源键是同一站点的pool_id，全机队统一累加；各无人机body状态独立。每个动作的所有claims先整体检查，全部够用才一起取得；任一失败各池after保持before，不允许部分成功后继续飞行。

覆盖T/L/W/C、共享PAD和共享GROUND。普通等待包括取货、周转、任务间空档与末段停留。充电作为单独身体动作，不能同时重复登记普通等待；需要共享地面空间时由同一动作多池claim表达。

保留Task26半开区间 `[start,end)`。先检查完整拟执行表，再将逐事件实际成功取得的预约与完整清单交给独立参考器核对；手工窗口和超载见证另行断言，不用执行结果生成自己的真值。

代表性手工见证：

| 场景 | 容量与时间表 | 结果 |
|---|---|---|
| 三机同刻起飞 | T容量1，三项[40,41)，完整表占用3；A成功后B申请被原子拒绝 | FAILED |
| 起降竞争 | A降落[111,112)，B起飞[111,112)，共享PAD=1 | FAILED |
| 半开交接 | A降落[111,112)，B起飞[112,113)，PAD=1 | COMPLETE，112秒1→0→1 |
| 三机等待 | W容量2，三机[0,40)，第三架0秒被拒绝 | FAILED |
| 充电/等待共地面 | A充电[0,1)，B/C等待；W/C各够，GROUND容量1，占用3 | FAILED |
| 双链充电竞争 | A2/B2预约[113,485.5)，C容量1 | FAILED，B2未部分取得 |
| 周转后跨机交接 | B占唯一C[112,113)，A周转113完成后占C[113,485.5) | COMPLETE，同刻先释放后取得 |

最后一例同时核验W交接：113秒A释放W使2→1，B取得W使1→2；C则B释放1→0、A取得0→1。不是把充电位当作起飞或普通等待容量。

## 6. 跨任务时间、电量和守恒

保持原口径：每个往返400m，10m/s，固定高度；1.5个百分点/km、储备25%、充电0.2个百分点/秒、取货/交付各30秒、起飞/降落/周转各1秒。无Wh和未验证待机功率。

原始任务start=10：首次运动41、送达91、到站111、降落112、周转113。A1候选等待2秒后为43/93/113/114/115。A2固定130，首次运动161、送达211、到站231、降落232、周转233，不因A1等待而自动后移。每架两单：50→49.4→48.8%，总800m；其余单任务机50→49.4%，互不覆盖电量。

低电量例A初始26.1%，首单返站25.5%，第二单预计24.9%低于储备，在160秒第二次起飞前FAILED；其他机此前完成的事件仍保留，但没有完整机队安全结论。

合法充电例A首单返站25.5%，基准充电[113,485.5)；候选明确改为[115,487.5)，A2固定开始也显式后移至487.5。第二单送达568.5、到站588.5、降落589.5、周转590.5，返站99.4%。守恒为26.1+74.5−1.2=99.4，B/C未被充值。没有执行器寻找更早资源或修改窗口。

同源候选对照`too_early`/`explicit_fix`共用相同plan指纹和相等基准：A2原始固定113；仅A1延迟导致前任务115才READY，原候选失败；新版候选显式给A2等待2秒才执行成功。证据在`explicit-revision-evidence.json`。逐任务偏移之和不是不重复的地面等待代价，未将因果传播重复计费。

订单release在输入中预先完整声明，不是动态接单；130固定开始而140才释放会直接失败。deadline案例A2基准211≤212，候选213>212，四单仍DELIVERED，但准时4→3，约束FAILED。

## 7. 全机队检测和第三机新冲突

复用原检测器，不改水平10m、垂直5m、最大间隔5秒或unknown规则；普通场景速度保护200m/s。3、4、5机分别检查3、6、10个无序设备对，`prefilter=False`。完整链的每个有效原始运动节点、业务事件和最多5秒网格点均保留，未删事件或降低采样。

沿用P1的派生解析连续签名：实际帧保留task/order/attempt、phase及全部订单状态，检测输入只表达已被显式合成模型证明的连续物理运动。故障、缺口或非法任务交接没有被改标签后带入检测；未支持输入在执行前拒绝。

| 场景 | 原始→候选事件 | 新增 | unknown设备对秒 | 接受标志 |
|---|---:|---:|---:|---|
| three_single / three_chain | 0→0 | 0 | 0→0 | true |
| four_double / five_double | 0→0 | 0 | 0→0 | true |
| crossing_clear | 2→0 | 0 | 0→0 | true |
| third_new_conflict | 2→1 | 1 | 0→0 | false |
| unknown保护边界 | 0→0 | 0 | 128→128 | false，UNVERIFIED |

第三机真值为显式合成几何：A=(-100,0)→(100,0)，B=(0,-100)→(0,100)，C=(-120,-8)→(80,-8)，速度10m/s，往返各20秒。A/B同时通过产生去返两事件；A延迟2秒后A/B分离约14.14m，但A/C出程位置对齐、相差8m，产生新事件。

实际检测：A/C新事件约 `[42.400026244,61.599973756]`，最小水平距离8.000126m，包含原始WGS84括点、插值比例、时间和ENU距离证据。原A/B两事件消失不代表候选可接受。每个结果JSON保存全部设备对、原始/候选事件及unknown；没有用只看A/B的结果替代全机队检测。

unknown案例故意把既有速度保护设为恰好10m/s：高度100m的ENU弦长速度与局部平面10m/s略有差异，保护器标记无法判定；这不是修改检测器放宽条件。全窗口都有记录但部分区间不可判定，不能用0事件证明安全。真实历史缺乏独立真值，不在本轮得出任何真实检测准确率。

## 8. 独立真值矩阵与结果

所有容量、时长、坐标均为**合成模型假设**。平行安全场景使用间隔1000m的航线，明确大于10m阈值；单站是一个声明的逻辑资源组，5机停留点可跨4km，用于隔离可人工核算的几何条件，**不是实测机场布局，也未证明真实站点几何可执行**。

| 案例 | 机/任务 | 预期及实际结果 |
|---|---|---|
| three_single | 3/3 | COMPLETE |
| three_chain | 3/4 | COMPLETE |
| four_double | 4/8 | COMPLETE |
| five_double | 5/10 | COMPLETE，全部10单和10设备对 |
| crossing_clear | 3/3 | COMPLETE，2→0事件 |
| takeoff_capacity | 3/3 | FAILED，40秒T超载 |
| landing_pad | 3/3 | FAILED，111秒PAD竞争 |
| waiting_capacity | 3/3 | FAILED，0秒W不足 |
| shared_ground | 3/3 | FAILED，0秒GROUND不足 |
| half_open | 3/3 | COMPLETE，112秒PAD边界 |
| charging | 3/4 | COMPLETE，能量连续且明确充电 |
| charge_contention | 3/5 | FAILED，113秒C竞争 |
| turnaround_handoff | 3/4 | COMPLETE，113秒C/W跨机交接 |
| too_early | 3/4 | FAILED，固定时间表不合法 |
| explicit_fix | 3/4 | COMPLETE，同源新候选 |
| low_battery | 3/4 | FAILED，160秒第二任务储备不足 |
| deadline | 3/4 | FAILED，实际送达但迟到 |
| unreleased | 3/4 | FAILED，130秒订单未释放 |
| third_new_conflict | 3/3 | COMPLETE，但避让接受false |
| unknown | 3/3 | UNVERIFIED，unknown不强判安全 |
| missing_task | 声明3/4，缺一项 | UNVERIFIED，不截断 |
| wrong_owner | 3/4 | UNVERIFIED，链归属错误 |

最终22组，每组3次普通测量和1次单独tracemalloc调用，共88次比较调用；正常支持时每次内部独立执行原始和候选。10 COMPLETE、9 FAILED、3 UNVERIFIED，全部重复结果相等、输入SHA不变。预算ABORTED及超范围拒绝另有单测，不强行塞入成功样本。

预期由`fixed_plan_p2_fixtures.py`中的手写算术和见证确定，不调用执行器生成。中断/拒绝场景的完整检测预期为null，不能拿名义安全平行几何默认0冒充执行观测。

## 9. 性能与规模控制

Windows10.0.26200、AMD64 Family25 Model116、Python3.11.9；方法见environment.json。每组普通运行3次，以perf_counter计时；内存探针另运行第4次。执行耗时包括动作/资源/轨迹/检测；检测耗时只包围实际detect调用，不包括轨迹格式转换。

| 场景 | 机/任务 | 比较墙钟ms：中位（范围） | 候选执行ms | 候选检测ms | Python峰值KiB |
|---|---|---|---:|---:|---:|
| three_single | 3/3 | 16.541（15.753–17.955） | 7.846 | 5.516 | 1278.60 |
| three_chain | 3/4 | 17.731（17.330–18.299） | 8.733 | 6.114 | 1348.55 |
| four_double | 4/8 | 27.661（26.728–28.494） | 13.388 | 9.118 | 1922.54 |
| five_double | 5/10 | 38.847（38.138–40.113） | 19.873 | 13.340 | 2472.68 |
| charging | 3/4 | 46.636（46.456–46.984） | 23.724 | 17.072 | 2585.68 |
| third_new_conflict | 3/3 | 26.170（23.566–26.231） | 14.010 | 10.205 | 1244.02 |
| turnaround_handoff | 3/4 | 51.001（49.842–53.181） | 25.704 | 18.567 | 2641.41 |

比较墙钟包括输入规范/校验及基准+候选两个执行；候选单独计时不与比较总耗时混用。Python峰值是额外一次比较的tracemalloc分配峰值，不是RSS或进程峰值RSS；RSS、浏览器内存和渲染性能未测量。其他服务未停止，测量并非专用机器的严格CPU隔离测试。

| 场景 | 候选事件数 | 轨迹点总数 | 池级取得/释放 |
|---|---:|---:|---|
| three_single | 129 | 207 | 18/18 |
| three_chain | 152 | 225 | 23/23 |
| four_double | 223 | 300 | 44/44 |
| five_double | 260 | 375 | 55/55 |
| charging | 234 | 453 | 25/25 |
| turnaround_handoff | 240 | 453 | 27/27 |

池级记录不等于原子动作数；一项动作可同时请求PAD和T/L等多个池。原始三次候选执行/检测耗时、原子申请次数、失败部分轨迹、null指标均保留在JSON/CSV。失败的低耗时不作为性能改进。

沿用3600仿真秒、每次10000事件/10000轨迹点、比较墙钟30秒及参考器工作预算，只能收紧。采样预算按实际3–5机计算；5机375点不能因为旧“两机乘数”而在200点限额下错误通过。达到上限ABORTED，不削减数据。墙钟是合作式检查，不是OS级强制中止；该离线函数不是面向不可信大HTTP输入的服务。

3/3任务与5/10任务负载不同，不能据此给出纯机数扩展效率，也不能外推20机已验收。

## 10. 测试和复现

本轮新增28项P2测试。最终相关后端178项通过（3.954秒）；**完整后端570项通过，56.875秒**，见backend-final.txt。此前569项是本轮中间版本，未用旧542项成绩冒充本轮结果。

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING='utf-8'
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_fixed_plan_replay_p2 -v
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_fixed_plan_replay_p2 backend.tests.test_fixed_plan_replay_p1 backend.tests.test_fixed_plan_replay backend.tests.test_resource_reference backend.tests.test_deconfliction_feasibility backend.tests.test_predeparture_delay backend.tests.test_trajectory_conflicts -v
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
backend\.venv\Scripts\python.exe -m experiments.run_fixed_plan_p2 --output logs/task29-repeat-new
```

输出目录必须不存在，脚本拒绝覆盖。种子标记冻结输入，不产生随机扰动；真实时间只作为预算。临界预算中止点不计作确定性业务样本。

证据根：`logs/task29-fixed-plan-p2-20261028-01/`：

- `final-results/*-input.json`、`*-result.json`：完整输入、手写真值、事件/台账/坐标/能量/订单/检测证据。
- `final-results/summary.json`、`measurements.csv`：88次调用、全部原始计时及结果指纹。
- `final-results/explicit-revision-evidence.json`：同一冻结源和不同显式候选。
- `legacy-compatibility.json`：29个旧存档结果摘要一致性。
- `targeted-final.txt`、`backend-final.txt`：最终回归。
- `shared-p1.diff`、`fixed_plan_replay_p1.before.txt`：唯一既有源码修改的准确前后差异。
- `protected-before.json`、`protection-final.json`、`artifact-manifest.json`：保护、变化分类和交付SHA。

早期results和中间日志仅为过程记录，最终以final-results、final测试日志为准。

## 11. 数据、配置和服务保护

本轮受保护集合251个文件：包含159个既有SQLite、6个环境/代理文件、正式核心与既有研究代码、P0/P1夹具及原始JSON证据。最终250个文件SHA不变，P1共享助手是唯一计划内变更，意外差异为0；数据库与环境/代理内容全部未变。详见protection-final.json，不能声称P1源码本身未变。

没有修改旧实验、历史轨迹、数据库、正式运行状态和配置；没有启动、停止、重启或接管8001/8002及其他服务。所有执行使用独立内存与新的任务29目录。旧3.1.2评估器没有接入P2，其UNVERIFIED不会自动提升为FEASIBLE。

前端未修改，**本轮未执行前端build、lint、test或浏览器验收**。这是离线固定执行容量验证，不是Cesium绘制容量验收。

## 12. 仍未支持与20机前置条件

仍未支持：6–20机P2原生输入、多站、每机三任务以上、故障和动态订单、自动任务传播、速度/高度/航线避让、真实资源几何、真实功率和升降动力学、AI Agent。单站资源组和位置信息只是显式假设，未认证真实设施。

后续20机多任务扩展至少需要：

1. 继续在独立研究协议分阶段验证更大机队，覆盖全部190设备对；不能只放开数字门禁。
2. 设计有独立真值的高并发容量/充电/任务链失败样本，保留本轮固定时刻和全局停止规则。
3. 按真实机数、任务数、窗口重核事件/点数/内存及参考器/检测器工作预算，超过时明确ABORTED。
4. 测量更多重复、Python分配和进程RSS，评估全量轨迹、订单状态和事件证据的增长。
5. 再次核对P0/P1/P2语义、输入顺序不变性和历史数据保护；若接入前端另做浏览器验收。

本轮不实施上述扩展，不进入其他避让策略或AI Agent。结论仅为：在显式合成条件下，3–5机固定计划的共享资源、连续电量、任务因果及全部设备对检测已经形成可复核证据。
