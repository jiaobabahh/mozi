# 任务27：3.1.2-FR1 固定计划重演 P0

日期：2026-10-28。研究执行版本：`fixed-plan-replay-p0-v1`。

**已实现独立、内存内、确定性的合成固定计划执行器。没有接入 DeliveryRun、Station、实时 API 或历史库。COMPLETE 仅表示本 P0 模型执行完成；不代表旧评估器 FEASIBLE，也不代表真实飞行安全。**

## 1. 审计与时间语义

阅读了3.1.2与任务26交付记录、固定计划接口草案、完整资源真值配置、资源参考器，以及现有 `deconfliction_feasibility`、`predeparture_delay`、`trajectory_conflicts`、`city_delivery`、`delivery_runtime._route` 和充电预约代码。

| 既有事实 | P0处理 |
|---|---|
| `job.start/DEPARTED`是任务开始；站内取货可在此后静止服务30秒 | 不映射成物理起飞；新协议单列取货开始、服务完成、取得起飞资源和首次运动 |
| `pickup_at`是到达取货点，`depart_at`是取货服务完成 | P0仅支持取货点恰为已声明站内停留位置；先完成30秒服务，再占起飞资源 |
| `delivered_at`包括交付服务30秒；迟到仍可送达 | 保留DELIVERED事实，另将候选的硬时限检查记为失败 |
| `return_at`是路线回到站点，不是清场完成 | 分列station_arrival、landing_complete、turnaround_complete、ready_at |
| 3.1.1从证书departure_seq开始平移后缀，不保证该点是物理离地 | 本版候选必须显式声明 `TASK_START_BEFORE_PICKUP_SERVICE`；静止增加等待，任务开始及其后里程碑同量延迟，既定充电窗口不平移 |
| 旧3.1.2没有起降/等待模型，非空链仍未完整验证 | 不修改其聚合结果；旧 `all_existing_checks_pass` 再评估仍UNVERIFIED |
| Task26只是预约资源参考器 | 新执行器独立维护活动身体状态、多池占用和事件时钟；参考器不决定执行先后 |

**本轮没有把旧候选自动迁移为新模型。** 旧两秒合成例是90→92秒送达；本轮显式加入1秒起飞占用，新例是91→93秒，不将两者冒充同一次实验。旧格式、旧等待锚点或不绑定的候选均拒绝执行。

## 2. 文件与接口

新增：

- `backend/fixed_plan_replay.py`：唯一执行入口与P0协议校验、时钟、资源、状态、轨迹和检测调用。
- `experiments/fixed_plan_p0_fixtures.py`：13组合成输入及人工算术预期；没有调用执行器生成预期答案。
- `experiments/run_fixed_plan_p0.py`：隔离结果生成、三次重复计时、一次Python内存测量和输入不变性断言。
- `backend/tests/test_fixed_plan_replay.py`：新增独立自动化测试。
- 本报告；原始输入与结果见下述日志目录。

```python
from backend.fixed_plan_replay import evaluate_fixed_plan
result = evaluate_fixed_plan(plan, candidate, resource_model, limits=None)
```

返回独立baseline、candidate执行结果、指纹、固定归属、事件、资源台账、轨迹、订单、时限/电池/服务证据及全机队检测对照。根status指候选执行状态；基准的执行状态单独保留。如果基准资源违法而中途停止，不提供完整空中冲突效果对照（comparison=null），不能宣称避让改善。

## 3. 输入协议与范围门禁

`plan.format=mozi-fixed-plan-p0-v1`，候选格式 `mozi-fixed-plan-candidate-p0-v1`。草案仍是设计文档，本版是严格子协议，不把草案伪装成完整已实现能力。

