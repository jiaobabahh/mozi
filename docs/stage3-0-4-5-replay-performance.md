# 阶段3.0.4.5：三维历史回放性能诊断与优化

日期：2026-10-27。仅优化历史回放的事件展示与静态断点查询，不更改采样、历史帧、插值公式、配送算法、数据库协议或16架上限。

证据目录：`logs/stage3-0-4-5-20261027-01/`。结论基于本轮浏览器时间线、CPU采样、真实存档逐点对照和重新执行的回归；不把上阶段数字冒充本轮基线。

## 1. 指标定义与上阶段数字的纠正

上阶段“1.28～1.32次/秒”来自 `viewer.scene.postRender` 计数，是**Cesium场景渲染提交回调频率**，不是React提交次数、回放步进频率，也不能直接叫显示器实际FPS。

本轮分开记录：

| 指标 | 方法及边界 |
| --- | --- |
| 页面合成绘制帧频率 | Chrome Performance trace的`DrawFrame`事件，按标记窗口计数/真实经过时间。16机前后均只有一个目标renderer/layerTree参与窗口计数。用于本报告的页面绘制帧率，不等于物理显示器scanout或每个无人机更新频率。 |
| 窗口呈现标记 | 同一trace中`FramePresented`的browser environment标记，约25～29次/秒。属于整窗指标，可能包含没有改变回放位置的呈现；不与DrawFrame或Cesium计数混算。 |
| Cesium提交 | 实际历史viewer.scene.postRender回调次数；可多于合成绘制次数。 |
| rAF间隔 | 页面requestAnimationFrame相邻回调时间的P95；不是GPU绘制时长。 |
| 回放步进 | 对实际ReplayClock.advance的只读包装计数，记录调用前后仿真时间；50ms推进门槛和1/2/4倍速逻辑不改。 |
| React更新 | 当前回放树所处根的commit回调及ReplayPlayer.actualDuration观测。根提交数不等于该组件函数调用数；actualDuration不包括全部DOM提交、样式、布局和GPU工作。 |
| Long Tasks | PerformanceObserver记录>50ms主线程任务，给出数量与总时长。 |
| 按钮/时间轴延迟 | 从真实DOM控件事件进入React，到时钟和Cesium时间一致；事件定位另等待两个rAF。非OS原生输入延迟，不包含自动化CLI往返。最终另通过原生指针点击暂停检查。 |
| 内存 | Chromium performance.memory的近似usedJSHeapSize观测，不是浏览器RSS、GPU内存或生命周期峰值。未强制GC。 |

**物理显示器实际呈现FPS未测量。** 不用Cesium的110次提交/秒或rAF频率替代它。Trace指标来自Chrome帧轨迹，保留名称及所属范围便于复查。

## 2. 环境、存档与公平条件

检查时5177、8004均未监听，原PID不存在；不是继续使用旧后台进程。通过SQLite只读backup复制既有 `logs/stage3-0-4-2-20261026-01/browser.sqlite3` 到本轮 `acceptance.sqlite3`，在空闲5177→8004启动自己的验收进程。没有停止、接管或覆盖8001/8002，也未启动或重启8003；没有修改任何原数据库、`.env`或正式代理配置。

本轮启动器和临时Vite配置在证据目录 `run_backend.py`、`vite.isolated.config.mts`。工作区、5177代理及8004 `/api/build` 均核验为当前后端源码指纹 `9d1a14a02e8f0dc59d1a0c3e2fd01c3dd990842814e2d682b9e588a671abcf9b`；这个指纹覆盖后端/算法，不能独自证明前端版本。前端实际加载通过冻结源码哈希、事件分页DOM、浏览器轨迹和UI验收共同证明。

机器：AMD Ryzen 7 7840H、8核/16逻辑处理器。Chrome156.0.0.0，有头模式；ANGLE/NVIDIA GeForce RTX4060 Laptop GPU，D3D11。CSS视口1037×607，DPR2。前后均使用同一Vite开发环境与React StrictMode，不把结果推广为生产构建或所有硬件的性能。

