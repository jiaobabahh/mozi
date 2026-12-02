# 3.1.4.3 多无人机避让方法统一对照研究

日期：2026-10-29。项目：`E:\mozi`。**仅限显式声明的合成固定计划模型；不是实时配送重仿真、真实无人机能耗或真实飞行安全验证。**

本轮正式矩阵完成24场景、八种方法、每项三次重复，共576组评估条目，其中528次真正进入执行器；缺口和指纹拒绝的48条在执行前返回。192个不同场景×方法结果为81 FEASIBLE、85 INFEASIBLE、18 UNVERIFIED、8 ABORTED。另保留早期21场景三次初测及5次开发探测，共544组评估条目/496次执行器调用；它们不再计作独立场景或独立统计样本。没有通用策略选择器。

结论：方法存在互补性，但组合并非普遍更优。20机/40任务中SPEED_ONLY已经清除全部接近，增加等待或垂直层后代价更高；第三机场景中加入高度反而引入接近。可继续阶段3.1的离线模型研究，不能据此接入实时控制或宣称真实安全。

## 1. 既有证据及兼容性审计

先阅读四份前序报告及其源码、候选绑定、原始结果、资源台账、约束和预算证据，再输出审计摘要，之后才新增适配器。

- `algorithms/predeparture_delay.py`：早期只读候选要求起飞前等待位置、任务边界和连续性；其轨迹层通过不等于固定计划通过。
- `backend/combined_deconfliction.py`：旧COMBINED只指等待+速度；绑定冻结P3输入，逐任务转移有来源的控制值。不得把旧PASS转移到新几何或新模型。
- `backend/speed_fixed_plan.py`：水平运动段变速，服务时间不缩放，后继任务和充电窗口锁定。旧四节点P3几何不能直接冒充变高度轨迹。
- `backend/vertical_fixed_plan.py`：绑定Task35完整运动证据，主任务高度转换及显式不变后继任务，经默认关闭的研究运动入口执行。起飞释放在首次空中运动，爬升不继续占地面PAD；返站后才申请降落资源。
- `backend/vertical_energy.py`：默认关闭的`synthetic_vertical_energy_v1`，有完整显式参数、按阶段累加、跨任务继承及守恒校验。

旧四组研究与垂直研究的坐标/运动输入版本不同，不能拼接旧汇总表排名。旧证据用于来源、人工真值和兼容性检查；本轮八组必须在统一源轨迹时钟上重新执行。前阶段只补能耗的7组与保留的25组不是统一模型总体，本轮没有直接复用其汇总分类作比较。

## 2. 最小实现及候选绑定

新增文件：`backend/unified_deconfliction.py`、`experiments/unified_fixtures.py`、`experiments/run_unified_comparison.py`、`experiments/verify_unified_comparison.py`、`backend/tests/test_unified_deconfliction.py`，以及本报告和隔离日志。**没有修改任何已有研究模块、正式后端模块、前端或环境配置。**

接口：`study(original, request, sources, measurements=...)`。输入完整原计划、Task35源输入/结果、固定任务归属、资源、原预算；请求为`mozi-unified-controls-v1`/`unified-deconfliction-study-v1`。绑定canonical完整输入、参数、来源、全任务映射和请求指纹。每组另有候选/结果指纹，计时不进入业务指纹。

来源不是临时写入的伪候选：等待从旧Task30 `wait_first`原件读取TA1=2秒，速度从旧Task33 `speed`原件读取TA1/TA2=0.8，其余1.0；调用旧协议校验并核对固定SHA和内容指纹。目标显式映射`T-A→TA1,T-A2→TA2`等，验证无人机及主/后继位置。目标新订单标签与旧标签不同属于明确授权的合成参数转移，不声称旧计划字节相同。垂直授权来自绑定的Task35主任务候选及真实可复算节点；旧后继任务没有高度授权，仍保持原路线和固定时间。

八组含义：B=BASELINE，W=STAGGER_ONLY，S=SPEED_ONLY，V=VERTICAL_ONLY，WS=STAGGER_SPEED，WV=STAGGER_VERTICAL，SV=SPEED_VERTICAL，WSV=COMBINED_ALL。旧COMBINED未改名或覆盖。

## 3. 组合语义与统一模型