| 输入 | 必需信息 |
|---|---|
| 版本/来源 | execution_version、scenario_id/version、整数seed、SYNTHETIC_TEST、合成假设说明 |
| 时间/空间 | 以0仿真秒为起点的有界window；WGS84经纬度（度）和椭球高度（米）；显式检测Config及其局部ENU原点 |
| 完整清单 | manifest_complete=true；一个站点、两机、两单、两次唯一attempt；每机完整task_order仅一项；successors=[]；无动态输入及故障 |
| 固定归属 | 按task_id规范排序的assignment列表及SHA；机/单/attempt唯一且覆盖完整 |
| 任务 | 独立task_start、站内home/pickup、dropoff、四个完整motion_knots、正起降/周转时长、30秒服务、charge=null或完整窗口 |
| 无人机/订单 | 速度、初始百分比电量、载重、重量、0秒释放、绝对deadline；没有默认“充足”值 |
| 执行模型 | 显式声明固定高度线性飞行、起降占用期间静止、等待池包含取货/周转/停留；现有距离耗电、储备和充电参数 |
| 资源 | 完整task26库存、四类多池claims、全部共享关系、容量及合成来源；输入预约和活动数组必须为空，不接受预先填好的预期预约冒充执行 |
| 候选 | 逐任务明确的0–120秒等待；原计划、轨迹、归属和资源模型指纹；明确等待锚点 |

默认硬预算：3600仿真秒、10000事件/每次执行、10000轨迹点/每次执行、比较总墙钟30秒。调用者只能收紧。墙钟只用于中止，不参与事件排序或任务选择。它是进程内合作式检查，不是OS内存/CPU隔离，不能保证中断单个原生库调用；本入口不是面向不可信HTTP大请求的服务。

缺失容量/时长、未知来源、断点/缺失轨迹、指纹不一致：UNVERIFIED。多站、多于两机、非空后续链、外部订单/故障、非本版模型：UNVERIFIED并明确MODEL_UNSUPPORTED原因，不截断后继续。资源/电量/载重/时限明确违法：FAILED。到窗口、点数、事件或执行预算：ABORTED，不延长窗口。

原始motion_knots为相对首次运动的 `[0,home] → [d/v,dropoff] → [d/v+30,dropoff] → [2d/v+30,home]`。验证全部坐标、服务、局部平面距离与速度约束，保留每个节点；不接受任意缺口后猜测航路，也不调用新路线规划器。

## 4. 独立事件时钟与状态

任务生成确定性事件堆，键为 `(仿真时间, 优先级, task_id, 插入序号)`。任务和机队以稳定ID排序构建，不用系统时间、字典偶然顺序或随机流决定分配。

同刻顺序：资源释放0 → 充电完成10 → 资源原子申请20 → 充电开始25 → 业务里程碑30–39 → 轨迹检查点100。所有正时长占用均为半开区间 `[start,end)`。

状态主链：WAITING → PICKUP_SERVICE → PICKUP_COMPLETE → TAKEOFF → OUTBOUND → DELIVERY_SERVICE → RETURNING → LANDING → TURNAROUND → TURNAROUND_COMPLETE → READY。可选充电仅发生于任务前：WAITING → CHARGING → WAITING。

每个业务事件核验实际前置phase。取货、起飞、落地、周转、READY及充电还核验对应站内资源已取得；AIRBORNE必须已释放站内身体占用。申请失败不换机、不等待重试、不搜索其他时间、不更换站点，直接停止本次候选。迟到是明确约束失败，但继续返站，避免把已送达篡改为失败订单。

所有工作进入已声明终态、到分析窗口末端、预约均已按期结束，才有COMPLETE。后停留一直计入等待池至window.end，不能只计算额外2秒而漏掉其余占位。**窗口末端的释放是有限实验台账闭合，不宣称无人机物理离开或窗口之后站点空置**；末帧仍保留站内坐标。窗口以外的资源使用尚未建模。

## 5. 实际资源台账与独立参考

动作编译器由任务语义产生前置等待、可选充电、充电后等待、起飞、降落、降落后停留活动。执行器收到ACQUIRE事件时才建立executed_reservations；没有复制输入预期预约（输入必须为空）。

