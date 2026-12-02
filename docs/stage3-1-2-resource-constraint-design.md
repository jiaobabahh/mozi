# 任务26：3.1.2补充——资源约束协议与独立参考真值

日期：2026-10-28。**研究级设计和独立参考检查已执行；没有将资源模型接入正式Station、调度器或可执行性评估器，也没有实现完整固定计划重演。资源PASS不等于整个配送方案FEASIBLE。**

## 1. 现有站点、任务与时间语义审计

审计了3.1.2交付报告，以及delivery_scenarios、charging_queue、delivery_runtime、delivery_recording、delivery_rolling、predeparture_delay与deconfliction_feasibility实际代码。

| 项目 | 已有代码事实 | 不能据此推断的内容 |
|---|---|---|
| Station | id/name/x/y、charging_slots；充电位为1–16，旧文档未显式指定时兼容默认16 | 不存在takeoff_slots、landing_slots、waiting_slots，不能把16复制成其他容量 |
| 站点与机队 | 每机station_id，构建home位置；充电预约按机队所属站点过滤 | 同坐标的不同站点是否共用物理平台没有证据，不能凭坐标或ID猜测共享关系 |
| DEPARTED | 任务job.start，事件文字“起飞前往取货” | 不是旋翼启动、离地或清场的实体资源占用窗口 |
| PICKUP | job.pickup_at，到达取货点 | 不等于取货服务完成 |
| DELIVERING | job.depart_at，取货完成开始配送 | 取货点不一定是配送站，不应普遍映射为站点起飞 |
| DELIVERED | job.delivered_at，包含当前30秒服务模型 | 不等于返站、降落或平台释放 |
| RETURNED | job.return_at，路线到达站点终点 | 没有接地、降落清场和周转占用时长 |
| 飞行任务释放 | 正常无故障情况下，busy按return_at>elapsed判断；返站事件可触发滚动调度，充电、电量等另行约束 | 当前没有“landing_end后才释放”的资源模型，不能声称返站瞬间已完成真实降落清场 |
| 等待与充电 | phase可为待执行、等待充电、充电中；已实现预约[charge_start,charge_start+charge_seconds) | 订单“待执行”不是同时占据等待池和充电池的充分依据，需明确物理状态映射 |
| 场景规模 | ScenarioDocument最多8站、20机；站点引用和ID唯一性有校验 | 本轮不扩大站点数或机队上限 |

已有充电函数使用半开区间，同刻先释放再占用；同站多机通过station_id和预约表关联。新增研究参数必须单独提供：起降/等待容量、资源共享拓扑、操作起止窗口、资源释放条件、完整活动清单及其来源。真实历史缺少这些证据，不可由已有事件名称自动补齐。

## 2. 实验级协议

完整显式配置：`experiments/resource_constraint_fixtures.json`。协议标识为 `mozi-resource-research-v1`，不是ScenarioDocument的新格式，也不是可被实时API导入的场景。

| 字段 | 语义 |
|---|---|
| source | kind=SYNTHETIC_MODEL_ASSUMPTION、trust=DECLARED_FOR_TEST_ONLY、reference；对应“合成模型假设”，不代表实测或认证 |
| window | start/end仿真秒，start<end；不使用系统墙钟 |
| inventory_complete / reservations_complete | 测试作者明确声明本研究窗口的清单完整，缺失或false不通过 |
| cross_station_rule | 必须显式声明站点资源彼此独立；本版不支持证据不明的跨站共享设施 |
| same_drone_rule | exclusive_all_occupations，同机不能同时处于两项互斥占用，即使资源池不同或站点不同 |
| stations | 1–8个独立站点ID；不修改生产Station |
| pools | 每站资源池ID→明确整数容量；缺失/null不等于无限或默认值；显式0表示不可用 |
| action_claims | takeoff/landing/waiting/charging各自显式要求的池ID和正整数units，可以一次同时占多个池 |
| action_relationships | 四类动作的六个无序组合必须全部声明independent或shared及shared_pool_ids，不能省略未知关系 |
| required_activities | 独立活动清单：预约ID、任务/无人机/站点ID、动作、开始/结束仿真秒 |
| reservations | 实际待检查预约，必须与活动清单逐项绑定；漏项、额外项、重复ID或时间不匹配返回UNVERIFIED |

