# 3.1.4.4 多无人机避让方法稳健性验证

项目：`E:\mozi`。日期：2026-10-29。仅离线、显式合成运动/能耗/有限资源模型；不代表实时配送、真实Wh能耗或真实飞行安全。

**结论：相同固定候选在新几何和资源约束下并不普遍成立。** 孤立交叉20机/40任务中SPEED_ONLY仍清除4次接近；20条直径航线同时交汇时，SPEED_ONLY仅把760次降至692次，COMBINED_ALL仍有688次且新增4次，全部被拒绝。不能把减少事件数解释为整体可行。

正式有效版本包括19个预注册场景×8方法×3重复。152个不同场景/方法条目：47 FEASIBLE、78 INFEASIBLE、27 UNVERIFIED；没有ABORTED/UNSUPPORTED。456组评估条目中408次实际进入执行器，缺口和缺容量的48条在执行前返回。另保留两组20机原编码版本的48条拒绝，全部实际尝试共504条；输入修订不是新增独立物理场景。自动化测试调用另计。

## 1. 旧实验审计及复用范围

先读取上一阶段报告、八种方法的真实实现和24行旧场景矩阵，并审计10组代表性完整原始结果：already_safe、stagger_wins、speed_wins、vertical_wins、pair_combo、third_new、deadline、waiting_capacity、unknown_motion、twenty_forty。逐组提取约束、事件、新增事件、unknown、时限、任务和设备对证据，保存`prior-evidence-audit.json`及原件SHA。未重复跑这些旧实验。

|方法|已有有效证据|已知失败/未知边界|本轮复用|
|---|---|---|---|
|错峰|两机短快交叉，2秒足以分离|等待不足、地面占位、后继固定开始|只转移已绑定的2秒控制|
|速度|有足够交汇时差与deadline/READY余量|第三机、迟到、任务/充电链|只转移既有0.8系数|
|垂直|爬升/下降连续且能耗、资源完整|转换途中或第三机接近、储备不足、降落竞争|旧显式110m层及10m/s合成转换模型|
|组合|两种时间方法可互补|新接近、额外配送代价、缺比较基线|旧组合顺序与指纹规则保持不变|

旧20机结论成立的原因不是机数本身：只有A/B两条航线交叉，其余18条远离；速度控制覆盖A1/A2，所以两轮四次接近均清除。错峰只作用A1，高度也只授权A1，因此后继接近仍在。更多未被授权调整的交叉对、相遇角度变化、紧deadline、低电量或资源竞争都可能使该结论失效。

本轮复用旧协议、执行器、检测器、资源参考器、合成能耗模型、来源原件和控制值；没有复用旧PASS作为新结论，也没有改动旧研究代码。新输入与旧24个输入的语义指纹均不同，不仅是改名或更换seed。

## 2. 预注册、独立场景及输入修订

`validation-design.json`先写入19场景的几何、资源、时限、初始电量、任务链和人工预期，再生成并冻结19份完整输入，之后才运行八组对照。相同场景全部方法具有同一计划、seed、分配、deadline、服务、资源库存、原充电窗口、阈值和模型指纹。场景没有随机参数搜索；seed只是复现标识，19个定向确定性算例不是IID随机样本，不能计算真实场景成功概率。

固定控制值：起飞前等待2秒；仅A任务按旧授权使用0.8水平速度；A1两段航行可进入110m椭球高度层，显式爬升/下降10m/s。未做0.7/0.9或其他高度层扫描，不外推其最佳范围。原COMBINED仍只代表错峰+速度，三种方法明确叫COMBINED_ALL。

### 输入编码问题及处理

初次两组20机数据在严格源校验处返回STATIONARY_MOTION，没有任何任务执行或190对检测。这不是预算耗尽、也不是避让失败：生成器用浮点算式计算非轴向航段终点，与下一静止服务段的字面端点不完全相同。原始输入、10条不满足人工状态预期的记录及原结果完整保留。