固定顺序：**VERTICAL_GEOMETRY → HORIZONTAL_SPEED → PREFLIGHT_WAIT**。

先从原源节点生成有完整连续证据的高度路径，再仅对HORIZONTAL/LAYER_CRUISE段应用 `dt_new=dt_old/scale`，最后在取货开始前的既有静止WAIT段增加授权等待。垂直段时长、取货30秒、交付30秒、起降和周转时长保持不变。每一原始节点保留；新时间是边时长累积而非整条时间线统一倍乘。已应用控制清单必须为空，重复应用被拒绝；换序返回UNSUPPORTED，未假称验证了所有排列。

水平距离计量保留冻结计划的原进度，不从减速后的更长时间乘原速度反算距离，避免重复扣电。后继任务开始、release/deadline、充电开始及长度不改；READY迟于下项固定开始或充电窗口冲突时失败，不自动等待、换机或修补。

全部组使用同一显式合成能耗参数文件及指纹：水平1.5个百分点/km，爬升0.02个百分点/m，下降0.01个百分点/m；充电0.2个百分点/s，储备25%，静止和服务0个百分点/s、无速度/载荷依赖、无再生回收。电池状态为0–100%，耗电为**百分点pp**，不是Wh。非垂直组的垂直消耗由完整模型确定为零；缺参数返回UNVERIFIED，不补零。所有组初始电量及原充电预约相同。参数只是合成假设，不是硬件实测；同路径减速在该距离模型中耗电不变不能外推到真实功耗。

坐标为WGS84经纬度与椭球高度；现有检测器转换到同一ENU米制坐标。阈值各组相同H=10m、V=5m，max_gap=5s；`unknown_motion`自身冻结场景使用其原max_speed=10m/s，其余原值200m/s。同一场景从不换阈值。连续可信单元采用原检测器规则，缺口/故障/状态断点不插补。

## 4. 冻结设计、独立真值与验证分集

`predeclared-design.json`在首次八组实验前写入，原18开发场景及3组held-out输入一并冻结。独立验证用半航程120m、速度10m/s的新几何：cross120、B晚7秒的safe120、A2固定145秒的chain120；不根据结果搜索参数。后续补充3个开发对照，明确标成额外开发/修正开发，不充当独立验证样本。

独立算例：半航程20m/速度10m/s时，等待2秒的平面最小距离约14.142m，而0.8减速单独不足；半航程100m/速度5m/s时，等待2秒最小约7.071m，减速后交汇中心时差5秒可清除。半航程20m/速度5m/s时两种单独时间方法均不足，垂直层110m可清除；半航程40m/速度5m/s时WS可清除而W/S单独仍有接近。

额外低储备开发对照将初始电量在各组统一固定为25.3%或25.7%，分别隔离仅W或仅S单独有效的情况。**发现并保留一项手算偏差**：最初`only_speed_reserve`把往返400m误写为800m，初始26.3%实际上也允许V通过。原输入、原输出、错误预期说明全部保留；另建`only_speed_reserve_corrected`，根据400m×1.5pp/km=0.6pp和约0.6pp垂直代价声明初始25.7%，它是修正开发案例。没有修改任何独立验证输入，亦没有隐藏原案例。

held-out独立时间表：起飞41、送达95、返站119、READY121秒；0.8速度使送达101、返站131秒。若增加2秒等待及高度层，令 `q=(110−(hypot(6378237,120)−6378137))/10`，送达=`95+2+6+2q`，返站=`119+2+12+4q`。24份场景×方法时间表最大误差<1e−7秒，见`independent-manual-proof.json`。该时间真值不调用被测重建器。全机队设备对拆分核验使用同一检测器，因此是独立枚举/覆盖核验，不冒称独立冲突算法真值。

## 5. 全部逐场景结果

F=FEASIBLE，I=INFEASIBLE，U=UNVERIFIED，A=ABORTED，S=UNSUPPORTED。COMPLETE/EXECUTION_COMPLETE仅指模型时钟执行，绝不自动变成F。未知、指纹拒绝及预算中止均保留。表中最后三项开发扩展与held-out分开；合成集合是针对性边界覆盖，不能按总F数排名。