四种动作数量不应视为四个完全独立容量。示例：

```json
{
  "id": "S",
  "pools": {"T": 1, "L": 1, "W": 2, "C": 2, "PAD": 1},
  "action_claims": {
    "takeoff": [{"pool_id": "T", "units": 1}, {"pool_id": "PAD", "units": 1}],
    "landing": [{"pool_id": "L", "units": 1}, {"pool_id": "PAD", "units": 1}],
    "waiting": [{"pool_id": "W", "units": 1}],
    "charging": [{"pool_id": "C", "units": 1}]
  }
}
```

这是站点字段节选；完整配置还必须有全部关系和来源字段。这里takeoff/landing同时争用PAD，而其他动作关系要显式声明，不能由遗漏推断独立。

如果充电和普通等待共用地面空间，可以设置GROUND池，两种动作均claim它；充电动作一次claim C和GROUND，而不是对同机额外创建一个并行WAIT预约。后者会造成状态重复占用，见M案例；不同机争用GROUND见P案例。

资源键为(station_id,pool_id)。I案例允许两个站点同名T池分别计数，是因为合成输入**明确声明独立**，不是因为现实中的不同站点天然独立。真实同址共用设施需要facility证据与后续协议支持；当前不能填入独立标志绕过真实证据缺口。

## 3. 占用、释放与未知规则

所有预约使用 **[start,end)**，要求start<end，位于声明窗口内。同一时刻end先释放、start再取得；[0,1)与[1,2)不重叠。当前没有经过验证的“零时长占用”模型，因此不把[start,start)当作免费起降资源；缺失或非法时长返回UNVERIFIED。

一次动作可合法同时持有多个资源池；同一无人机的两条动作预约不得重叠。等待若占池直至起飞，其结束点须与取飞行资源的边界明确衔接。充电是否占某地面区域用同一动作的多池claims表达，不把业务标签重复预约为两种身体状态。

新研究协议认为资源只在占用end后释放。它**没有改变当前运行时return_at即可不忙碌的行为**。未来完整重演的可用时刻应依据明确的landing_complete、turnaround_complete、charging_complete等前置条件，而非直接拿旧return_at替代。

所有数据结构、来源、身份、关系和清单覆盖先通过，才做容量判定。信息不全时先返回UNVERIFIED，不把坏数据推断成确凿物理冲突。完整数据下，容量或同机互斥违反返回FAIL；否则仅返回研究资源约束PASS。

真实历史或来源不明的资料在本参考器中始终UNVERIFIED。source标签是研究输入约定，不是实测真实性认证；不能把真实数据改标为合成来宣称真实可行。

## 4. 独立参考方法与真值

`experiments/resource_reference.py`使用刻意简单的参考方法：收集所有预约起止切点；在每个相邻半开单元左端，重新逐条筛选活跃预约，对每个池求units总和，与容量比较。不是复用生产充电预约函数，也不是由未来待验证的优化实现生成答案。同机互斥另做两两正时长交集检查。

每个超载见证保留站点、池、时间单元、占用量、容量及预约ID；同机冲突保留两条预约ID和交集区间。所有结束点都进入切点，所以左端取样准确表达释放后/取得后的状态，不需要数值吸附或epsilon改变时间。

期望结果由 `experiments/resource_fixtures.py` **单独写定的时间表与算术**给出，生成器不调用检查器计算期望状态。完整JSON将容量、共享关系、时长、来源和手工理由全部写出。它是人工可复核的合成真值，不是独立实测数据或形式化证明；未来优化实现仍需独立对照。