每次动作对所有claims原子预检查，全部够用且同机身体未占用才一起取得。失败时各池occupied_after=occupied_before，不产生半成功占用。释放必须对应已成功取得的活动。同机不能并行处于充电/等待/起降，空中不能持有站内身体资源。

每条台账记录：time、event_id、reservation_id、站点/池/无人机/task、动作、ACQUIRE/RELEASE、units、占用前后数量、capacity和SUCCESS/DENIED。中止后已持有资源如实列为unreleased_resources，不虚构成功释放或返站。

独立参考有两层：

1. 对完整**拟执行动作表**调用未改动task26切点参考器，提供意图中的超载见证；此结果不替代逐事件执行。
2. 完整执行后，以**成功申请实际形成的预约表**再核对完整活动清单。只有覆盖一致且参考PASS才接受台账完整性。

两者仍共享动作编译输入，所以另用**手工预期窗口和手工容量见证**作独立测试。Task26的16张真值表也再次运行，避免仅由新执行器为自己生成答案。

| Task26规则 | P0完整计划对应验证 |
|---|---|
| A资源充足 / D独立起降 | baseline、delay_two和independent_landing |
| B起飞竞争 | takeoff_capacity：40秒第二次申请T失败，预期T在[40,41)为2>1 |
| C共享起降 | pad_competition：A降落[111,112)，B起飞[111,112)，PAD=1；原子申请失败 |
| E等待不足 | waiting_capacity：0秒两架占W，容量1，第二架被拒绝 |
| F充电足起飞不足 | C=4、两个[0,1)充电均成功，T=1仍在40秒失败 |
| G半开边界 | A的PAD[111,112)释放，B恰在112秒取得[112,113)，台账1→0→1 |
| H缺容量 | UNVERIFIED，不套用charging_slots |
| I/J多站或20机、K后续任务链、L旧双站候选 | 不在P0范围，不宣称完成；对应协议门禁拒绝多站和后续链，旧候选仍原样 |
| M/P同机互斥、多池共享 | 逐事件body互斥和多池原子申请；task26独立测试继续核验GROUND共享与同机充电/等待冲突 |

## 6. 两秒方案的可核算执行证据

**全部为新建合成测试，不是真实站点参数或真实历史。** 一个虚拟站点S，两个显式不同的停留位置：局部A=(-100,0)、B=(0,-100)，固定椭球高度100米；投递点分别为(100,0)、(0,100)。用现有LocalFrame转WGS84。此虚拟站点并非单一坐标、也没有真实设施几何认证；不修改生产站点模型。

两机10m/s、载重2kg、订单1kg、初始50%、deadline120秒。取货和送货服务各30秒，起飞/降落/周转各1秒；任务原始开始10秒。T=2、L=2、W=2、C=2、共享PAD=2；基准和候选使用**同一**资源库存、飞机、订单、释放时间和空间路线。既不将基准做成资源违法，也不将充电位当起飞位。

| A里程碑（仿真秒） | 原始执行 | 指定等待2秒 |
|---|---:|---:|
| 任务/取货服务开始 | 10 | 12 |
| 取货服务完成 / 起飞占用开始 | 40 | 42 |
| 起飞占用结束 / 首次空中运动 | 41 | 43 |
| 到达投递点 | 61 | 63 |
| 交付完成 | 91 | 93 |
| 到达站点 | 111 | 113 |
| 降落完成 | 112 | 114 |
| 周转完成 / READY | 113 | 115 |

B保持原始时序。候选完整地面预约手工表：A等待[0,42)、起飞[42,43)、降落[113,114)、停留[114,150)；B等待[0,40)、起飞[40,41)、降落[111,112)、停留[112,150)。执行器输出与表逐项相等；两组资源参考均PASS，所有申请和释放记录有事件ID。