只修改本轮新合成生成器：显式使用已声明终点，在静止段显式使用固定位置。原时间戳、节点ID/数量、水平路径声明、服务、deadline、资源、seed、任务顺序、初始电量、候选值及人工预期不变；没有放宽旧校验。remote/dense分别纠正2/4个节点，最大ENU差为2.8422e−14/3.1776e−14m；声明的运动速度完全相等，派生投影速度最大舍入差0/3.5527e−15m/s。详细坐标及差值在encoding-amendment-proof和encoding-speed-roundoff-proof。

两份新输入修订在再次执行前另行冻结于encoding-corrected-inputs，绑定新的完整指纹，旧输入不改判；最终有效矩阵使用17份原版本+2份修订。策略参数没有按验证结果调整。这两份编码链经过校验反馈后的工程修正，不能声称整个生成流程是完全无人反馈的盲测；后续外部验证应另外预注册全新数据。

## 3. 统一执行与指标口径

八组仍调用受保护的`backend/unified_deconfliction.py`。次序固定为高度几何构建→水平运动段变速→起飞前等待，保留全部原始节点和必要新增节点。取货与交付服务各30秒不缩放；起飞/降落/周转各按原1秒规则，充电窗口不自动改约；后继开始不自动推迟。固定任务归属、一次授权控制及父计划指纹均检查。

坐标是WGS84经纬度/椭球高度，经现有ENU转换按米检测；H=10m且V=5m同时不满足才报告接近，max_gap=5s，所有组一致。完整可信连续单元仍用原检测规则，缺口不插补。阶段和轨迹断点的语义没有修改。

能耗全部组使用同一`synthetic_vertical_energy_v1`和显式参数：水平1.5pp/km、爬升0.02pp/m、下降0.01pp/m、储备25%、充电0.2pp/s；服务/静止0pp/s是声明的合成假设，无速度/载荷相关功耗。状态单位为%，消耗为百分点pp，真实Wh始终null。表中Σpp为各机模型消耗的数值合计，不能换算成真实全机队能量。空间路径相同的减速在此模型下水平消耗不变。

事件数是合并后的设备对接近区间数；持续时间为设备对秒，不是独立物理时间总长。消除/新增按原“同设备对且时间区间相交”对应，时移到不重叠窗口保守记新事件。最小H/V/3D分别取值、可发生于不同时刻，原坐标和时间证据保留。

准时订单以该场景全部订单为分母，未完成数另外列出；总送达/返站延迟仅在基准和候选都完整执行时，依据实际送达及返站事件计算。基线失败时不把未来计划时间当实际配送结果。额外等待是授权量，不等于整个窗口等待池占用量增加。周转位使用WAITING池，状态时长独立记录，不能重复计一次容量。未执行检测或未测得的阶段耗时为null，未补零。

## 4. 人工预期与全量状态矩阵

F=FEASIBLE、I=INFEASIBLE、U=UNVERIFIED、A=ABORTED、S=UNSUPPORTED；B/W/S/V/WS/WV/SV/WSV对应八种既有方法。执行完成不等于F；所有结果仅限合成模型。预注册的71条方法状态断言全部匹配有效版本，其他未预设条目按实际测量报告，不事后补造预期。

|场景|机/任务|B|W|S|V|WS|WV|SV|WSV|
|---|---|---|---|---|---|---|---|---|---|
|safe_two|2/2|F|F|F|F|F|F|F|F|
|only_stagger_two|2/2|I|F|I|I|F|I|I|I|
|only_speed_two|2/2|I|I|F|I|F|I|I|I|
|only_vertical_two|2/2|I|I|I|F|I|F|F|F|
|time_combo_two|2/2|I|I|I|I|F|I|I|I|
|third_intercept_three|3/3|I|F|F|I|F|I|F|I|
|deadline_two|2/2|I|F|F|F|I|F|I|I|
|vertical_reserve_five|5/5|I|F|F|I|F|I|I|I|
|takeoff_three|3/3|I|U|I|I|U|U|I|U|
|landing_four|4/4|I|U|U|U|U|U|U|U|
|waiting_five|5/5|I|I|I|I|I|I|I|I|
|charging_four|4/4|I|I|I|I|I|I|I|I|
|pad_three|3/3|F|F|I|I|F|F|F|F|
|gap_three|3/3|U|U|U|U|U|U|U|U|
|missing_capacity_three|3/3|U|U|U|U|U|U|U|U|
|chain_tight_three|3/4|I|F|I|F|I|I|I|I|
|chain_roomy_five|5/6|I|F|F|F|F|F|F|F|
|remote_twenty|20/40|I|I|F|I|F|I|F|F|
|dense_twenty|20/40|I|I|I|I|I|I|I|I|

