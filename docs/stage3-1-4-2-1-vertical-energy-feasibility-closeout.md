# 3.1.4.2.1 垂直运动能耗证据与固定计划可行性闭环

日期：2026-10-29。项目：`E:\mozi`。本轮为独立、默认关闭的合成研究，不改变正式配送运行时或真实历史。

**结论：32组存档已逐组审计；只对7组仅缺能耗证据的场景补入显式合成模型，三次重复后6组FEASIBLE、1组INFEASIBLE。其余25组保留原结论。** FEASIBLE只表示该声明的合成模型内全部必要检查通过，既不是实测无人机能耗，也不是现实飞行安全结论。

## 1. 先只读审计32组结果

审计源：`E:\mozi\logs\task36-vertical-fixed-plan-20261029-01\final-study\` 的全部32份输入、结果、约束及预算，结合上一阶段报告、源码、夹具和测试日志。先生成 `audit-summary.json` 并输出审计摘要，再修改研究代码。

### 1.1 原17组UNVERIFIED不是同一种问题

| 分类 | 场景（完整列出） | 缺少的证据 | 本轮处理 |
|---|---|---|---|
| 仅垂直能耗，7组 | clear、already_safe、chain、charge_execute、pad_boundary、five、twenty | 几何、固定时刻、资源等均有声明模型证据，完整电量缺失 | 新模型独立复评，原记录不变 |
| 高度连续界，1组 | height_certificate | 节点界内但连续弦段高度范围尚未证明，且缺能耗 | 保留UNVERIFIED |
| 轨迹unknown，1组 | unknown_motion | 仍有无法判定设备对时间，且缺能耗 | 保留UNVERIFIED |
| 垂直运动参数，1组 | missing_speed | 缺必填垂直速度 | 保留UNVERIFIED，不填默认值 |
| 源轨迹问题，2组 | gap、height_jump | 6s缺口或高度/速度时间证据不一致 | 保留UNVERIFIED，不插补修复 |
| 站点资源，2组 | missing_resources、missing_policy | 缺降落容量或地面/空中资源边界 | 保留UNVERIFIED，不借充电容量代替 |
| 初始电量，1组 | missing_energy | 无完整初始电池输入 | 保留UNVERIFIED，不初始化成50% |
| 任务链，1组 | missing_chain | 后续任务清单不完整 | 保留UNVERIFIED，不截断任务 |
| 输入绑定，1组 | bad_fingerprint | 候选指纹失败 | 保留UNVERIFIED，不自动重签 |

因此，**7组仅缺能耗，10组还缺其他关键证据**。本轮没有把全部17组归因于电量。

### 1.2 原13组INFEASIBLE都有明确失败依据

| 分类 | 场景 | 可复核证据 |
|---|---|---|
| 已确认接近，3组 | climb_contact、third_new、twenty_forty | 原始坐标/时间括号及设备对事件；爬升中A/C接近、第三机新增事件、第二轮A2/B2仍在171/221s交汇 |
| 订单时限，1组 | deadline | 实际送达约92.999843s > 原deadline92s，仍保留DELIVERED事实 |
| 高度上界，1组 | height_bounds | 候选层150m > 明确上界140m |
| 固定任务/充电时序，2组 | chain_early、charge_locked | 下一任务116s或充电113s早于候选周转完成约116.999686s |
| 有限资源，5组 | charge_capacity、takeoff_capacity、landing_capacity、waiting_capacity、pad_capacity | 实际DENIED台账分别出现在120、40、115、0、115s，给出池ID、容量和占用；与手工半开区间表一致 |
| 原距离模型储备，1组 | low_energy | 起飞前预测电量已低于25%储备，不必依赖未知垂直代价才能判断失败 |

完整原因、资源拒绝记录、订单和电量检查、来源SHA256保存在本轮 `audit-summary.json`。旧失败不因新增模型变成未知，也未修改其历史结果。

### 1.3 原2组ABORTED是显式负向预算测试

| 场景 | 原预算与实际进度 | 真正原因 |
|---|---|---|
| event_budget | max_events=5；实际处理5事件，仿真时刻0s | 事件数量上限；不是30s墙钟超时或内存耗尽 |
| point_budget | max_output_points=50；事件循环尚未开始，事件/轨迹输出为空 | 200s窗口/5s采样=40个步长，超过每机可用点数50/2=25，预检拒绝 |

两组原墙钟上限仍30s，原普通调用耗时约0.05s，没有tracemalloc探针。未将这些中止解释为内存泄漏，也未提高预算使其通过。本轮主实验保留ABORTED；新能耗负向回归也确认不会升级成成功。

## 2. 电池及运动模型审计

`E:\mozi\algorithms\city_delivery.py` 的既有模型为1.5电量百分点/km、0.2百分点/s充电、25%返站储备、30s服务；没有经过验证的垂直功耗、质量/推力模型、Wh容量或速度相关功耗。

上一阶段 `E:\mozi\backend\vertical_fixed_plan.py` 已输出可复用证据：全部原/派生节点、阶段起止时间和WGS84椭球高度、名义水平距离进度、任务/订单归属、固定充电及资源台账、跨任务电量的距离分量。这些足以验证一个**纯数学的合成电量模型及其执行流程**，不足以声称真实能耗。

本轮没有发现需要改正式DeliveryRun、Station、调度策略或历史轨迹的缺陷。新增模型有一项重要范围防护：未明确分类的斜坡飞行不能被当作“水平运动、垂直代价为0”；这类输入继续UNVERIFIED。

## 3. 独立合成模型及必填参数

模型版本：`synthetic_vertical_energy_v1`。请求版本：`vertical-energy-feasibility-v1`，格式：`mozi-vertical-energy-request-v1`。

所有参数完整写在 `E:\mozi\experiments\synthetic_vertical_energy_parameters.json`，每个请求显式携带。后端不读取该文件作为默认配置，旧接口也不会因文件存在而启用模型。缺字段、非法值、错误单位、版本或范围均UNVERIFIED。

| 参数/声明 | 本次显式输入 | 单位或含义 |
|---|---|---|
| battery_state_unit | percent_0_100 | 电池状态0–100% |
| drain_unit | percentage_points | 消耗为电量百分点，不是当前电量的相对百分比 |
| horizontal_pp_per_km | 1.5 | 沿用原名义水平距离模型，不能借本轮改变 |
| climb_pp_per_m | 0.02 | 合成爬升代价，百分点/m |
| descent_pp_per_m | 0.01 | 合成下降代价，百分点/m；不允许回收电量 |
| charge_pp_per_second | 0.2 | 沿用原充电模型，百分点/s |
| reserve_percent | 25 | 沿用原模型储备，不是航空安全标准 |
| stationary_pp_per_second、service_pp_per_second | 明确为0、0 | 仅为合成假设；省略不默认成0，非零本版不支持 |
| speed_dependence、payload_dependence | NONE_SYNTHETIC | 未模拟速度/载荷变化对消耗的影响 |
| auxiliary_loads | EXCLUDED_SYNTHETIC | 未模拟航电、温度、风等辅助消耗 |
| descent_regeneration | NONE | 不生成负耗电或下降充电 |
| height_drift_policy | ONLY_EXPLICIT_VERTICAL_PHASES | 仅明确的CLIMB/DESCENT计垂直代价 |
| horizontal_geometry_scope | UNCHANGED_ENU_LEVEL_OR_CONSTANT_ELLIPSOID_LAYER | 原水平段必须为ENU等高，层高段必须符合声明高度；不隐藏未建模斜坡 |
| charging_policy | LOCKED_FULL_CHARGE_NO_REBOOKING | 固定完整充电窗口，不自动延长、补充或重约 |
| source_kind、reference | SYNTHETIC_MODEL_ASSUMPTION及明确说明 | 参数是算术测试假设，不是厂家或实测数据 |

0.02/0.01用于清晰的独立手算，**不是拟合、优化或校准出的真实参数**。v1要求两项垂直系数有限、严格正且≤1百分点/m；这是软件研究输入边界，不是硬件性能认证。垂直距离为0时，已声明模型的对应消耗可计算为0；这与缺模型时的null不同。

### 3.1 公式与去重

设D_h为冻结计划既有的名义水平距离分量（m）；只在显式CLIMB/DESCENT阶段，分别累加WGS84椭球高度的正、负变化为D_up、D_down（m）。则：

```text
E_h    = D_h / 1000 × horizontal_pp_per_km
E_up   = D_up × climb_pp_per_m
E_down = D_down × descent_pp_per_m
E_total = E_h + E_up + E_down               [电量百分点]
B(t) = B_initial + 已执行充电增量 - 累计E_total [电池状态百分数]
```

垂直段必须固定经纬度、方向正确且原水平距离进度不增加。不能先对新3D路径全长扣1.5，再另加爬降，造成重复计算。水平段的地球曲率引起的椭球高度变化不自动算作爬升；执行适配器还检查其ENU U保持水平，或确为声明的等椭球高度层。没有明确垂直阶段的斜坡输入返回UNVERIFIED。

纯计量函数 `build_curve` 接收已有模型认证的名义距离进度；它本身不是几何或可执行性认证器。完整研究入口还必须经过带坐标系的范围检查、原轨迹/资源/任务链校验及全机队执行，不能单独用一张计量表宣称FEASIBLE。

节点间按已有连续分段模型线性累计电量；静止/服务零消耗是输入明示的模型限制。充电仍按原0.2百分点/s，必须匹配固定的完整充电时长；不支持未声明的部分充电或自动重约。

Wh始终为null：没有从百分点转换为Wh所需的可信容量。这里实现的是**合成电量消耗代理**，不是焦耳/瓦时物理功率模型。

## 4. 最小实现、绑定和默认关闭

| 文件 | 变化 |
|---|---|
| `E:\mozi\backend\vertical_energy.py` | 新增参数验证、纯计算分段电量表、版本请求、原输入/旧结果绑定、合成能耗上下文及复评接口 |
| `E:\mozi\backend\fixed_plan_replay_p1.py` | 研究运动模型具有显式energy_model时，按累计完整合成消耗更新电量，并在起飞前按完整往返预测检查储备；没有该模型时沿用原计算 |
| `E:\mozi\backend\vertical_fixed_plan.py` | 默认None的研究能耗入口，验证专用上下文；默认旧null标记保留。新模型下才使用完整合成数值，并把真实充电模型失败作为明确失败 |
| `E:\mozi\experiments\synthetic_vertical_energy_parameters.json` | 完整、显式、仅研究使用的参数输入 |
| `E:\mozi\experiments\vertical_energy_fixtures.py` | 只读引用原场景及独立新合成测试输入 |
| `E:\mozi\experiments\run_vertical_energy.py` | 审计驱动仅7组复评、原结论保留表、三次计时、190对核验和兼容性复算 |
| `E:\mozi\backend\tests\test_vertical_energy.py` | 31项新测试 |

研究接口：

```python
evaluate_energy_plan(original, request, previous_result, measurements=None)
```

请求绑定完整冻结原输入、原结果、模型参数及版本。原结果必须与当前计划、候选、资源和预算指纹相符，不能把别的运行证据拼进来。原有候选和Task35来源校验仍执行，不重新签署或覆盖旧计划。

新trial_id绑定模型请求及原输入，计时通过独立通道记录，不进入业务结果指纹。研究内部能耗上下文不属于实时API；没有新增接口、环境开关或生产配置。

每架无人机保留同一电池状态，累计电量进度只在开始下一任务时重置“单任务计量游标”，不重置电池。原计划、固定起飞/后续任务时刻、充电预约、空间路线、节点、服务时长和资源池均未改变。

## 5. 独立人工真值与负向验证

期望值来自输入常数、人工时间表及独立算术，未调用被测模型为自己生成答案。

| 独立案例 | 人工预期 | 验证结果 |
|---|---|---|
| 水平1000m、无显式垂直运动 | 1.5百分点；初始50%→48.5%，不是49.25% | 通过 |
| 爬升10m | 10×0.02=0.2百分点 | 通过 |
| 下降10m | 10×0.01=0.1百分点，不回收 | 通过 |
| 水平1000m+爬10m+降10m | 1.5+0.2+0.1=1.8百分点 | 通过，分段中间时刻也吻合 |
| 相同水平、额外垂直代价 | 原距离储备足够，加入垂直后不足 | 起飞前INFEASIBLE，不伪造返站 |
| 初始电量24% | 原25%储备已无法满足 | INFEASIBLE，无自动充电/换机 |
| 缺参数、非法系数、单位或版本 | 不存在有效完整模型 | UNVERIFIED，不填默认值 |
| deadline=92s | 约92.999843s送达已迟到 | 仍DELIVERED且late，整体INFEASIBLE |
| 同机两任务 | 第二次起飞继承第一次消耗 | 实际电量吻合手算，原130s开始未变 |
| 显式起飞前充电 | 99.8% + 1s×0.2=100%，再按完整合成代价执行两任务 | FEASIBLE，仅限声明模型 |
| 垂直后原完整充电窗口 | 新电量更低，原预约完整充电时长不够 | CHARGING_MODEL_BREACH，INFEASIBLE，不自动延长 |
| 充电池C容量0 | 预约无法取得 | INFEASIBLE，不用PAD或等待池替代 |
| 未标注的斜坡任务 | 不可当水平零垂直代价 | UNVERIFIED |
| 指纹不一致、重复执行、输入不变 | 拒绝混用；相同输入结果相同 | 通过 |

这些新增测试输入均明确标注为 `energy-independent-test-*`，使用独立内存上下文，不是修改旧实验。其旧模型参考结果是真正运行旧模式获得的来源绑定，**不是独立能耗真值**；能耗真值仍是上表手算。

### 5.1 基础例的实际数值

A的名义水平往返距离为399.993728642m。独立赤道几何给出原起终点高度 `h0=sqrt((6378137+100)^2+100^2)-6378137`，两次爬升和两次下降分别各为 `2×(110-h0)=19.998432169m`。

| A基础任务 | 数值 |
|---|---:|
| 水平分量 | 0.599990593百分点 |
| 爬升分量 | 0.399968643百分点 |
| 下降分量 | 0.199984322百分点 |
| 总消耗 | 1.199943558百分点 |
| 初始/结束电量 | 50% / 48.800056442% |
| 守恒误差 | 约6.4×10^-14百分点 |
| A连续第二任务结束电量 | 48.200065849% |

水平距离是原LocalFrame名义分量，不与实际3D路径全长混称。总消耗是上述数学模型的结果，不是实测电池功率。

独立充电反例把原计划初始电量显式设为50%，原水平模型预约完整充电252.999952965s；加入垂直代价后实际需要约255.999717790s。120s充电开始检查即拒绝，未偷偷多充约3s。该反例是新测试输入，不改原32组预约。

## 6. 仅复评7组，原始计划逐项保持

原32组文件全部保留，只对审计确认的7组加载同一个新模型输入。每组三次普通执行共21次，相同输入、分配、资源、deadline、检测阈值、服务、充电和任务链；业务结果和输入指纹全部一致。

| 场景 | 原结论 | 新模型结论 | 关键证据 |
|---|---|---|---|
| clear | UNVERIFIED | FEASIBLE（合成） | 接近2→0；全部已声明时间/资源/电量/高度/覆盖检查通过 |
| already_safe | UNVERIFIED | FEASIBLE（合成） | 原0→候选0；可执行不代表需要避让或有收益 |
| chain | UNVERIFIED | FEASIBLE（合成） | 第二任务130s未改，完整三任务，电量跨任务继承 |
| charge_execute | UNVERIFIED | INFEASIBLE | 初始26.1% - 1.199943558 = 24.900056442%，低于25%储备，40s起飞检查失败 |
| pad_boundary | UNVERIFIED | FEASIBLE（合成） | 原共享PAD边界先释放后取得，能源储备也满足 |
| five | UNVERIFIED | FEASIBLE（合成） | 五机10对，接近2→0，unknown=0 |
| twenty | UNVERIFIED | FEASIBLE（合成） | 20机190对，接近2→0，unknown=0，所有20任务执行完成 |

六组通过的所有原始/派生运动节点、位置、事件顺序、订单状态时间线与上一阶段完全一致；改变的是独立电量模型及账本，不是空间轨迹或计划。服务仍各30s，充电及资源预约未改。

`charge_execute` 停在40s，未进行空中运动：当前实际额外消耗0是部分执行事实，预测爬降代价约0.599952965百分点另存。其完整冲突字段为N/A，不能以“不起飞”声称零冲突避让成功；该次运行未到达原120s充电窗口，也没有给出真实返站电量。

其他25组没有进入本轮能耗复评主实验：10组继续UNVERIFIED、13组继续INFEASIBLE、2组继续ABORTED。原20机/40任务的剩余2次接近不因能耗模型而消失；新增负向回归另确认完整40任务、190对计数下仍为4→2并INFEASIBLE，但不把该单次回归冒充三次新性能实验。

若按“本轮新结论或保留原结论”制作关闭账本，会看到6 FEASIBLE / 14 INFEASIBLE / 10 UNVERIFIED / 2 ABORTED。**这是带模型作用域标签的混合关闭视图，不是32组在同一新假设下统一实验的统计，更不是统一策略排名。** 原历史仍为17/13/2，不曾回写。

## 7. 完整约束和190对证据

每个合成FEASIBLE都确认：

- 固定计划事件执行至窗口终态，全部订单按时送达、无人机READY，无未释放资源。
- 原高度连续、垂直速度及保守连续界通过；节点保留与实际观测数量一致。
- 全机队接近事件0、unknown 0；保留爬降阶段检测，不只检查平飞交汇点。
- 原起飞、降落、等待、周转和充电资源分别核验，实际台账经独立资源参考器通过。
- 完整合成电量守恒、返站储备通过，起飞前检查使用水平+显式垂直总消耗。
- 同机任务固定开始条件未变，未重新派单、换机或推迟其他任务。

20机/20任务候选实际处理1713事件，输出2580个全机队轨迹点、240行资源台账。基准和候选各独立枚举190个无序设备对，逐对复算与整机队事件/unknown原证据一致；各覆盖38000设备对秒，unknown=0。

该逐对核验仍使用既有检测器，是覆盖/分解检查；另有手工几何和能耗真值，不能把同一个检测器的两次调用冒称独立物理安全真值。

## 8. 性能、预算、重复性

本轮环境：Python3.11.9 64bit，Windows build26200，AMD64 Family25 Model116（本机Ryzen7 7840H）。普通执行三次，未启用tracemalloc、RSS或浏览器内存探针。

| 场景 | 总墙钟中位数[范围]ms | 候选事件推进ms | 候选检测ms | 资源预期/实际核验ms |
|---|---|---:|---:|---|
| already_safe | 129.436 [124.868,134.213] | 7.333 | 6.733 | 0.196 / 0.201 |
| chain | 143.379 [135.505,147.377] | 6.898 | 8.643 | 0.242 / 0.239 |
| charge_execute | 133.918 [129.026,143.495] | 0.751 | N/A（未完整执行） | 0.277 / N/A |
| clear | 126.951 [125.476,134.480] | 5.999 | 6.067 | 0.196 / 0.201 |
| five | 407.426 [394.350,438.042] | 19.235 | 25.529 | 0.339 / 0.345 |
| pad_boundary | 166.482 [163.888,182.098] | 7.497 | 8.185 | 0.307 / 0.203 |
| twenty | 3408.276 [3366.290,3542.826] | 114.874 | 281.659 | 1.524 / 1.529 |

总时间含外层绑定、原来源复算、两个执行时钟、电量分段表/账本、资源和补充最小距离，非单独检测时间。嵌套阶段不重复相加；文件读写、逐对审计不在普通计时内。不用本轮20任务耗时与以前40任务不同负载作加速比较。

保持原30s墙钟、10000事件/点、3600仿真秒预算；外层模型校验及执行也纳入总墙钟超限判定。没有提高预算、删除轨迹或改变阈值。7组主试验没有预算中止；原两组预算负例仍保留ABORTED。重复用于确定性核验，不作为独立随机种子。

## 9. 本轮测试与保护

| 本轮实际执行 | 结果 |
|---|---|
| 新增目标测试（最终） | **31通过，15.023s** |
| 垂直、固定计划P0/P1/P2/P3、错峰、速度、组合、冲突及资源相关回归 | **378通过，82.724s** |
| 后端完整unittest | **771通过，126.487s** |
| 原研究输出默认模式重跑 | **190/190业务指纹一致**：158份更早输出 + 上一阶段32份 |
| 受保护文件 | **1568份，1566字节不变，2份已声明研究扩展** |
| 数据库、环境/代理 | **159个既有数据库、6个环境/代理文件字节不变** |

两份修改的既有文件仅为 `E:\mozi\backend\fixed_plan_replay_p1.py` 和 `E:\mozi\backend\vertical_fixed_plan.py`。正式DeliveryRun、三个配送策略、动态派单/故障恢复、Station、实时API、前端及旧数据未改。190份默认模式复算属于兼容性回归，不是重复创建历史实验或新增能耗复评样本。

本轮没有服务启动、停止或重启，没有操作8001/8002，没有遇到或绕过执行审批。所有研究输出在新目录，旧报告和实验文件未覆盖。前端未改，**本轮未运行前端build/lint/test或浏览器验收**，不沿用旧前端成绩。

## 10. 文件、复现和追溯

本轮证据根：`E:\mozi\logs\stage3-1-4-2-1-vertical-energy-20261029-01\`。

- `audit-summary.json`：32组逐项原因、原始独立证据、实际中止进度、输入/结果SHA256。
- `study/declared-model-input.json`：本次完整参数；`independent-truth.json`：人工常数、期望公式。
- `study/*-request.json`：只读旧输入/结果路径和SHA256、新模型请求；`*-result.json`：完整新执行证据、能耗逐边分量、资源/订单/冲突；不复制成真实历史。
- `study/*-timing.json`、`measurements.json/csv`：21次真实普通测量及7行汇总。
- `study/closure-ledger.json/csv`：32组保留或复评动作及作用域标签；`summary.json`明确提示混合口径限制。
- `study/twenty-pair-audit.json`、`manual-and-closure-proof.json`：190对核验、六组全部必要约束和手算复核。
- `independent-test-controls.json`：6个新合成测试控制的实际结果，未计作额外种子。
- `tests-target-final.txt`、`tests-affected.txt`、`tests-backend-full.txt`、`compatibility/`：本轮测试与190份兼容性。
- `protected-before.json`、`protection-final.json`、`artifact-manifest.json`：源码、数据及本轮文件哈希。

基础新trial_id：`c36f399c53d87509165ebc5ed94ecd3cba32244c54f927ff39e078939a07c46c`。

20机新trial_id：`3a3bede0218b9304df217581b4c6109fa606b88a9457240349fc04e5fc334caa`。

```powershell
Set-Location E:\mozi
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING='utf-8'
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_vertical_energy -v
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
backend\.venv\Scripts\python.exe -m experiments.run_vertical_energy --audit logs/stage3-1-4-2-1-vertical-energy-20261029-01/audit-summary.json --output logs/energy-repeat-NEW
backend\.venv\Scripts\python.exe -m experiments.run_vertical_energy --verify --output logs/energy-compatibility-NEW
```

输出目录必须全新。审计文件记录的旧数据SHA256必须仍匹配，不自动修复任何输入指纹。

## 11. 剩余阻塞与3.1.4.3条件

**可以有条件进入纯合成的统一避让对比研究**：必须先冻结同一参数与作用域，在相同场景、分配、资源和截止时间下评估各策略，不把旧null口径和新电量口径混合排名。应继续保留无需避让的例子、明确失败、unknown及预算负例。

仍未关闭：

1. 10组其他证据缺口，包括连续高度界、unknown、资源/任务链/初始值缺失和绑定失败；能耗模型不能代替这些证据。
2. 原20机/40任务仍有2次接近；后续任务的变高度授权及完整来源尚不通用，不能直接套首任务策略。
3. 未校准的0.02/0.01系数、明确忽略的静止/服务/辅助消耗及速度/载荷效应；没有Wh、硬件实测、风、热和非线性电池模型。
4. 原固定完整充电窗口可能因新增代价不再合法，不能静默调整。若要研究部分充电或新预约，应另用明确版本协议。
5. 站点地面/空中边界仍是明确合成假设，不代表真实PAD或垂直柱资源已验证。

本轮证明的是**在完整声明的数学模型中，电量分量能进入固定执行时钟、检查储备并解释状态变化**。并未获得真实无人机垂直能耗证据。所有FEASIBLE均带此限定，不能据此接入实时飞控、宣称真实飞行安全或自动放行历史方案。本轮到此结束，仍留在阶段3.1主线。