距离每机400米，现有模型耗电 `400/1000×1.5=0.6` 个百分点，返站49.4%≥25%储备。未充电静止等待的模型额外耗电为0；不是实际待机功率为0，也不计算Wh。有充电案例按0.2个百分点/秒完成99.8%→100%的1秒预约，返站99.4%。无充电输入时，低电量不会被自动补满。

| 执行后同配置全机队检测 | 基准 | 两秒候选 |
|---|---:|---:|
| 接近事件 | 2 | 0 |
| 设备对接近持续时间，秒 | 2.828382630 | 0 |
| 新增事件 | — | 0 |
| 无法判定设备对时间，秒 | 0 | 0 |
| 准时/全部订单 | 2/2 | 2/2 |
| 总额外等待，秒 | 0 | 2 |
| 原子申请/释放台账行 | 24 | 24 |
| 执行事件数（含采样） | 73 | 79 |
| 轨迹点总数（含新增检查点） | 74 | 86 |

水平10m、垂直5m阈值、最大间隔5秒、速度连续性保护200m/s未在两组之间改变。两条去程和返程相交；2秒错开使最近距离约14.14m，大于10m。具体ENU数值和原始坐标证据由现有检测器给出。规则仅用于软件接近筛查。

轨迹按不超过5秒加入检查点，**还保留所有原始运动节点与执行事件时间**，没有减少采样。已知连续的新合成运动使用独立P0连续运动签名供检测器计算，实际业务phase/order_state仍逐帧保留；不是给真实历史改标签来绕过断点。故障、缺口和未支持的运动不会进入这个路径。若检测器速度等保护仍产生unknown，就返回UNVERIFIED，不当作安全。

## 7. 独立失败/未知案例

最终矩阵13组，每组3次普通重复、1次tracemalloc重复，共52次比较执行（每个有效比较内部独立运行基准与候选）。结果全部确定、输入指纹不变。

| 案例 | 候选执行结果 | 证据 |
|---|---|---|
| baseline | COMPLETE | 仍有2接近事件，declared_model_constraints_satisfied=false |
| delay_two | COMPLETE | 0接近、0unknown、资源/时间/储备通过，限定合成模型标志true |
| late | FAILED | A deadline92，基准91准时，候选93迟到；保留两单DELIVERED，准时2→1，继续返站 |
| takeoff_capacity | FAILED | T=1，同刻请求，第二架申请失败，不自动等到空闲 |
| pad_competition | FAILED | 起降共享PAD超载 |
| independent_landing | COMPLETE | 相同起降窗口，但资源显式独立，没有虚假竞争 |
| waiting_capacity | FAILED | W=1，初始两架不能同时等待 |
| half_open | COMPLETE | 同刻释放/取得，PAD峰值1 |
| charge_not_takeoff | FAILED | C=4足够仍不能弥补T=1 |
| low_battery | FAILED | A25.5%-0.6%=24.9%<储备；不自动充电、换机或伪造送达；B在A失败前的合法事件仍保留 |
| charging | COMPLETE | 锁定充电、等待、任务均执行，资源参考一致 |
| missing_duration | UNVERIFIED | 缺landing_seconds |
| successor | UNVERIFIED | MODEL_UNSUPPORTED，不跳过第二任务后宣布完成 |

合计5 COMPLETE、6 FAILED、2 UNVERIFIED。另有单测验证预算ABORTED、指纹失配、任务归属、非空链、轨迹缺口/不连续字段、真实来源/旧等待语义拒绝，以及检测器unknown不会被提升。一个零速度保护余量测试（planar10m/s与高度100m的ENU弦长不完全同度量）如实进入UNVERIFIED；没有放宽检测器来通过。

COMPLETE是执行终态；`declared_model_constraints_satisfied`另要求时限、电量、资源均通过、检测无事件且无unknown。迟到、缺证据或基准资源非法不会得到整体可行结论。旧3.1.2评估未接入这个标志，不回写FEASIBLE。

## 8. 性能与复现

Windows 10.0.26200、AMD64 Family25 Model116、CPython3.11.9，详细信息见environment.json。一次比较耗时含输入绑定、两次独立事件执行、资源参考和全机队检测。