人工真值及边界依据如下，不调用被测执行器生成答案；完整数值参数在冻结输入中。

|场景|冻结人工预期/原因|
|---|---|
|safe_two|B crosses13s later; original perpendicular minH=13*13.2/sqrt(2)=121.34m>10. No intervention required.|
|only_stagger_two|Roundtrip96m costs0.144pp;25.35-.144>25, extra vertical~.6 fails. Wait minH16.97m; speed first gap.5s insufficient.|
|only_speed_two|Roundtrip360m costs.54pp;25.65-.54>25; extra vertical~.6 fails. Wait minH6.364m<10; slow first gap5s, minH14.056m>10.|
|only_vertical_two|Wait minH6.364m; slow first gap1.5s minH4.217m; layer110 versus100 gives ~10m vertical>5, climb completes before crossing.|
|time_combo_two|Roundtrip180m=.27pp; extra vertical~.6 fails25 reserve. Wait first minH6.36; slow first gap2.5s minH7.028; joint gap4.5s minH12.65>10.|
|third_intercept_three|C flies(-111.6,0,110)->(68.4,0,110) in25s from41. At55 Cx=-10.8; ALL A atx~-10.8,h110. Original A h100 separates fromC by10m.|
|deadline_two|A delivery baseline91,W93,S96,V~93;WS98>97.5;ALL~100>97.5. Late remains DELIVERED, not failed order.|
|vertical_reserve_five|Roundtrip300m=.45pp;25.7-.45=25.25. Add vertical~.6 ->24.65<25; other3 lanes far away.|
|takeoff_three|Three simultaneous takeoff claims[40,41), Tcapacity2. Third stable-ID acquisition denied; charging capacity irrelevant.|
|landing_four|Four unchanged returns111 and landing[111,112), Lcapacity3. Shifts may remove contention but must be reexecuted.|
|waiting_five|At0 five waiting occupants versusW4, independent of future delay/flight/height.|
|charging_four|Each explicitly99.8%, charging[0,1) at.2pp/s; Ccapacity1 denies second same-time claimant. No auto-rebooking.|
|pad_three|A airborne41, original landing[111,112); B takeoff[115,116). Vertical A lands[~114.9997,~115.9997), competes withB. C takeoff50 distinct.|
|gap_three|Remove A non-milestone nodes45,47: consecutive43->49 is6s>max_gap5. No interpolation/repair or zero-conflict claim.|
|missing_capacity_three|Landing capacity explicitlyunknown; no group has complete resource evidence.|
|chain_tight_three|First READY baseline113,W115,S123,ALL~129; A2 fixed117.5 cannot be silently shifted. Last three fail compile before a full track exists.|
|chain_roomy_five|First ALL READY~129<143. A2 takes off173, airborne174; .8 delivery229, return254, READY256. Battery inherited, no charge reset.|
|remote_twenty|Only A/B intersect at60degrees, others remote. First/second center gaps under slow A are2.5s; minH~22.68m>10. 40tasks and190pairs required.|
|dense_twenty|Twenty diameters atangles0..171 degrees step9. All passcenter at51/101,191/241. C/D are unmodified under every control and still coincide. All40 tasks still complete.|

两机垂直交叉的解析依据：水平速度v与sv、交汇中心时差Δt时，最小水平间距为`sv·|Δt|/sqrt(1+s²)`，仅在投影极小落在共同运动段内适用。错峰时s=1、Δt=2；减速后首次Δt=`2h/v/2*(1/s−1)`。time_combo_two的第一次交汇中，W约6.364m、S约7.028m均不足10m，WS约12.650m；但垂直方案额外约0.6pp会低于储备，因此该输入只有WS通过。这里的结论同时依赖几何与电量，而非只看事件数。