|场景/分集|B|W|S|V|WS|WV|SV|WSV|
|---|---|---|---|---|---|---|---|---|
|already_safe / DEVELOPMENT|F|F|F|F|I|F|F|F|
|stagger_wins / DEVELOPMENT|I|F|I|F|F|F|F|F|
|speed_wins / DEVELOPMENT|I|I|F|F|F|F|F|F|
|vertical_wins / DEVELOPMENT|I|I|I|F|I|F|F|F|
|pair_combo / DEVELOPMENT|I|I|I|F|F|F|F|F|
|still_conflict / DEVELOPMENT|I|I|I|I|I|I|I|F|
|third_new / DEVELOPMENT|I|F|F|I|F|I|I|I|
|deadline / DEVELOPMENT|I|F|F|F|I|F|I|I|
|waiting_capacity / DEVELOPMENT|I|I|I|I|I|I|I|I|
|low_energy / DEVELOPMENT|I|I|I|I|I|I|I|I|
|gap / DEVELOPMENT|U|U|U|U|U|U|U|U|
|chain / DEVELOPMENT|I|F|F|F|F|F|F|F|
|chain_early / DEVELOPMENT|I|F|I|I|I|I|I|I|
|charge_execute / DEVELOPMENT|I|F|I|I|I|I|I|I|
|unknown_motion / DEVELOPMENT|I|U|I|I|I|I|I|U|
|bad_fingerprint / DEVELOPMENT|U|U|U|U|U|U|U|U|
|event_budget / DEVELOPMENT|A|A|A|A|A|A|A|A|
|twenty_forty / DEVELOPMENT|I|I|F|I|F|I|F|F|
|heldout_cross120 / INDEPENDENT_VALIDATION|I|F|F|F|F|F|F|F|
|heldout_safe120 / INDEPENDENT_VALIDATION|F|F|F|F|F|F|F|F|
|heldout_chain120 / INDEPENDENT_VALIDATION|I|F|F|F|F|F|F|F|
|only_stagger_reserve / ADDITIONAL_DEVELOPMENT_NOT_HELDOUT|I|F|I|I|F|I|I|I|
|only_speed_reserve / ADDITIONAL_DEVELOPMENT_NOT_HELDOUT|I|I|F|F|F|F|F|F|
|only_speed_reserve_corrected / CORRECTED_DEVELOPMENT_NOT_INDEPENDENT_VALIDATION|I|I|F|I|F|I|I|I|

## 6. 明确失败、unknown与资源证据

`third_new`中V、WV、SV、WSV分别产生2、2、3、2个新接近，拒绝相应候选；第三机也在全机队检测内。`deadline`中WS送达98秒超过固定97秒，WSV约99.999843秒；订单仍记DELIVERED并有late标志，不改成失败订单。

`chain_early`下一任务固定116秒，减速或高度转换后READY过晚；拒绝而非静默推迟。`charge_execute`仅距离方案可满足某些检查，含垂直代价时预测返站低于25%储备，拒绝；不自动延长或改约充电。所有资源都是显式有限T/L/W/C/PAD，多池原子申请、半开区间、同刻释放先于取得，使用原参考器核对实际预约。waiting_capacity在0秒容量1被两机申请，返回明确DENIED。充电位未充当起降或普通等待位。

`gap`与bad_fingerprint各8组在执行前UNVERIFIED；没有把缺分析当作零事件。unknown_motion中不确定单元继续原样计时，不当作阴性；已确认接近与未知可以同时存在，存在明确接近时仍可判I。每组的unknown秒数、变化、已知单元范围保存在JSON/CSV。event_budget是刻意限制max_events=5的负向案例，八组均ABORTED，保留实际进度；不是内存泄漏或普通30秒超时。

接近事件对应采用原规则“同设备对且时间区间相交”；平移后不相交的新事件保守记新事件。消除/新增数量、事件ID、原始位置/时间证据保留在各组comparison和execution.conflict_analysis。持续时间为设备对秒，可同时计入多个设备对；最小H/V/3D分别求极小，其发生时间可能不同，不能拼成同一个位置。

## 7. 20机/40任务统一对照

八组均完成40任务、40订单、完整280秒窗口，unknown=0；各190设备对×280秒=53,200设备对秒。每组独立双轨迹重算均与原全机队结果一致，8×190=1520对核验。八组原计划、任务归属、deadline、资源库存、采样、服务时长、能耗参数与指纹均相同。全部资源台账440行，140项预约；主/后继跨任务电量继承。高度控制只授权A的第一项任务，第二项不暗中改高。