| 场景 | 既有运行ID | 帧数 | 事件数 |
| --- | --- | --- | --- |
| 5机/20单 | fe06a5f0dde74371af046c9558605f8f | 564 | 579 |
| 10机/60单 | 339f2a36f38e4de68e0c9671817494e9 | 911 | 3591 |
| 16机/120单 | b8a8ff4df6c44db2ad6edd489efdf6d4 | 1404 | 11721 |

所有实验均已结束，本轮不新建实验、不调用实时推进或故障注入。每个场景从500仿真秒开始，分别1×/4×测量；正常窗口目标5秒，按真实经过时间计算。另开同条件4×Chrome Performance窗口，有额外分析器开销，独立报告，不把它的帧率和无trace窗口混用。原始数据为paired-before/paired-after系列，另保留最初的before、clean-before及observer-off-before诊断，不删除慢值。

React检查器是一个测量干扰：首轮CPU采样中匿名注入脚本的 `onCommitFiberRoot → handleCommitFiberRoot → updateFiberRecursively → measureInstance → measureHostInstance` 触发约4.26秒采样自耗时，并伴随强制布局。随后只在本轮浏览器中抑制检查器commit回调，保留轻量计数探针；**前后配对都使用相同抑制条件**。抑制后仍有严重布局和低帧率，说明检查器不是全部根因。最终又开启正常检查器验证新版，并非通过关闭工具制造优化收益。

## 3. 修改前的瓶颈排序与调用栈

### 3.1 大事件列表的DOM与布局，主要瓶颈

`HistoryReplay.tsx` 的HistoryEvents原来每次currentId变化都创建整份事件JSX；16机存档有11721个事件按钮及其子节点。Chrome标记窗口内：

- 原版最大布局对象74032个，单次Layout最高453.246ms。
- 页面绘制约1.37帧/秒，rAF经常间隔数百毫秒，长任务占据窗口大部分时间。
- 时间线有约2718.54ms Layout与688.04ms PrePaint，CPU/任务跨度相互嵌套，不相加当总墙钟。
- CPU采样可见HistoryEvents/JSX构造、React提交及原生布局成本；React actualDuration明显小于长任务总耗时，不能说全是React函数执行。

源码、Layout对象数以及有/无检查器两种诊断共同支持此归因。并未发现每次回放重建全部Cesium航线：map的初始化effect依赖archive，位置更新effect依赖view，路线只在初始化构建。

### 3.2 静态轨迹初始化反复扫描全部事件

`historyReplay.ts` 的discontinuity在每对帧、每架飞机上执行archive.events.some。16机/1404帧/11721事件下，绝大多数普通事件不会造成断点，却反复参与扫描。配对浏览器中的完整轨迹构建为466.9ms，其他诊断出现约933ms；不是每次播放步都重建轨迹，但初始化/重开会重复发生。

readReplay本身已有时间二分定位，没有每步重排全帧；它仍会做设备匹配、事件过滤和状态组装。50个固定时间点的配对中，16机单次读取中位约0.7ms，远小于布局成本，但断点扫描可以复用静态索引。

### 3.3 次要成本及未采用的改动

Cesium更新会扫描实体并为16架更新属性，仍有坐标转换和小对象分配，但CPU采样不支持它是主要瓶颈。新版trace完整剖析中updateHistoryMap累计采样约12.28ms；这个值跨完整profile，非精确单次调用时长，不与标记窗口耗时硬相加。没有为了凑优化修改实体结构或插值。

主线程MinorGC/MajorGC也存在。16机配对标记窗中分别约44.88/31.98ms，修改后约16.89/17.42ms；其他GC子阶段可能嵌套，不能叠加。没有证据表明泄漏或GC是原来数秒阻塞的唯一根因。