third_intercept_three另有独立位置见证：C从(-111.6,0,110)以7.2m/s行进，55秒时x=-10.8m；ALL的A在同刻约x=-10.7995m、高度约110m，因此产生A/C新接近。未将原方案100m层的垂直分离当作调整后仍存在。

## 5. 逐方法适用条件与失败边界

|方法|本轮成功证据|本轮失败/未知证据|结论限制|
|---|---|---|---|
|BASELINE|safe_two、pad_three|交叉案例、有限池争用、密集20机|无冲突且资源合法时无需干预|
|STAGGER_ONLY|only_stagger_two、chain_tight_three|only_speed/only_vertical、dense_twenty；takeoff基线失败时U|2秒必须足以分离且后继有余量；只覆盖A1|
|SPEED_ONLY|only_speed_two、remote_twenty|time_combo、chain_tight、dense_twenty|0.8的交汇时差和任务链余量都必须足够|
|VERTICAL_ONLY|only_vertical_two、chain_tight|vertical_reserve、pad_three、第三机；landing基线失败时U|必须检测爬降、验证额外能耗和到站资源；只授权A1|
|STAGGER_SPEED|time_combo、remote_twenty|deadline、chain_tight、dense_twenty|时间策略可互补，不能忽视总延迟与新事件|
|STAGGER_VERTICAL|pad_three、chain_roomy|第三机、低储备、tight_chain|额外等待可能改变资源争用窗口，也可能引入新接近|
|SPEED_VERTICAL|third_intercept、remote_twenty|deadline、低储备、dense_twenty|该三机场景SV通过，但再加等待的ALL反而出现接近|
|COMBINED_ALL|only_vertical、chain_roomy、remote_twenty|third_intercept、deadline、低储备、tight_chain、dense_twenty|不是“策略越多越安全”；无普遍优势|

这些是固定授权候选的适用条件，不是相应避让原理的能力上限。V只改A1，S可覆盖A1/A2；二者的任务授权范围不同，不能把后继残余事件解释为“高度方法本身无效”。本轮不扩充授权、生成通用选择器或调整其他飞机。

## 6. 组合收益及配送/资源代价

- time_combo_two：基线2事件，W仍2、S仍1，WS为0且无新增；总送达延后7秒，额外等待2秒，完整模型电量储备通过。V相关候选虽可能改进几何，但起飞储备预检失败，不能用未执行部分的空事件列表宣称清除。
- deadline_two：S送达96秒，W93秒，均不晚于97.5秒；WS送达98秒，ALL约99.999889秒，虽没有接近，仍因deadline拒绝。全部保留DELIVERED事实及late标志，不能改成FAILED订单掩盖迟到。
- third_intercept_three：V新增1事件，WV新增2，SV无接近而ALL新增1。等待不是对任意候选都单调有利；必须对全部设备对重检。
- vertical_reserve_five：A水平往返300m约0.45pp，初始25.7%足够原水平储备；加入约0.6pp垂直代价后约24.65%，低于25%，明确拒绝。
- pad_three：原A降落[111,112)，B起飞[115,116)，基线合法。V使A降落约[114.9997,115.9997)，PAD1在115秒被争用；原资源容量不能在时间重建后省略检查。W/S/V组合的窗口变化须逐方案执行，不按总占用量推断峰值容量。
- chain_tight_three：A2固定117.5秒；A1的READY为基线113、W115、S123、ALL约129秒。失败候选不自动推迟A2。chain_roomy_five则143秒开始，A2在S中174秒飞行、229秒送达、254秒返站、256秒READY，跨任务电量守恒。

等待、飞行或高度转换可能减少窗口末端的站内等待，所以“额外等待2秒”不必然增加整个固定窗口的W池单位秒数；峰值占用和时序才决定是否冲突。完整逐动作占用、各池单位秒、周转状态时长在final-measurements JSON/CSV及原资源台账中，不混成一个加权分数。

## 7. 两组20机/40任务及完整190对覆盖

两组八方法均完成40任务、40订单、完整320秒窗口，unknown=0，完整台账和参考器核验通过。每组190×320=60,800设备对秒。16组各自独立枚举190对、逐双轨迹重算，合计3040对核验；这是独立枚举/分解验证，复用同一检测器，不能冒充独立物理安全真值。

### remote_twenty