| 案例 | 独立时间表/容量依据 | 预期及本轮实际 |
|---|---|---|
| A 资源充足 | W峰值2≤2；共享PAD依次[2,3)、[3,4)、[10,11)、[11,12) | PASS |
| B 单起飞位竞争 | TA、TB均[10,12)，T占用2>容量1 | FAIL |
| C 起降共享 | LA[10,12)、TB[11,13)，PAD在[11,12)占用2>1 | FAIL |
| D 起降独立 | 相同窗口，T/L显式独立，各峰值1 | PASS |
| E 等待不足 | WA[0,4)、WB[1,3)，W在[1,3)占用2>1 | FAIL |
| F 充电足、起飞不足 | C在[0,5)占用2≤4，T在[10,12)占用2>1 | FAIL |
| G 半开边界 | TA[0,1)、TB[1,2)，峰值始终1 | PASS |
| H 容量缺失 | T=null，无权默认无限或套用charging_slots | UNVERIFIED |
| I 分站统计 | S1/S2各T容量1且分别仅1台占用，合成声明独立 | PASS |
| J 20机多窗口 | 2站、20机、40任务、120预约；每站W峰值10，PAD窗口不交叠 | PASS |
| K-before 非空后续链 | A任务1 W[0,10)、T[10,11)、L[11,12)；任务2 W[12,13)、T[13,14)、L[14,15) | PASS |
| K-after 首任务延迟2秒 | 任务1 W延长至12，T[12,13)、L[13,14)；下一任务不改，PAD在[13,14)占用2>1，同机也重叠 | FAIL |
| L 已有2秒候选 | 下面单独说明的显式资源补充表，不改变旧方案 | 资源PASS，旧整体仍UNVERIFIED |
| M 充电/等待身体互斥 | 同A的WAIT[0,2)、CHARGING[1,3)，池各自够，但同机[1,2)两种占用 | FAIL |
| N 真实来源缺证据门禁 | 合成负例故意标记REAL_HISTORY，不可当成实测容量 | UNVERIFIED |
| P 共享地面 | A等待[0,2)、B充电[1,3)，W/C各够，GROUND在[1,2)占用2>1 | FAIL |

总计 **16张真值表：7 PASS、7 FAIL、2 UNVERIFIED**。容量冲突案例不仅比较状态，还断言手写的精确超载见证。J进行了相同输入重复及不变性比较；K展示修改首任务后必须重核后续预约，不能只看最初窗口。

注意：K是资源视图的确定性任务链测试，不是完整空中任务链重演。required_activities的完整性在合成样本中由作者声明；它不是现实任务清单完整性的自动证明。未来必须由完整固定计划独立编译活动清单，不能把预约表本身复制成“证明没有漏项”的依据。

## 5. L：3.1.2候选补充前后的差异

绑定的源文件为上阶段**合成**候选 `logs/stage3-1-2-20261028-01/validated-results/on_time-input.json`，不是20机真实历史。配置保存其SHA及study_id；本轮测试还核对与当前同一候选study_id一致。

该夹具任务start=10，pickup在站内，服务后首次空间运动为40秒；A等待2秒后首次运动42秒，返站112秒。B仍40秒首次运动、110秒返站。因此不能把legacy DEPARTED@10直接认作物理起飞窗口。

补充参数全部标为合成假设：每站T=1、L=1、W=1、C=2，共享PAD=1；起飞/降落占用各1秒。完整占用表：

| 无人机/站点 | 地面等待/服务占位 | 起飞占用 | 降落占用 | 降落后地面占位 |
|---|---|---|---|---|
| A / S-A | [0,42) | [42,43) | [112,113) | [113,150) |
| B / S-B | [0,40) | [40,41) | [110,111) | [111,150) |

等待池在此模型中包含站内未充电的服务占位，并非仅登记额外2秒而漏掉原有站内时间。两个站点明确独立，每台身体占用不重叠。1秒时长及空间清场范围没有真实测量依据；它们只使合成资源表可计算，不能声称这已是真实起降过程。

补充前，3.1.2资源检查UNVERIFIED。补充后，本研究参考器对**给定资源表**为PASS；直接再次调用原3.1.2评估器仍为UNVERIFIED，full_resimulation=false。没有替换其缺失模型检查，没有修改旧结果或将历史提升为FEASIBLE。新资源可用时刻A=113、B=111也不同于旧模型return_at=112/110，后续执行器必须核验此差异。