代码检查确认：播放effect有cancelAnimationFrame清理，隐藏页会暂停，地图卸载销毁viewer/监听器。本轮没有证据指向重复定时器，不擅自重写回放时钟或减少刷新次数。

## 4. 最小修改

产品仅改三处：

1. `frontend/src/components/HistoryReplay.tsx`：事件列表每页显示100条，增加上一页、下一页、显示当前事件。11721条数据完整保留并可逐页访问；不会只保留“最近100条”，也不会自动切页抢走用户正在看的事件。原始ID、文字、禁用范围及点击事件时间不变。
2. `frontend/src/services/historyReplay.ts`：用WeakMap按archive缓存只读关键断点索引，按事件ID二分找到(left.event_sequence,right.event_sequence]，再检查设备/订单作用域。完整events、frames不改；索引只引用原事件，关闭存档失去引用后可随archive回收，无共享可变运行状态。另有纯分页辅助函数，仅用于展示。
3. `frontend/src/components/HistoryReplay.css`：只补充分页控件排版，不改地图主布局或全局样式。

新增测试 `frontend/tests/historyReplayPerformance.test.mjs`。新增审计工具 `experiments/analyze_replay_traces.py`、`experiments/verify_replay_performance.mjs`、`experiments/verify_replay_storage.py`。浏览器探针与冻结前后源码在专用logs目录，不加入产品运行逻辑。

没有减少采样、删事件、截轨迹、降精度或更改50ms/倍速。新增分页是唯一面向用户的交互变化，属于减少常驻DOM所需的范围；全部事件仍在存档、时间轴状态、回放查询及导出中。

## 5. 前后实测

### 5.1 Chrome帧轨迹，4×有trace窗口

| 规模 | 页面DrawFrame/秒 前→后 | 整窗FramePresented标记/秒 前→后 | Layout累计ms 前→后 |
| --- | --- | --- | --- |
| 5/20 | 49.86→127.98 | 28.92→28.99 | 2030.15→446.54 |
| 10/60 | 4.50→112.56 | 27.36→29.19 | 2706.55→679.61 |
| 16/120 | 1.37→98.68 | 25.04→29.05 | 2718.54→903.53 |

16机绘制帧间隔P95约909.96→31.00ms，最大Layout453.25→13.61ms，布局对象74032→4321。DrawFrame来自目标页面renderer/layerTree；整窗呈现标记变化较小，不能据Cesium提交频率宣称显示器真的达到110FPS。

### 5.2 无trace正常/快速播放窗口

| 规模 | Cesium提交/秒 1×前→后 | Cesium提交/秒 4×前→后 | 4×步进调用/真实秒 前→后 | 4×rAF间隔P95 ms 前→后 | 4×长任务 数量/总ms 前→后 |
| --- | --- | --- | --- | --- | --- |
| 5/20 | 50.36→133.66 | 59.84→137.50 | 17.16→17.99 | 48.5→7.1 | 9/561→0/0 |
| 10/60 | 5.22→118.97 | 5.14→117.30 | 5.14→17.99 | 291.7→20.7 | 26/4706→0/0 |
| 16/120 | 1.64→109.99 | 1.37→110.36 | 1.37→17.59 | 833.3→20.7 | 10/5581→0/0 |

没有通过少更新来提速：时钟门槛不变，可实际执行的推进次数增加。仍非所有窗口零长任务：新版16机1×窗口记录124ms长任务总量，保留在原始数据；检查器正常开启的新版16机另测约105.4/105.6次Cesium提交/秒，两窗无长任务。小规模早期旧版窗口约87～96次提交/秒，配对窗口约50～60，说明有系统/GC波动；不使用单次结果推导普适加速倍数或显著性结论。

### 5.3 React、纯函数与响应性

4×回放树所处根的提交记录数：5机102→111、10机38→108、16机15→105。ReplayPlayer.actualDuration累计观测：451.6→346.7ms、466.3→504.3ms、747.9→596.9ms。10机累计值增加，原因至少包含完成了更多更新，不能只凭累计量判断单次更慢；原始记录保留，不宣称所有指标都下降。根提交还包含后台工作台更新，不能当作时钟调用数。