|方法|状态|接近/新增|准时/40|总送达延迟s|额外等待s|返站总延迟s|模型消耗Σpp|
|---|---|---|---|---|---|---|---|
|BASELINE|I|4/基线|40|0.000|0|0.000|28.800|
|STAGGER_ONLY|I|2/0|40|2.000|2|2.000|28.800|
|SPEED_ONLY|F|0/0|40|10.000|0|20.000|28.800|
|VERTICAL_ONLY|I|2/0|40|2.000|0|4.000|29.399|
|STAGGER_SPEED|F|0/0|40|12.000|2|22.000|28.800|
|STAGGER_VERTICAL|I|2/0|40|4.000|2|6.000|29.399|
|SPEED_VERTICAL|F|0/0|40|12.000|0|24.000|29.399|
|COMBINED_ALL|F|0/0|40|14.000|2|26.000|29.399|
### dense_twenty

|方法|状态|接近/新增|准时/40|总送达延迟s|额外等待s|返站总延迟s|模型消耗Σpp|
|---|---|---|---|---|---|---|---|
|BASELINE|I|760/基线|40|0.000|0|0.000|35.999|
|STAGGER_ONLY|I|730/8|40|2.000|2|2.000|35.999|
|SPEED_ONLY|I|692/8|40|10.000|0|20.000|35.999|
|VERTICAL_ONLY|I|722/0|40|2.000|0|3.999|36.599|
|STAGGER_SPEED|I|691/7|40|12.000|2|22.000|35.999|
|STAGGER_VERTICAL|I|722/0|40|4.000|2|5.999|36.599|
|SPEED_VERTICAL|I|688/4|40|12.000|0|23.999|36.599|
|COMBINED_ALL|I|688/4|40|14.000|2|25.999|36.599|

remote_twenty仅A/B有60°交叉，其他航线远离。S使两轮中心错时，首次解析最小H约22.678m>10；WS/SV/ALL没有额外清除收益，却增加送达延迟及垂直代价。W/V/WV仍留后继任务的两次接近。

dense_twenty有20条直径航线，角度0..171°、步长9°，中心分别在51/101/191/241秒通过；每对四次，基线190×4=760事件。除了A之外19架无人机的171对不受任何本轮候选控制，仍有至少684次接近；C/D在四个中心时刻均有独立位置见证。S剩692、ALL剩688不是可接受结果；W/S/WS/SV/ALL分别还产生8/8/7/4/4个按既有对应规则定义的新增事件。这些是原设备对的新时间窗，不等于新增设备对；第三机新设备对的证据来自独立third_intercept_three。事件减少且新增事件存在时尤其不能按数量排名接受。

## 8. 27项UNVERIFIED及未测数据

8项来自gap_three的6秒轨迹缺口，8项来自未知降落容量；均在执行前返回，接近数、距离、unknown时长、设备对覆盖等无法计算，为null而不是0。

其余11项在takeoff_three（4项）或landing_four（7项）：候选独立执行完整、所有已声明约束PASS且无接近/unknown，但原基线因资源容量已失败，因此缺少完整可比较基线，无法证明新增事件/unknown相对基线的变化。既有分类器保守保留U。本轮只在新证据表补充`BASELINE_INCOMPLETE_NEW_CONFLICT_COMPARISON_UNAVAILABLE`解释，没有修改分类器或把它们自动升级F。

因此，本轮没有在有效完整检测中得到正的unknown设备对时间或实测unknown增加；“缺口”和“缺证据”边界得到验证，但不能声称正unknown比例增加的连续执行场景也已验证。各完整检测unknown=0不能外推至缺口输入。真实站点容量、Wh功耗、风况/载荷、其他速度/高度范围、真实城市/禁飞区、动态订单与故障组合仍未验证。

## 9. 性能、预算与确定性

环境：Windows-10-10.0.26200-SP0；Python 3.11.9 (tags/v3.11.9:de54cf5, Apr  2 2024, 10:12:12) [MSC v.1938 64 bit (AMD64)]。普通perf_counter、每项3次串行测量；测量时没有并行运行回归。内存探针、RSS和浏览器本轮未测，不引用旧内存或页面数据冒充新结果。