|方法|状态|接近|准时/40|总送达延迟s|额外等待s|总飞行s|A耗电pp|A剩余%|
|---|---|---|---|---|---|---|---|---|
|BASELINE|INFEASIBLE|4|40|0.000|0|1600.000|1.200|48.800|
|STAGGER_ONLY|INFEASIBLE|2|40|2.000|2|1600.000|1.200|48.800|
|SPEED_ONLY|FEASIBLE|0|40|10.000|0|1620.000|1.200|48.800|
|VERTICAL_ONLY|INFEASIBLE|2|40|2.000|0|1604.000|1.800|48.200|
|STAGGER_SPEED|FEASIBLE|0|40|12.000|2|1620.000|1.200|48.800|
|STAGGER_VERTICAL|INFEASIBLE|2|40|4.000|2|1604.000|1.800|48.200|
|SPEED_VERTICAL|FEASIBLE|0|40|12.000|0|1624.000|1.800|48.200|
|COMBINED_ALL|FEASIBLE|0|40|14.000|2|1624.000|1.800|48.200|

SPEED_ONLY消除4个事件且无新增；W、V、WV仍各留2个，不能把主任务改善当作全链清除。四个含S且完整通过的组均无接近、unknown不增。SPEED_ONLY总送达延迟10秒；WS、SV、WSV分别12、约11.999843、13.999843秒。V/WV/SV/WSV有4次高度转换、约39.996864m垂直运动，额外约0.599953pp；非高度组没有此代价。在该冻结场景上，加入更多控制没有带来额外冲突收益。

## 8. 本轮性能、重复性和预算

环境：Windows-10-10.0.26200-SP0；Python 3.11.9 (tags/v3.11.9:de54cf5, Apr  2 2024, 10:12:12) [MSC v.1938 64 bit (AMD64)]。同机串行普通perf_counter计时，主要测量时未并行跑回归；既有后台服务状态不改变。每项3次，中位/最小/最大，不把波动误称统计显著性。本轮没有tracemalloc、RSS或浏览器测量，不使用前轮内存结果代替。

|20机方法|执行中位s|范围s|检测中位s|资源核验中位s|事件|轨迹点|台账行|
|---|---|---|---|---|---|---|---|
|BASELINE|1.351|1.330–1.463|0.316|0.007|2635|2700|440|
|STAGGER_ONLY|1.365|1.316–1.444|0.327|0.007|2637|2740|440|
|SPEED_ONLY|1.635|1.600–1.684|0.420|0.008|2680|3600|440|
|VERTICAL_ONLY|1.723|1.686–1.762|0.423|0.007|2680|3520|440|
|STAGGER_SPEED|1.627|1.606–1.721|0.425|0.008|2680|3600|440|
|STAGGER_VERTICAL|1.695|1.635–1.801|0.434|0.007|2681|3540|440|
|SPEED_VERTICAL|1.807|1.800–1.924|0.509|0.007|2695|3820|440|
|COMBINED_ALL|1.786|1.731–1.838|0.446|0.007|2696|3840|440|

每组时间包含运动构建、执行、能耗标注、补充最小距离及指标处理；资源时间为计划参考+实际参考核验，检测时间是检测器，另有补充最小距离开销，不能相加后冒称总耗时。源输入与历史几何结果复算只在八组前做一次，单独记录。20机八组完整研究调用总耗时中位15.802秒、范围15.605–15.937秒；小型vertical_wins中位0.467秒、chain中位0.617秒。完整原始三次计时在`*-timing.json`，没有把8组总耗时除8当作每组测量。

执行预算没有提高：原30秒/单组、10000事件、10000输出点、3600仿真秒等保持原值；输入及源复算另有30秒上限。研究串行8个有界调用，不宣称“8组共用一个旧30秒比较预算”。本轮无普通墙钟中止，A均来自显式5事件预算负向案例。3次业务结果指纹一致，计时独立不参与业务哈希。此前20机完整tracemalloc开销风险没有被修复，也未声称关闭。

## 9. 自动化测试、旧输出与文件保护