| 纯函数，固定50个时间点后测完整轨迹 | 5/20 前→后 | 10/60 前→后 | 16/120 前→后 |
| --- | --- | --- | --- |
| readReplay中位ms | 0.10→低于计时分辨率 | 0.20→0.10 | 0.70→0.30 |
| buildReplayTrails ms | 14.0→1.8 | 61.0→4.4 | 466.9→8.0 |

这是已加载存档上的函数测量，不是网络/JSON解析或端到端加载总时长，也不把零读数当作真正零成本。

16机控件，每类三次，记录中位：

| 操作 | 前→后 ms |
| --- | --- |
| 播放至时钟及地图开始变化 | 1221.5→108.2 |
| 暂停至时钟与地图一致 | 440.7→20.8 |
| 单步 | 432.5→28.3 |
| 时间轴定位525.25秒 | 635.7→26.5 |
| 同一故障事件定位20秒（单次） | 858.8→30.6 |

为补足响应性基线，保存优化文件后，仅在本轮可核对的三个文件上临时恢复冻结旧版、重载页面测量，再通过哈希检查恢复优化版。没有切换数据库或服务，没有用新算法猜旧结果。原版阻塞时原生自动化坐标曾因元素被canvas覆盖而失败；控件计时使用真实DOM事件进入React，非原生指针时延。最终新版原生指针暂停操作通过，时钟冻结。

### 5.4 内存观测与限制

4×窗口近似usedJSHeapSize，MiB：

| 规模 | 旧版窗口开始→结束 | 新版窗口开始→结束 |
| --- | --- | --- |
| 5/20 | 132.27→148.13 | 341.92→362.67 |
| 10/60 | 152.74→175.05 | 156.33→153.29 |
| 16/120 | 276.23→232.79 | 197.27→202.07 |

**5机新版观测更高，不能隐藏。** 本轮浏览器多次加载/重载、DevTools对象保留和未控制GC使这些窗口并非可比较的稳态保留堆基准；不能把16机下降宣传为全面内存优化，也不能仅据5机值认定产品泄漏。浏览器RSS、生命周期峰值、GPU内存、长期循环打开后的稳态保留量未测量。WeakMap生命周期是代码确认，不替代泄漏压力验证。

## 6. 数据与功能一致性

`verify_replay_performance.mjs`加载冻结的旧reader和当前reader，使用同一份真实存档：

- 2879个原始帧全部保留。
- 5755次检查点/区间中点读取对照，加15891次逐事件时间读取对照；事件可能同刻，不能当作15891个独立时间样本。
- 整个ReplayView深比较：位置、高度、电量、阶段、订单归属、attempt、故障状态、事件顺序、时间、指标、gap提示均一致。
- 轨迹所有分段和每个坐标完整相等，16机仍为1764段，不用重采样减少绘制对象。
- 拼接全部事件页面与原始事件列表完整一致；每个原始对象、ID、顺序和内容保留。
- 输入的帧/事件/详情内容哈希前后不变；没有重新执行调度算法。

真实浏览器验证：16架实体及航线存在、播放后移动、原生暂停后冻结、故障/恢复状态展示、末页仍有第11721条COMPLETED事件、118页可达及“显示当前事件”定位。页面错误和console error为0；截图 `after-desktop.png`，结构及结果 `final-browser-result.json`，网络记录证明没有配送POST或8001/8002访问。

控件和时钟的起点、终点、倍速、断点、缺失历史兼容还由既有单元测试覆盖；不把历史回放的终点当作新实时仿真自然停钟验收。本轮不创建新实时运行。

六次真实HTTP JSON/ZIP导出成功，ZIP内JSON与独立JSON一致、全部CSV解析。5机和16机四个文件与阶段3.0.4.2真实Chrome下载原件逐字节相等；10机没有旧浏览器下载原件，明确使用重复导出字节一致和内容解析验证，未编造旧文件。导出、取消、异常清理的自动化回归本轮重新通过。