|场景/方法|中位s|范围s|检测中位s|资源核验中位s|事件|轨迹点|台账行|
|---|---|---|---|---|---|---|---|
|remote_twenty/BASELINE|1.271|1.256–1.374|0.332|0.007|2643|2860|440|
|remote_twenty/STAGGER_ONLY|1.436|1.359–1.449|0.357|0.007|2645|2900|440|
|remote_twenty/SPEED_ONLY|1.785|1.661–2.037|0.465|0.008|2688|3760|440|
|remote_twenty/VERTICAL_ONLY|1.647|1.589–1.708|0.422|0.007|2688|3680|440|
|remote_twenty/STAGGER_SPEED|1.600|1.591–1.717|0.424|0.007|2688|3760|440|
|remote_twenty/STAGGER_VERTICAL|1.795|1.715–1.836|0.433|0.007|2689|3700|440|
|remote_twenty/SPEED_VERTICAL|1.792|1.729–2.053|0.453|0.007|2703|3980|440|
|remote_twenty/COMBINED_ALL|1.702|1.691–1.722|0.458|0.007|2704|4000|440|
|dense_twenty/BASELINE|2.544|2.432–2.921|0.878|0.007|2643|2860|440|
|dense_twenty/STAGGER_ONLY|2.582|2.385–3.722|1.102|0.007|2645|2900|440|
|dense_twenty/SPEED_ONLY|3.092|2.883–3.481|1.331|0.008|2688|3760|440|
|dense_twenty/VERTICAL_ONLY|2.765|2.722–2.768|0.970|0.007|2688|3680|440|
|dense_twenty/STAGGER_SPEED|2.916|2.834–3.253|1.040|0.007|2688|3760|440|
|dense_twenty/STAGGER_VERTICAL|3.669|2.784–4.413|1.862|0.007|2689|3700|440|
|dense_twenty/SPEED_VERTICAL|3.066|2.925–3.450|1.083|0.007|2703|3980|440|
|dense_twenty/COMBINED_ALL|3.050|2.993–3.982|1.108|0.007|2704|4000|440|

整次八组研究的总墙钟中位数：only_vertical_two约0.448秒；chain_roomy_five约1.856秒；remote_twenty约15.655秒；dense_twenty约30.670秒（范围28.846–30.882）。详细原始三次时间在normal-run-timing及*-timing.json。检测、资源核验、构建/标注和整体时间分开；未测的子阶段为null，不沿用旧辅助器缺省0作为实测。

**预算口径仍为输入验证30秒、每组执行30秒**，沿用前阶段八组串行研究定义，未改正式默认值；10000事件、10000输出点、3600仿真秒上限保持。八组总计30.670秒不等于单组30秒预算超时。本轮无执行预算中止；两组原编码失败是输入拒绝，不是ABORTED。节点、全设备对及事件没有删减，全部有效版本三次业务结果指纹一致，计时不进入业务指纹。

## 10. 测试、修改范围与数据保护

新增五个研究/测试文件：`experiments/robustness_fixtures.py`、`experiments/run_robustness_study.py`、`experiments/analyze_robustness.py`、`experiments/robustness_test_worker.py`、`backend/tests/test_deconfliction_robustness.py`；另有本报告和新的独立日志目录。没有修改既有八方法、固定计划执行器、检测器、资源参考器或能耗实现。