| 用例 | 中位耗时ms | 三次范围ms | tracemalloc峰值KiB |
|---|---:|---:|---:|
| baseline | 6.862 | 6.191–7.395 | 487.29 |
| delay_two | 6.616 | 6.127–6.677 | 535.73 |
| late | 6.288 | 6.104–6.370 | 508.59 |
| pad_competition | 1.090 | 1.041–1.133 | 103.69 |
| half_open | 8.051 | 8.030–8.520 | 627.78 |
| charging | 7.135 | 6.410–7.247 | 530.04 |

tracemalloc仅Python分配内存；RSS、进程峰值RSS、浏览器内存和前端绘制频率**未测量**。这是13个小型P0对照，不是20机压力测试或真实飞行动力学性能。计时3次、内存另1次，测量值不加入确定性结果指纹。

最终证据根目录：`logs/task27-fixed-plan-p0-20261028-01/`。

- `verified-results/*-input.json`：原计划、候选、完整资源配置及人工预期。
- `verified-results/*-result.json`：执行事件、台账、轨迹、订单、检测证据和指纹。
- `verified-results/summary.json`、`measurements.csv`：52次执行、原始计时/内存与结果指纹。
- `targeted-verified.txt`、`backend-verified.txt`：本轮最终测试日志。
- `protected-before.json`、`protection-final.json`：前后保护核验。
- `environment.json`、`artifact-manifest.json`：环境与交付文件SHA。

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING='utf-8'
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_fixed_plan_replay -v
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_fixed_plan_replay backend.tests.test_resource_reference backend.tests.test_deconfliction_feasibility backend.tests.test_predeparture_delay backend.tests.test_trajectory_conflicts -v
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
backend\.venv\Scripts\python.exe -m experiments.run_fixed_plan_p0 --output logs/task27-repeat-new
```

输出目录必须不存在；脚本拒绝覆盖。seed仅记录冻结输入，没有随机行为；同输入指纹、版本、limits与事件表产生相同结果。旧的results/final-results目录和中间测试日志保留为过程证据，最终依据上列verified-results和verified日志。

## 9. 回归与保护

本轮最终针对性回归124项通过（1.593秒），含新增28项P0测试；**完整后端516项通过，53.490秒**。均为本轮最终源码实际执行，未用上一轮488或旧前端成绩替代。最终日志为backend-verified.txt；此前513/515/516的中间执行保留在其他日志，不与最终结果混用。

前后SHA核验：**159个既有SQLite、6个环境/代理文件、15个既有核心/研究协议文件，共180个文件全部不变**。覆盖正式运行时、滚动派单、故障恢复、策略、站点、存储/记录、城市算法、错峰、冲突、旧评估器及任务26参考/配置/草案；具体绝对路径及SHA在protected-before.json，差异列表在protection-final.json。本轮新增文件另有artifact-manifest.json，不把新研究输出混称为旧文件未变。

前端未修改，**本轮未运行前端build、lint、test或浏览器验收**。没有启动或重启任何服务，没有操作8001/8002，没有创建DeliveryRun记录或修改SQLite。所有研究结果仅写入新的任务27目录。

## 10. 仍未支持与下一步

尚未验证：同机非空后续链及因果传播、20机固定重演、动态订单、故障/恢复、真实资源/设施几何及具体泊位调度、等待真实功耗、升降动力学、实际建筑/禁飞区和站点窗口之外占位。P0的固定高度与静止起降动作是显式合成假设，不是真实起降过程模拟。

下一步仅建议在同一独立研究接口扩展同机两任务：以首任务landing/turnaround/charging完成作为下一任务显式前置条件，传播全部时间、电量、充电及资源窗口，输出全链轨迹，再核对第三机及所有unknown区间。不得静默推迟第二任务，也不得用原运行时重新派单代替固定计划执行。仍留在阶段3.1，不进入其他避让方式或AI Agent。