## 7. 自动化回归与保护

- 受影响的historyReplay、恢复与新增分页/断点用例：**20项通过**。
- 前端完整：**110项通过**；build包含TypeScript编译成功；lint退出码0，保留ScenarioWorkbench.tsx:77/145原有两条警告，无新增。
- 后端完整unittest：**367项通过，47.558秒**。
- 148个既有SQLite的表集合、行数及逐行内容摘要未变；6个原环境/代理文件SHA一致。不是按文件修改时间冒称内容不变。
- 本轮acceptance.sqlite3内容与原历史库在所有请求前的内容一致，证明复制库的历史查询、回放和导出没有产生新业务写入。
- 源码校验显示既有文件只改三处回放文件，后端/算法/机队上限均未变。

证明文件：`storage-proof.json`、`protected-before/after.json`、`environment-before/after.json`、`acceptance-copy-readonly-proof.json`、`replay-equivalence.json`及各测试日志。

## 8. 复现与交付文件

```powershell
Set-Location E:\mozi
node --test frontend/tests/historyReplay.test.mjs frontend/tests/historyReplayPerformance.test.mjs frontend/tests/deliveryRecovery.test.mjs
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING = 'utf-8'
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
node experiments/verify_replay_performance.mjs logs/stage3-0-4-5-20261027-01
backend\.venv\Scripts\python.exe -m experiments.verify_replay_storage --output logs/stage3-0-4-5-20261027-01
```

Chrome DevTools可直接加载 `paired-before-*-trace.json` 和 `paired-after-*-trace.json`。每个trace用`mozi-replay-measure-start/end`标记测量窗；包含CPU采样、布局、绘制、GC及用户操作。CPU函数摘要覆盖整个trace（含启动/停止），timeline汇总按标记窗裁切，不能混算。URL中的地图参数已脱敏。

浏览器脚本 `measure_browser.py`、`controls.py`、`final_browser.py` 只操作自己命名的会话；`measurements.csv`、`measurement-summary.json`保留全部配对数值。探针关闭后恢复clock/hook并释放引用，不进入产品代码。最初诊断与操作等待错误日志保留：浮点终点显示一位小数导致等待条件错误，已修正探针，没有修改产品时间精度。

当前复查入口仍为 `http://127.0.0.1:5177/`，API8004，使用本轮专用历史副本。本轮开始时这些端口没有旧进程，因此为必要验收新启动；最终保留供复核，进程/路径见startup.json、own-pids.json、services-final.json。只关闭自己的自动化Chrome，未接管旧服务。不要在端口已占用时重复运行启动器；原始环境和数据库不替换。

## 9. 剩余问题

1. 现有全部路线同时显示仍密集；本轮保留所有1764段，不以隐藏航线换取指标，也不进行无关地图设计。
2. 当前仍一次加载完整帧/事件并重建订单快照；更大型存档会增加加载与保留堆，本轮不引入复杂存储或Worker方案。
3. readReplay仍有普通事件过滤和少量对象分配，未全部索引化；其成本已小于主要布局开销，不继续无证据重构。
4. 分页意味着用户需要翻页或使用“显示当前事件”查看远处事件；这是明确的展示取舍，历史数据未删减。未开发全文事件搜索。
5. 未验证生产构建帧率、物理显示器呈现FPS、低端GPU、所有浏览器、窄屏性能、长期保留堆和浏览器总RSS。一次窗口零长任务不代表永久无卡顿。
6. 16架上限、20架未验收状态保持不变；不以本轮回放提速推断更大机队的调度、空间安全或浏览器容量。

本轮在同一真实存档条件下改善了大型历史回放绘制与交互响应；正确性与保护检查通过。结论限定于上述开发环境和测量窗口，未宣称所有内存或硬件显示指标都已解决。