- 目标/相关测试最终46项通过，59.815秒，其中新增33项、旧性能协议13项；涵盖预注册断言、独立时间/坐标、资源拒绝、任务链、电量、190对覆盖、原编码负向重现、指纹和只读性。
- 初版目标33项有2项失败：测试将原生tuple设备对直接与JSON list比较，修正为相同表示后物理断言通过；只修改测试，原失败日志保留。
- 首次全量838项在200.239秒后有1项旧性能测试失败。隔离诊断证实：新测试把19组完整证据长期留在主测试进程，进程历史峰值1120.277MiB触发旧基准768MiB保护；只执行1步，故障100秒未到，所以失败订单为0。相同基准在新进程43.621MiB下COMPLETED，失败订单为1。没有修改故障行为或把中止当完成。
- 仅调整本轮新测试生命周期：在240秒外层超时保护的自建测试子进程完成全部真实研究调用，主进程保留有原结果指纹的断言视图，不长留所有边证据；正式实验文件仍完整保留。修复后的46项定向/相关测试主进程峰值145.551MiB，旧基准通过。未提高旧768MiB限额、未提高固定计划30秒预算、未跳过任何场景/设备对。这些是回归隔离诊断内存，不是正式场景内存基线。
- 本轮完整后端838项通过，213.561秒；包含P0/P1/P2/P3、统一八组、错峰、速度、垂直、组合、资源、冲突及正常配送回归，不拿旧805数字代替。
- 1792个旧受保护文件全部逐字节SHA256不变，包括159个数据库、6个环境/代理文件，所有旧研究代码和旧输出（含前阶段163份新增证据）均未修改。此前197份旧输出本轮未额外复算，保护依据是字节校验和实际全量测试，不能称为本轮重新跑过197份。
- 正式DeliveryRun、三算法、Station、故障/动态派单、实时API和前端均未修改，未操作或重启8001/8002，也未进行其他服务操作。前端build/lint/test及浏览器本轮未运行。

## 11. 原始文件及复现

全部本轮目录：`E:\mozi\logs\stage3-1-4-4-robustness-20261029-01\`。

- validation-design/frozen-manifest/frozen-inputs：原19份输入及事前人工预期。
- study：原编码全部结果、152行测量、三次重复计时、包含10条状态预期不符的初始日志；不覆盖。
- encoding-amendment-*、encoding-corrected-inputs/study：2份明确修订和原参数不变证明，三次正常测量，16份190对核验。
- active-evidence-index：正式有效版本逐场景路径/SHA；final-measurements.json/csv：152条有效结果、完整性、可比性、约束、资源与成本，未取得的指标为null。
- final-human-truth-check：71条预注册断言全部匹配；final-pair-coverage：3040对的汇总及完整源文件路径；final-summary、environment、normal-run-timing、tests日志、protection-final、artifact-manifest用于审计。

在项目目录运行，所有新输出根目录必须为空的新目录；先准备保护/audit记录后再freeze，不能对已冻结结果反复覆盖：

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING='utf-8'
# NEW应为独立新目录，先创建它
backend/.venv/Scripts/python.exe -m experiments.run_robustness_study freeze --root NEW
backend/.venv/Scripts/python.exe -m experiments.run_robustness_study run --root NEW
backend/.venv/Scripts/python.exe -m experiments.run_robustness_study amend-encoding --root NEW
backend/.venv/Scripts/python.exe -m experiments.analyze_robustness summarize --root NEW
backend/.venv/Scripts/python.exe -m unittest backend.tests.test_deconfliction_robustness
backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests
```

freeze/run/amend顺序可重现原拒绝及修订，文件夹存在会拒绝覆盖。只复现有效版本时可读取active-evidence-index中绑定的完整输入并调用未改动的study，不重建/修改历史。测试读取本轮固定已存输入，报告生成不重新执行或调参。

## 12. 有证据的适用范围及下一步

错峰有效性取决于2秒能产生的最小间距和任务链余量；减速取决于路径夹角、通过时差和允许延迟；高度依赖转换前后接近、能耗与落地资源；组合可以弥补单一时差不足，也会破坏原来有利的第三机时序或deadline。密集场景的结论受固定候选仅调整A的授权范围限制，不是对整个避让原理的否定，也不是系统机数容量结论。

本轮已验证：新几何下的各单独方法成功/失败、只有时间组合通过的案例、组合新增接近/迟到/资源问题、电量/固定后继约束，以及两组20机40任务的完整检测与确定性。部分验证：资源失败基线缺比较证据、编码修订经过反馈的工程处理、单一速度系数/高度层。未验证：正unknown增加场景、真实能耗/站点/真实城市范围、多站点动态故障和实时控制。

可沿原定阶段3.1继续扩大预注册几何/时限/资源覆盖，并在后续独立任务中研究明确授权的更多相关任务候选，再做完整重演；不根据本集合调参后仍称其为独立验证。下一步不应凭“688比760少”部署或自动接受候选。本轮未新增避让原理、通用选择器、AI Agent或实时控制。