## 6. 固定计划重演接口设计（未实施）

机器可读设计清单：`experiments/fixed_plan_replay_protocol.draft.json`。它明确标记DESIGN_ONLY，无执行器、无路由、不能导入运行服务。

### 6.1 输入

1. **标识与版本**：scenario_id、seed、场景/候选/执行模型版本、输入指纹、原计划指纹、坐标基准、仿真时间原点和有界窗口。
2. **固定分配**：完整无人机/订单/attempt ID、每单原分配、每机完整任务顺序和前置任务ID；禁止遗漏后续任务。
3. **任务计划**：原始里程碑、逐任务起飞前等待量、候选明确的等待/起飞/服务/航行/降落/周转窗口、deadline和候选ready_at；资源窗口与轨迹/状态映射须有依据。
4. **电量**：初始百分比、现有距离/储备/充电参数及版本、等待能耗假设、完整充电窗口与其他预约；不得估计Wh冒充实测。
5. **资源**：完整站点/设施清单、池容量、多池claims、动作关系、独立活动清单与预约、所有来源和置信状态；未知时长不能自动变0。
6. **外部输入流**：动态订单与故障完整参数、固定仿真触发时间、稳定事件ID/同刻序号和触发谓词。条件不再满足时记录SKIPPED或计划失效，不能寻找别的任务强制触发相同结果。
7. **限制**：最大仿真秒、事件数、轨迹量、墙钟资源预算；只用隔离内存/测试数据库，不以原run_id覆盖历史。

### 6.2 执行约束

- `assignment_mode=FROZEN`：不调用select_candidate或运行中重新派单；输入的机、单、尝试归属不可改变。
- 既定开始时间若因资源、前序返站、降落清场、充电或故障无法满足，应FAIL或UNVERIFIED，不能静默延迟、换机或改航线。需要传播的新时间表必须先成为另一个明确版本的候选。
- 现有最早充电函数只能核验earliest是否满足锁定窗口，不得自动把锁定窗口挪晚后称“原候选成功”。
- 新执行时钟明确同刻优先级与稳定序号，资源end释放先于start取得；业务事件同刻排序需版本化，不依赖系统时间或字典偶然顺序。
- 区分flight_arrival、landing_complete、turnaround_complete、charging_complete与drone_ready。不能把RETURNED文字或return_at直接当资源清空。
- 无人机AIRBORNE期间的站内充电/等待互斥，以及任务链因果也必须验证；当前参考器只检查已声明站点占用，未实现完整身体/空中状态机。
- 结束条件必须同时考虑任务终态、未来固定输入及未释放资源；故障未明确释放的资源不能自动清空。

### 6.3 输出与失败

输出独立replay_trial_id、来源版本、固定分配不变量、全部任务尝试及订单结果、全链带仿真时间的三维轨迹/电量、资源acquire/release台账、外部事件实际触发/跳过记录、同分母的时限/电量指标、全机队冲突与unknown范围、限制及哈希。

建议独立execution_status（COMPLETE/FAILED/UNVERIFIED/ABORTED），不要为此破坏旧end_reason协议。全部工作处理完也不等于全部送达或无风险。

明确失败类别至少包括：PLAN_BINDING_MISMATCH、MISSING_RESOURCE_EVIDENCE、UNKNOWN_DURATION、CAPACITY_EXCEEDED、STATE_MUTEX_VIOLATION、ORDER_NOT_RELEASED、DEADLINE_MISSED、ENERGY_RESERVE_BREACH、DEPENDENCY_NOT_READY、FAULT_INVALIDATES_PLAN、TRAJECTORY_GAP、EVENT_SEQUENCE_INVALID、RESOURCE_RELEASE_UNRESOLVED、MODEL_UNSUPPORTED、TIME_LIMIT。

## 7. 可复用部分、最小新增范围与核心风险

可复用已有局部坐标/轨迹函数、距离电量常量、充电预约参考、可控时钟经验、只读冲突检测及历史采样/导出格式知识。复用不意味着能直接把一组延时写进当前DeliveryRun。

