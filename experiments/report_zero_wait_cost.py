"""Build task42 report from completed, verified measurements only."""
import collections
import csv
from pathlib import Path
import re
import statistics

from experiments.run_multi_task_staggering import read
from experiments.zero_wait_cost_study import ROOT


def report(root):
    v=root/'validated';proof=read(v/'verification.json');assert proof['status']=='PASS'
    summary=read(v/'paired-summary.json');protected=read(root/'protection-final.json');assert protected['status']=='PASS'
    log=(root/'tests-backend-full.txt').read_text(encoding='utf8')
    match=re.search(r'Ran (\d+) tests in ([\d.]+)s',log);assert match and log.rstrip().endswith('OK')
    records=summary['records'];by={mode:[r for r in records if r['mode']==mode] for mode in ('PLAIN','ACCELERATED')}
    median={k:statistics.median(r['seconds'] for r in rows) for k,rows in by.items()}
    savings=[p['seconds']-a['seconds'] for p,a in zip(sorted(by['PLAIN'],key=lambda r:r['repeat']),sorted(by['ACCELERATED'],key=lambda r:r['repeat']))]
    comparison=read(v/'four-way-comparison.json');initial=read(root/'initial-audit.json')
    with (v/'final-task-wait-cost.csv').open(encoding='utf8') as f:costs=list(csv.DictReader(f))
    costs_by=collections.defaultdict(list)
    for row in costs:costs_by[row['drone_id']].append(row)
    table=[]
    for did,rows in sorted(costs_by.items()):
        old=[float(r['old_wait_seconds']) for r in rows];new=[float(r['new_wait_seconds']) for r in rows]
        table.append(f"|{did}|{old[0]:g}/{old[1]:g}|{sum(old):g}|{new[0]:g}/{new[1]:g}|{sum(new):g}|{sum(old)-sum(new):g}|")
    perf=[]
    for mode,label in [('PLAIN','完整重演控制'),('ACCELERATED','预筛选＋有界缓存')]:
        rows=by[mode];c=rows[0]['counts'];samples=[r['seconds'] for r in rows]
        perf.append(f"|{label}|{c['raw_proposals']}|{c['unique_vectors']}|{c['duplicate_proposals']}|{c.get('prescreen_calls',0)}|{c.get('prescreen_rejected',0)}|{c.get('full_cache_hits',0)}|{c['full_executions']}|{median[mode]:.6f}|{min(samples):.6f}–{max(samples):.6f}|")
    compare=[]
    for name,row in comparison.items():
        m=row['metrics'];compare.append(f"|{name}|{m['conflicts']}|{m['total_wait_seconds']:g}|{m['total_delivery_delta_seconds']:g}|{m['on_time_orders']}/40|{m['pairs']}/190|{m['unknown_pair_seconds']:g}|{row['classification']}|")
    trace=read(v/'paired-study/ACCELERATED-1-trace.json');rounds=' → '.join(str(int(r['after_wait_seconds'])) for r in trace['rounds'])
    selected=next(r for r in records if r['mode']=='ACCELERATED');g=read(v/'independent-geometry-proof.json')
    text=f'''# 任务42：3.1.4.8 零冲突约束下的多机错峰效率优化

日期：2026-10-30（Asia/Shanghai）。项目：`E:\\mozi`。

**结果：在本次冻结20机／40任务合成模型中，总显式等待和总送达延迟均从760秒降到658秒，减少102秒（13.4211%）；接近与unknown仍为0，40单全部准时，190对及完整资源/电量约束通过。** 这不是全局最优证明，也不代表真实飞行安全。

搜索效率的确定改进是每次完整重演62→54次，少8次（12.9032%）。三次同输入、同候选流的配对计时，搜索中位数{median['PLAIN']:.6f}→{median['ACCELERATED']:.6f}秒。墙钟收益有限且有波动，不能将调用数减少直接描述成同等比例加速。首版缓存/预筛选曾退化，原始失败测量也保留。

证据目录：`E:\\mozi\\{str(root).replace('/',chr(92))}`；最终实验在`validated`，根目录`paired-study`是保留的首版试测，不混为同一版本样本。

## 1. 760秒的成本与模型审计

读取任务41保存的零接近候选、完整轨迹、资源台账和绑定原件，复用任务40的Context/P3内核。原计划、资源、deadline、服务、空间路径和检测配置均未改变。

760=首批任务380＋后继任务380。原等待多重集合每批均为0,2,4,…,38。对本场景同批20项任务，原始运动相同速度、相同中心通过时刻；相同等待会在中心同时接近，因此每批必须有20个不同的非负等待。如果只用2秒网格，每批和至少380，两批至少760，且任务41已达到这个下界。**这只证明该固定模型的2秒网格下界，不能外推到1秒或连续时间。**

本轮明确采用1秒研究步长，没有改变H=10m、V=5m、max_gap=5s、[0,320]窗口或正式执行预算。1秒网格的不同非负整数必要下界为每批190、两批380秒，但角度分离等还会提高可行代价；没有证明658秒最优。

760秒是既有协议对每项任务开始时刻绝对偏移的求和，**不是整个窗口内物理站内占用的求和**。对种子，每机首任务真实取货前空闲为10+w秒，后继前空闲为37秒，终态后站内停留随w减少。W池含取货和周转，完整窗口总占用3520单位秒。`task-wait-cost.csv`与`drone-wait-cost.csv`分别记录40任务/20机的偏移、实际时刻、空闲、deadline余量和独立直线分离余量。

## 2. 逐机等待成本及得到完整验证的调整

下表每格两个数对应该机任务1/任务2，单位秒；40行细表见`validated/final-task-wait-cost.csv`。

|机|原两任务等待|原合计|新两任务等待|新合计|减少|
|---|---:|---:|---:|---:|---:|
{chr(10).join(table)}

主要约束来自接近分离。此场景的deadline最小余量从41秒增至44秒，同机后继前READY间隔仍37秒；有限资源容量20、初始电量50%与25%储备均有余量，不是本组主要瓶颈。该判断来自原台账、预算及完整重演，不代表其他稀缺资源场景也充足。

哪些等待可减少，用实际通过的候选说明，而非任意把等待分摊为独立因果贡献：19架、38任务的偏移减少；A/B及E至P每任务减3秒，C/D/R/S每任务减2秒，Q每任务减1秒，T不变。三轮最优总量为760 → {rounds}。成组缩短在本范围优于单项改变；交换、成对转移和同机重分布也实际枚举，未改变任何任务/无人机归属。

并非所有等待都是冗余。例如最终A/R同向出航的中心时差3秒，独立最小距离约10.505m；在其他机不变时再缩短A会破坏分离。未枚举的联合重分配仍可能改善，不能由单项失败断言整体无解。

## 3. 搜索范围和严格接受规则

新增独立研究模块`backend/zero_conflict_wait_optimization.py`，协议`mozi-zero-conflict-wait-cost-request-v1`。请求绑定Context、任务41种子、原BASELINE结果、模型/预算和全部参数，沿用原显式逐任务绝对等待协议，不修改已有模块。

固定参数：步长1秒、单任务等待≤38秒、总等待不超过原760秒、最多72个原始提案、3轮、180秒搜索时钟。原执行预算仍30秒、10000事件、10000输出点、3600仿真秒。

每轮从当前完整零接近方案按固定顺序构造有限邻域：

1. 对前6个不同正等待阈值和最大阈值的后缀任务组统一减1秒。
2. 最高等待的4机整链减1秒；最高2机各任务分别减1秒。
3. 最高2机与最低正等待机逐链位置成对转移或交换等待。
4. 最高2机在同机两任务间作−1/+1秒显式重分布。

按稳定机ID破平局。所有变更都是新候选中明列的绝对时刻，不自动移动后继或充电窗口、不重派单。原生P3和源绑定模型的时间/资源编译均复用已有纯函数。

候选必须完整完成40任务、190对、零接近、零unknown、40单准时，固定归属/资源/能量/任务链通过，才参与总等待、总送达延迟、稳定向量的字典序比较。没有把COMPLETE当成通过，也没有将旧752/756秒非零接近方案重新标为可行。

本轮共63个原始提案，1个超显式等待边界，62次评估请求，59个不同向量，3次自然重复（最大阈值后缀与单机整链操作重合）。同一候选ID由规范化向量确定，避免仅名称不同导致假缓存命中。最佳候选首次出现在第{selected['best_found_position']}个提案，停止于ROUND_LIMIT；不是全网格穷尽或全局最优。

## 4. 预筛选与安全复用

普通控制与加速路径使用**同一场景、同一1秒网格、同一候选顺序、同一72提案/3轮/180秒上限**。普通控制对所有62次有效请求完整重演，作为检验优化的对照，不与任务41不同搜索范围的耗时混比。

加速路径：

- 缓存绑定计划、资源、能耗、检测配置、预算、原基准和规范化向量。完整结果最多4项，以不可变JSON字节保存；命中后解析为新树，调用方不能修改缓存。不同候选绑定不能混用。
- 缓存原始里程碑、只读ENU运动单元；已平移单元最多256项，设备对预筛证据最多1024项，均限定于一次冻结搜索，没有持久化全局缓存。
- 使用原编译器检查READY、充电、服务、窗口与订单release/deadline，再由原资源参考器检查原子预约和共享池。
- 仅对有完整源证据的ENU线性运动单元，寻找一个**保证出现在实际重演采样时钟中的节点时刻**，若水平/垂直距离都确定进入阈值，输出原始单元、位置、时间和比例的拒绝证据。0.1毫米守卫只避免浮点边界误拒，不放宽正式阈值。原生WGS84插值路径没有这类证据时不使用空间预筛。
- 没找到拒绝证据、缺证据或处于边界，仍进入完整重演；预筛从不输出可接受、安全或全机队零接近。最终保留方案来自完整重演，并在三次重复中核对，不以局部设备对取代190对。

配对验证对每个优化拒绝逐项查找普通完整执行中的同设备对、同一时刻接近区间；全部相符。对每个幸存/完整缓存候选，结果指纹与普通完整执行一致。六次搜索的候选向量流、接受布尔序列、选中方案和决策指纹完全一致；优化路径的计数/证据自然不同，不声称两种日志整体字节相同。

该预筛刻意不完备：除5个确定拒绝外，另有9个非零接近候选仍进入完整执行并被拒绝。没有节点时刻的拒绝证据不代表连续运动区间安全；最终全机队连续检测保留了这层检查。`validated/operator-summary.json`另外记录六类操作的枚举、零接近通过与成为最优的次数，只有成组后缀缩短在本轮降低了当前最优成本。

## 5. 等待效果与四组对照

前三组只读复用任务41原件，保持原先失败结论。下表单位为仿真秒，准时分母全部40单，设备对分母190。

|方案|接近区间|总显式等待|总送达延迟|准时|覆盖|unknown设备对秒|研究结论|
|---|---:|---:|---:|---:|---:|---:|---|
{chr(10).join(compare)}

新方案比原零接近候选少102秒（13.4211%），平均每单偏移19→16.45秒，最大单任务38→35秒，最晚送达269→266秒。752/756秒方案仍分别有12/8个区间，不能因本轮找到更低等待的另一向量而改变旧结果。

## 6. 全任务链、轨迹与分离证据

新候选完整执行40任务、190对、60800已知设备对秒，unknown=0；全队140预约、440台账行、无未释放资源，原分配和任务链不变。取货/交付仍各30秒；所有原运动节点ID/坐标和必需时间映射保留，0,5,…,320秒采样均存在。7580点比种子7180点更多，不存在通过删采样提速。

两次任务的开始分别为10+w、150+w；送达91+w、231+w；到站111+w、251+w；降落112+w、252+w；周转/READY113+w、253+w。本组同机两项等待相同，因此后继空闲仍37秒；最晚READY288秒。所有节点和实际事件逐项核验，不把到站当可用。

W占用仍3520单位秒，PAD80、T40、L40；峰值W20、T/L/PAD1，充电没有占用。总量相同不表示时序相同：起飞和降落分布前移，终态停留增加。真实空闲和偏移成本分别列出，未虚构站点实际容量。

模型耗电约35.999434个百分点之和，单机最终约48.200028%，高于25%储备，跨任务继承与守恒通过。当前按距离扣电，静止耗电为模型假设；Wh未测量，不能据此推断真实等待能耗。

独立几何参考对190对逐一核验，原ENU直径、15m/s速度和既定动作时间未变：同向航段最小水平距离{g['minimum_same_leg_horizontal_m']:.9f}m；出航/返航互遇的直线下界{g['cross_leg_lower_bound_m']:.9f}m；端点到其他航线下界{g['endpoint_to_other_line_lower_bound_m']:.9f}m。实际轨迹A/R在58.5秒的原始括号重建与手算10.505041m一致。

这也揭示代价：相对任务41约11.480503m的最小水平距离，最低分离余量从约1.48m降至约0.505m。虽然当前精确模型仍零接近，面对未建模扰动的稳健性没有因此得到证明。独立逐对检测审计190/190通过；同一检测器的覆盖核验与闭式几何参考分别记录，不混称两套独立检测算法。

## 7. 搜索性能：保留退化，报告实际收益

环境：Python{summary['python']}，{summary['platform']}，{summary['processor']}。计时为perf_counter墙钟，源校验/Context准备单列；搜索计时含绑定、索引及全部候选处理，不含最终结果指纹构建和文件写入。没有启用tracemalloc，不引用旧内存峰值。

### 7.1 首版试测与定位

首版完整重演控制118.651503秒，预筛/缓存137.182235秒，反而更慢；另一次预筛/缓存137.867859秒。首版没有完成三组配对，不能当作三次统计。本轮仅停止了核对命令行后的自建任务42 Python子进程8808，取消尚未完成的重复；没有操作8001/8002或其他旧服务。所有完整样本、终止说明与源码快照保留在根目录`paired-study`、`pilot-stop.json`和`before`。

阶段计时显示首版缓存额外开销显著。cProfile对相同7个预筛候选记录约600万次调用，时间平移被重复调用115932次，Fraction构造356788次；`_pair`累计约1.848秒。完整结果深复制的开销还出现在单次评估计时之外，搜索总时间与评估时间差约24秒，不能隐藏。

最小修正仅在新研究模块中完成：完整结果缓存改为不可变JSON字节、命中时新解析；只读轨迹单元的平移结果建立有界缓存，并把缓存保存/加载与预筛耗时纳入侧通道。没有变候选、模型或检测语义。根目录旧试测快照与23份文件单独SHA冻结，未覆盖。

同样7个候选的修正版cProfile诊断约78万次调用，时间平移5536次、Fraction构造16608次；预筛诊断约0.336秒，首版约2.084秒。二者均是探针诊断，不替代下面的普通计时，也不外推为完整搜索的加速倍数。

### 7.2 修正版同输入、同预算三次配对

|路径|原始提案|不同向量|重复提案|预筛调用|据证拒绝|完整缓存命中|完整重演|搜索中位秒|范围秒|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
{chr(10).join(perf)}

三组执行顺序为普通/加速、加速/普通、普通/加速，顺序运行，不用并行压力制造差异。每次少8个完整重演，来源为3个相同向量完整缓存命中、5个有确定证据的预筛拒绝。普通路径包括这些重复/拒绝候选的完整重演，覆盖全部候选选择，因此可逐一审计。

逐对墙钟节省秒：{', '.join(f'{s:.6f}' for s in savings)}。中位搜索时钟减少{median['PLAIN']-median['ACCELERATED']:.6f}秒（按两组中位数比约{(1-median['ACCELERATED']/median['PLAIN'])*100:.3f}%）。样本只有3对，范围存在波动；这里只报告本机有限收益，不声称显著或普遍加速。修正版索引和缓存的诊断性能见`after-preview-profile`，探针计时不混入普通运行。

三次普通各62次、加速各54次，共348次实际完整重演；唯一候选、拒绝数和决策均可对照。原有任务41原件复用不计为本轮新执行；首版试测与被中止的未完成轮不混入该348次计数。

## 8. 测试、保护与剩余瓶颈

本轮目标18项测试通过（含普通/加速同决策、缓存隔离与失效、缩短引入新接近、交换归属、前后继、资源/超时预筛、预算耗尽、重复只读）。初次测试把固定A作为唯一等待承担者，忽略了允许交换后的等价方案；已修正为独立总成本4秒及显式任务时刻的断言，初次失败日志保留，未改变模型以迁就测试。

本轮完整后端回归：**{match.group(1)}项全部通过，{match.group(2)}秒**，0失败，包含新18项，不叠加计为额外独立总数。覆盖既有P0/P1/P2/P3、任务40/41、资源、冲突、速度、垂直及组合研究。前端未修改，本轮未运行前端build/lint/test或浏览器，不使用旧成绩。

**{protected['protected_count']}个既有文件SHA全部相同**，含{protected['database_count']}个数据库及6个环境/代理文件。没有修改正式DeliveryRun、三种核心配送策略、故障/动态订单、Station、API、前端或旧研究模块。没有真实历史写入或服务启动/重启。新输出在独立目录，首版不佳结果也保持不变。

仅新增研究实现`backend/zero_conflict_wait_optimization.py`、配对脚本`experiments/zero_wait_cost_study.py`、核验脚本`experiments/verify_zero_wait_cost.py`、本报告生成脚本、目标测试及本报告；原有Context与执行器均未编辑。

目前主要瓶颈仍是54次完整执行，尤其事件/快照、全队冲突检测及完整结果序列化；完整缓存保存自身也有成本，实际命中只有3次。大量通过预筛的非最优零接近方案仍完整重演。可在后续单独研究有证明的目标下界拒绝或更紧的有界复用，但本轮没有把目标支配或局部筛选伪装为完整验证，也没有证明658秒最优。

下一步应先研究更低等待是否值得减少分离裕量，并在新冻结验证集检查紧资源、紧deadline、非对称任务及小扰动边界；继续既有错峰研究，不进入实时控制、新避让原理或AI Agent。

## 9. 复现与证据

PowerShell，`E:\\mozi`：

```powershell
$env:PYTHONPATH='E:\\mozi;E:\\mozi\\backend'
$env:PYTHONIOENCODING='utf-8'
backend/.venv/Scripts/python.exe -m unittest backend.tests.test_zero_conflict_wait_optimization -v
backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -p 'test_*.py' -v
```

复现实验选未存在的新目录，先建立该目录的既有文件保护清单`protected-before.json`；不要复用本次目录覆盖证据：

```powershell
backend/.venv/Scripts/python.exe -m experiments.zero_wait_cost_study freeze --root logs/task42-reproduce-new
backend/.venv/Scripts/python.exe -m experiments.zero_wait_cost_study run --root logs/task42-reproduce-new
```

主要文件：

- 根目录`initial-audit.json`、`task-wait-cost.csv`、`drone-wait-cost.csv`：初始成本与2秒网格下界。
- `validated/validation-design.json`、`request.json`：实验前冻结的来源SHA、搜索参数、顺序与人工预期。
- `validated/paired-study/*-trace.json`：全部63提案、完整结果摘要、拒绝原始证据、缓存来源与接受决定。
- `validated/paired-study/*-measurements.json`、`paired-measurements.csv`、`paired-summary.json`：完整三次配对原始测量。
- `validated/paired-study/ACCELERATED-selected.json.gz`：完整最终轨迹、资源、能量、订单和事件；`selected-pair-audit.json`核验190对。
- `validated/final-task-wait-cost.csv`、`four-way-comparison.json`：最终40任务成本和保留的非零接近对照。
- `validated/independent-geometry-proof.json`、`minimum-position-witness.json`、`verification.json`：独立参考、原始位置及逐候选控制一致性。
- 根目录`before`、`pilot-manifest.json`、`pilot-stop.json`：退化版本与诊断，未隐藏或覆盖。
- 测试日志、`protection-final.json`和`artifact-manifest.json`：回归及不变性。

搜索决策指纹：`{selected['decision_fingerprint']}`。

最终结果指纹：`{selected['selected_result_fingerprint']}`。普通/加速及三次重复的对应业务结果一致；实现计数、计时和预筛证据分别保存，不混入业务指纹。
'''
    target=Path('docs/stage3-1-4-8-zero-conflict-efficiency-optimization.md')
    with target.open('x',encoding='utf8') as f:f.write(text)
    print('WROTE',target,flush=True)


if __name__=='__main__':report(ROOT)