- 最终目标测试：34项，25.661秒，全部通过。
- 初版受影响回归：410项，114.077秒，通过；随后补充边界和开发样本，最终全量覆盖最终版本，未把初版数冒充最终版本。
- 最终后端全量：805项，156.775秒，通过。包含垂直分层/能耗、P0/P1/P2/P3、速度、错峰、组合、资源及冲突检测。
- 原输出实际复算197份全部一致：此前190份及7份显式合成能耗结果。不是仅比较旧报告中的统计数。
- 1628个受保护文件逐字节SHA256均未变化，其中159个数据库、6个环境/代理文件；正式运行时、策略、Station、前端、旧研究模块和旧输出均未修改。新增文件及日志另列manifest。
- 前端未修改，本轮未运行前端build/lint/test或浏览器；本任务是离线对照。未启动、停止或重启8001/8002及其他服务，没有执行数据库写入、迁移或清理。

## 10. 原始证据和复现

全部新证据目录：`E:\mozi\logs\stage3-1-4-3-unified-comparison-20261029-01\`。

- frozen-inputs：24份完整源轨迹、原计划、请求、参数和来源原件；父输入、分配、资源、轨迹及候选哈希均可追溯。
- final-study：23组输入的三次八组正式结果；corrected-development：1组修正开发案例。study及development-probe保留早期重复，未覆盖，也不另计独立样本。
- all-measurements.json/csv：192行统一指标；每项对应`<case>-result.json`及group名。缺失值为null/CSV空，不补零。planned/actual与完整性标志分开。
- independent-manual-proof、development-deviations、twenty_forty-pair-audit、aggregate-summary、compatibility、tests日志、protected-before/protection-final及artifact-manifest用于独立核查。

本轮保留早期和最终完整证据，日志数据约489MiB，属于有界的一次性研究输出；没有通过删节点或去掉失败案例降低存储量。运行次数、正式矩阵和调试重复分开计数；自动化测试调用和197份旧输出复算另计。

在`E:\mozi`运行（PYTHONPATH只设置在命令进程，不改.env），输出目录必须是全新名称：

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING='utf-8'
backend/.venv/Scripts/python.exe -m experiments.run_unified_comparison --inputs logs/stage3-1-4-3-unified-comparison-20261029-01/frozen-inputs --output logs/task37-reproduce-NEW --names already_safe stagger_wins speed_wins vertical_wins pair_combo still_conflict third_new deadline waiting_capacity low_energy gap chain chain_early charge_execute unknown_motion bad_fingerprint event_budget twenty_forty heldout_cross120 heldout_safe120 heldout_chain120 only_stagger_reserve only_speed_reserve only_speed_reserve_corrected
backend/.venv/Scripts/python.exe -m unittest backend.tests.test_unified_deconfliction
backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests
```

如需再次验证旧输出，用`experiments.verify_unified_comparison.compatibility(Path('全新输出目录'))`，不会覆盖旧输出。已有文件有固定SHA，源和请求失配时不能自动重签后当作同一实验。

## 11. 适用范围、剩余风险与下一步

已验证：八种显式控制可在该统一合成源协议下构造并完整核验；每种单独方法的适用/不适用样本、两种时间策略的互补性、第三机新增接近、deadline、固定任务链、储备及有限资源拒绝、20机40任务190对完整覆盖、重复性和旧结果兼容。

部分验证：独立验证集仅3组同一几何族，没有外部标注真实真值，也没有证明对任意航线泛化。额外开发对照及修正样本不属于独立验证；已发现的里程手算偏差保留。资源参数、垂直速率及能耗系数均为明确合成假设。

未验证/不支持：真实Wh、硬件速度功耗/载荷/风况、真实站点容量；没有新的实时控制、动态订单、故障、多站点或自动重排；后继任务的高度变化未获旧来源授权；其他变换顺序返回UNSUPPORTED。现有真实历史的缺证UNVERIFIED没有被本轮新合成结果改判。saved_at收尾风险仍属独立持久化事项，此次输入是完整合成档案，不依赖该字段证明轨迹完整。

可以继续原定阶段3.1的受控对比与独立验证集扩展：先补充更多不同几何/资源布局并预注册参数，再评估方法代价和失败边界；获得真实模型证据前不将合成FEASIBLE映射为真实可行性。没有任何方法被宣称普遍胜出，未开发策略选择器、避让新原理或AI Agent。