最小后续入口应是独立 `evaluate_fixed_plan` 实验函数，版本化DTO、冻结分配、独立状态与资源ledger；保留现有evaluate_scenario/evaluate_recovery_scenario行为。先只支持单站两机、每机一任务、无故障无动态输入、所有占用参数明确的合成计划，再逐步覆盖K和20机链。

真正接入现有执行器会涉及任务可用性门控、资源释放、充电/故障和记录事件的时序，需要新增实验执行模式或明确接口边界。不能通过猴子补丁select_candidate、修改订单release_at或直接改jobs时间来假装固定计划重演。正式Station扩字段与实时状态机改变应在实验验证后另行设计和授权；本轮未实施。

## 8. 实际文件与测试

新增研究文件：

- `experiments/resource_reference.py`：简单切点参考判定，不被运行时导入。
- `experiments/resource_fixtures.py`：独立手写真值及配置生成；L依赖明确的旧合成输入，缺失时停止，不补造替代来源。
- `experiments/resource_constraint_fixtures.json`：自包含完整合成参数与预期表，日常测试不依赖重新生成旧候选。
- `experiments/run_resource_reference.py`：只读配置、三次重复、输入不变性及真值比较。
- `experiments/fixed_plan_replay_protocol.draft.json`：仅接口设计。
- `backend/tests/test_resource_reference.py`：22项新增测试。
- 本报告及本轮独立日志。

**本轮22项新增测试通过，完整后端488项通过，56.004秒。** 16个场景各3次重复，共48次参考执行，结果相同、输入未改。容量见证、半开边界、共享/独立、同机互斥、跨站身份、缺失容量/时长/关系/清单、重复ID、显式0容量、真实证据门禁、20机和旧评估器不变均有测试。

J案例120条预约的参考计算中位数约5.895ms，仅为本机资源表计算，不是完整配送性能或前端帧率。参考器明确预算：最多8站、每站16池、2000预约和2000活动、2百万个池/单元/预约检查估算；超预算UNVERIFIED，不删预约来得到PASS。

证据目录：`logs/task26-resource-design-20261028-01/`，最终数据在validated-results，含summary.json、逐场景结果和truth-results.csv。较早15表/487项回归是本轮中间版本，不当作最终22项/488项结果。

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING='utf-8'
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_resource_reference -v
backend\.venv\Scripts\python.exe -m experiments.run_resource_reference --output logs/resource-reference-new
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
```

输出目录必须不存在。若需要重新生成配置，生成器使用--output写入新文件；不要覆盖旧历史。前端未修改，本轮未运行前端build/lint/test或浏览器验收，也未以旧成绩冒充本轮结果。

## 9. 数据保护与最终验收边界

测试前后 **159个既有SQLite、6个环境/代理文件及9个核心源码，共174个文件SHA全部不变**，见protection-final.json；旧合成候选文件SHA与绑定值也一致。没有接入3.1.2的整体聚合，没有修改任何既有资源模型、实时调度、状态机、历史轨迹、数据库或环境配置，没有操作8001/8002服务。L直接调用旧评估器仍为UNVERIFIED，N缺真实证据也为UNVERIFIED。

已验证：资源协议没有隐含无限容量；合成真值可独立核算；参考器能区分PASS/FAIL/UNVERIFIED；共享和半开释放语义正确；充电充足不能掩盖起降或等待不足；数据和旧结论不被自动改变。

仅完成设计/尚未验证：固定计划执行器、完整任务链重仿真、真实站点容量/时长、跨站共用设施、具体物理泊位分配与站点几何范围、故障后的资源清场、实际动力学及真实飞行安全。本版核验资源池总量，不分配具体泊位；严格动作互斥可通过额外容量1的共享门控池表达，不能仅凭多个池总量足够证明物理操作兼容。完整性声明不取代真实数据审计，研究源标签也不是证据认证。

下一轮最小建议是在独立实验模式中实现单站两机的固定计划状态与资源ledger，并逐项对照本轮A–L真值和失败原因；先证明不会重新派单、漏预约或提前释放，再研究非空任务链。保持阶段3.1避让研究主线，本轮不开发速度/高度避让、重规划或AI Agent。
