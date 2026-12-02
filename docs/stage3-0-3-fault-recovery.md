# 阶段 3.0.3：故障恢复与任务安全重分配

日期：2026-10-25。仅软件仿真。本阶段没有真实救援飞行、地面回收、空中交接或真实飞行安全能力。

## 1. 架构审计与最小方案

修改前已核对运行、滚动调度、策略、API、存储、评价、记录、回放、导出及相关前端。

| 问题 | 原有事实 | 本轮方案 |
| --- | --- | --- |
| 是否区分取货阶段 | job 有 start、pickup_at、depart_at、delivered_at、return_at；PICKUP 表示到达取货点，DELIVERING 表示取货服务结束 | 不把到达取货点当成已证明货物交接完成 |
| 货物保管与位置 | 没有货物保管字段；只有订单与飞机关联、航线和阶段 | 新协议增加 cargo 投影及来源证据；归属不明不重派 |
| 故障后订单 | 未送达订单直接 FAILED；应急下降 30 秒后故障机停用 | 区分尝试失败和最终订单失败，合格订单重新入队 |
| 分配历史 | 一个订单对应一个 job，没有独立任务尝试 | 新增稳定 attempt_id 和完整尝试记录，保留原订单 ID |
| 等待、互斥、自然结束 | 3.0.2 已有全局队列及完整结束屏障 | 复用，只改恢复订单的入队和统计适配 |
| 历史与导出 | 有实际帧、订单变化、事件和只读导出 | 增加尝试、货物、恢复判定，原格式保持可读 |

恢复是显式、创建时冻结的功能：API 的 `recovery_enabled` 默认 false，且仅可与 `dispatch_mode=rolling` 一起开启；新实时创建表单默认勾选，可以关闭。旧运行、旧实验和旧算法研究不会自动启用恢复。`shortest`、`nearest`、`distance_eta` 的策略函数及其容差规则没有修改。

可信环境：5175 使用已有验收 Vite 配置代理到 8002；8002 使用项目虚拟环境、已有隔离启动器和原验收数据库。修改前后分别核验本地、8002、5175 `/api/build` 指纹相同。最终后端源码指纹：

`50a80a2b61d4b5e2ab6f387ecba25a7b9a80d77c80dcf0bfeed01dbdb62176f2`

未请求、停止或接管 8001，未更改环境文件、密钥或数据库表结构。

## 2. 货物归属与恢复资格

新协议 `uncollected-recovery-v1` 的 cargo 来源是**模拟假设和已存任务时间线/事件**，不是传感器测量。取货点仍使用订单的原始局部坐标，不把它误称为飞机所属配送站。

| 故障时证据 | cargo | 处理 |
| --- | --- | --- |
| 有效来源证据，尚未到达 pickup_at | AT_PICKUP，holder=null | 可申请重新入队 |
| 取货服务进行中，即 pickup_at 至 depart_at | UNKNOWN | 禁止自动重派 |
| depart_at 之后、送达之前 | ON_DRONE，holder=原机 | 最终失败，不凭空从原取货点再取一次货 |
| 已有 DELIVERED 事件 | DELIVERED | 禁止重派，返站故障不撤销已送达结果 |
| 证据缺失、显式 UNKNOWN、时间线阶段顺序无效 | UNKNOWN | 禁止自动重派 |
| 已失败、拒绝、手动结束或其他不可恢复终态 | 遵守原终态 | 不重新开启订单 |

在取货、取货完成、送达的相同时刻，仍沿用“故障先于该时刻里程碑”的确定性顺序。边界证据不足时保守拒绝恢复。cargo 在快照和历史帧中由已保存的来源、当前尝试时间线和里程碑投影；检查点保存来源与故障时判定，恢复查询不会重新运行派单算法。

默认最多 **2 次重派，即总共 3 次尝试**；API 可在创建时设置 1–3 次。每次已经失败的原飞机不再作为本订单恢复候选；飞行故障机仍永久停用。本轮没有维修后复飞。

## 3. 状态机与不变量

正常：登记 → 到达 WAITING → 分配 attempt 1 → 取货 → 配送 → 送达 → 返站。

合格故障：原尝试取消 → `ATTEMPT_INTERRUPTED`（尝试 FAILED）→ `RECOVERY_QUEUED` → 原订单 WAITING → 健康空闲机分配新尝试 → `ORDER_REASSIGNED` → 送达/返站。

不合格故障：原尝试取消 → 记录 cargo 和拒绝理由 → 订单最终 FAILED。若重派次数耗尽、没有健康可行候选、原截止时间无法满足，则 `RECOVERY_EXHAUSTED`，订单最终 FAILED，不无限等待。

- 原订单 ID 不变，稳定尝试 ID 为 `订单ID::attempt:序号`。
- `run.jobs` 继续只保留每个订单的最新 job，避免破坏现有地图、订单查找和资源占用逻辑。历史失败 job **没有丢弃**，完整保存在 `recovery.attempts[].job`。
- 取消原尝试后才能分配新尝试。同一订单不会同时有两个有效配送 job；旧机应急下降只是已中断尝试的有限过程，不再执行配送。
- 故障机显示原中断尝试，新机显示当前尝试。两者可能关联同一订单的历史，但不是同时持有货物。
- 新候选仍通过原载重、电量、站点/位置、航线、充电及 deadline 约束，再调用原 `select_candidate`。
- 其他健康飞机忙碌时保留 WAITING，返站后重新评估；不抢占已有任务。
- 原订单释放时间、截止时间和取送点不变，不通过重派刷新 deadline。
- 里程碑去重键增加 attempt_id，避免旧 DEPARTED 吞掉新尝试起飞；DELIVERED 按最终有效尝试只记一次。
- 故障幂等和输入幂等沿用既有稳定标识及持久化事务。相同故障和请求不会产生第二份恢复任务。
- 暂停不触发故障或恢复调度；恢复继续后按同一事件序列推进。
- 等待恢复属于既有 WAITING 屏障；故障应急属于既有有限应急屏障。完成重派后仍需返站才能自然停钟。
- 手动结束继续以运行 STOPPED / 订单“已停止”表达；尝试 status 是最后记录的业务里程碑，应结合运行终态读取，不将旧 ACTIVE 里程碑理解为结束后仍在飞行。

尝试状态包含 ASSIGNED、ACTIVE、DELIVERED、RETURNED、FAILED、INTERRUPTED_AFTER_DELIVERY。返站故障对应最后一种，不计为订单最终失败。

## 4. 修改文件

| 文件 | 用途 |
| --- | --- |
| `backend/delivery_recovery.py`（新增） | 保管证据、恢复资格、尝试记录、投影、检查点关联校验、去重指标 |
| `backend/delivery_runtime.py` | 显式协议、故障恢复挂接、尝试里程碑、兼容恢复/导出、最新订单快照 |
| `backend/delivery_rolling.py` | 重派入队、排除原失败飞机、最新 job 替换、不可恢复终态、等待指标 |
| `backend/delivery_recording.py` | 按尝试记录里程碑，帧保存 cargo、尝试及订单恢复状态 |
| `backend/delivery_api.py` | 创建参数及幂等规范化、v6 检查点导入；旧默认参数兼容 |
| `backend/delivery_store.py` | 原表中保存和只读输出恢复配置/记录，无 schema 迁移 |
| `backend/experiment_export.py` | 恢复 JSON、附加 CSV、字段说明、递归白名单 |
| `backend/delivery_evaluation.py` | 新显式 `evaluate_recovery_scenario`，不替换旧评估协议 |
| `backend/delivery_benchmark.py` | 指标适配恢复尝试的已执行航程和首起飞等待；原策略/旧运行分支不变 |
| `backend/tests/test_delivery_recovery.py`（新增） | 21 项确定性测试 |
| `frontend/src/services/deliveryRuntime.ts` | 类型、状态文案、协议校验、按订单 ID 统计待送达 |
| `frontend/src/components/LiveDeliveryControls.tsx` | 开关、恢复计数、订单恢复详情 |
| `frontend/src/components/OrderRecovery.tsx`（新增） | 实时与回放复用的尝试、货物和不可恢复原因展示 |
| `frontend/src/components/DeliverySimulation.tsx` | 顶部待送达避免恢复单重复计数，未修改地图逻辑 |
| `frontend/src/components/HistoryReplay.tsx` | 显示原中断尝试和新尝试、历史恢复详情 |
| `frontend/src/services/historyReplay.ts` | 尝试变化构成插值断点 |
| `frontend/tests/deliveryRecovery.test.mjs`（新增） | 5 项前端测试 |
| `experiments/dynamic_dispatch.py` | 完整输入复现工具读取显式恢复协议 |
| `experiments/recovery_dispatch.py`（新增） | 冻结协议、隔离矩阵、重复验证及源文件归档 |
| 本文档及 `logs/stage3-0-3/` 工具/证据 | 交付说明、独立进程重启、只读校验、浏览器记录 |

`delivery_policy.py`、`algorithms/city_delivery.py`、环境配置和 Cesium 核心未修改；没有新增 UI 框架或 AI Agent。

## 5. API、存档、历史回放和评价兼容

创建接口仍为 `POST /api/delivery/runs`，可选：

```json
{
  "request_id": "my-recovery-run",
  "scenario_id": "已保存场景ID",
  "dispatch_mode": "rolling",
  "recovery_enabled": true,
  "max_reassignments": 2
}
```

恢复开关只能在创建时选择，不提供运行中切换或人工凭空修改货物的 API。

新检查点算法标识为 `delivery-runtime-recovery-v1`，数据库检查点 schema 仍为 1，新增可选 recovery。便携运行导出为 schema **6**，保留精确检查点及幂等状态；旧 1–5 格式仍可读。新导入会验证尝试 ID、序号、订单/飞机和当前 job 的关联。

`recovery.attempts` 保存每次尝试的完整计划时间线和终止信息；`recovery.decisions` 保存故障类型、时间、故障前阶段、cargo、资格、理由和重派序号。完整计划含未执行部分，不能当成实际轨迹。真实回放轨迹仍来自存档帧。

历史帧增加当前尝试、attempts 摘要、cargo 和恢复状态。重派事件含前后尝试 ID、新飞机和原因。回放从已存检查点还原状态，attempt_id 改变时禁止跨尝试平滑插值；不重新调用派单或故障 API。旧记录缺少这些字段时不推断货物归属或恢复历史。

JSON 增加 recovery、恢复配置、完整尝试、恢复事件；仍沿用原历史只读导出 API。ZIP 增加 `recovery_attempts.csv`，包含运行/订单/尝试/飞机、序号、状态、分配/结束仿真秒、故障、cargo 和完整 job/判定 JSON。原订单、事件、轨迹和滚动 CSV 保留，所有文件用 run_id/order_id/attempt_id 关联。

新增字段经过白名单输出；局部坐标为东/北米，经纬度为度，高度为模拟椭球米，电池为百分比；时序均为仿真秒。原 16 MiB 源存档、32 MiB 输出等限制不变，超限拒绝而不截断。

新 Python 评价入口 `evaluate_recovery_scenario` 返回 protocol、associated_run_id、metrics、recovery_metrics、snapshot、events、recovery、faults，并可保存到原历史表。旧比较实验 API 不会自动换成恢复协议；新的输入明确标注协议和重派上限，不能与旧实验不加区分混合排名。

## 6. 指标口径

- accepted、delivered、failed、rejected、on_time 都按**原订单**计数，不按尝试次数计数。
- 尝试失败后重新入队仍保留原受理事实，不计为订单最终失败；恢复后成功只计一次 delivered。
- attempt_failed_count：尝试 FAILED 数；reassigned_count：序号大于 1 的尝试数；recovered_delivered_count：最终送达且最终尝试序号大于 1 的订单数。
- 送达时长和 P95 从原始到达计算，分母为成功送达订单；准时率仍明确分全部、受理、成功订单。零分母为 null。
- 队列、首次起飞等待按订单计算，重派不重复增加等待样本。每次尝试的额外等待可从对应 assigned_at、job.start 和原 created_at 追溯。
- planned_distance_m 累计所有尝试完整计划，包含失败后未执行部分。
- executed_horizontal_distance_m 累计每个尝试实际已执行的模型航段，截断于取消/观察时刻；不把失败尝试已飞航程丢掉，也不计垂直应急下降。
- Wh 仍不支持。没有估算能耗、真实救援率或安全指标。

## 7. 隔离实验与确定性结果

输出目录：`experiments/recovery_dispatch_results/stage3-0-3-20261025-01/`，包含 `results.json`、独立 `recovery.sqlite3`、`manifest.json` 和实际执行时的源文件副本。

5 场景 × 3 原策略 × 2 次 = **30 次独立存档、15 对确定性重复**。全部自然完成，15 对行为指纹相同；存储读取核对 **12,036 帧**。重复验证不当作额外独立统计样本。

下表为各场景 shortest 首次实际结果；其余策略原始数据均保留，没有预设算法排名。

| 场景 | 飞机/订单 | 送达/最终失败 | 尝试总数 | 重派次数 | 结束仿真秒 | 已执行水平航程 m |
| --- | --- | --- | --- | --- | --- | --- |
| three，取货前故障 | 3/6 | 6/0 | 7 | 1 | 1380 | 24500 |
| five-wait，高负载取货前故障 | 5/15 | 15/0 | 16 | 1 | 1840 | 60500 |
| five-onboard，已取货故障 | 5/15 | 14/1 | 15 | 0 | 1840 | 57200 |
| ten-load，高负载恢复 | 10/30 | 30/0 | 31 | 1 | 1840 | 120500 |
| five-mixed，两种故障 | 5/15 | 14/1 | 16 | 1 | 2300 | 57700 |

冻结场景、种子、货物起终点、时限、故障计划、步长和上限写入每次输入及指纹。源代码未修改三种策略。另重新执行旧研究中 **12 次**代表运行，结果指纹与旧档案相同；不是重新覆盖旧档案。

## 8. 浏览器实测

实际会话 `mozi-303`，1600×1000，5175 → 8002。运行 ID：`eb6c41fbd85048da8a2577dab9c32d0a`。五机、15 单，D01 在 50 秒故障，D02 在 150 秒故障。

| 检查项 | 结果与证据 |
| --- | --- |
| 原尝试中断和恢复等待 | 50 秒 O001 的 attempt 1 FAILED，cargo=AT_PICKUP；暂停采样 63.3 秒时订单仍 WAITING、drone=null、start=null，最终订单失败数仍为 0 |
| 暂停 | 两次采样时钟和五机 XYZ 不变，不触发恢复派单 |
| 已携货拒绝 | 150 秒 O002 的 cargo=ON_DRONE、holder=D02，明确说明未地面回收，最终 FAILED，只有一次尝试 |
| 新机接手 | 健康机返站后的 460 秒，O001 attempt 2 由 D03 从原取货点执行；D01 仍故障停用 |
| 三维 | SceneMode=3，五实体显示且独立移动；历史 70 秒 D01 高度 40 m；原故障点和新机路线保持各自位置 |
| 唯一统计与自然停钟 | 最终 15 单送达 14、最终失败 1、尝试失败 2、重派 1、恢复后送达 1，2300 秒 COMPLETED；再次观测位置和指标不变 |
| 历史回放 | 跳转 40/50/70/160/460/500/720/920/2300 秒，区分 O001 两次尝试和 O002 不可恢复；播放、暂停、反复跳转不新增事件 |
| 完整输入复现 | 根据真实外部输入/控制/故障序列重新执行，355 条事件、recovery、jobs、订单和最终指标全部相同 |
| 只读性 | 回放观测到的请求仅 GET；历史、导出、终态实时重复查询前后整个工作台逻辑数据库摘要不变 |
| 导出内容 | 在真实浏览器调用现有下载服务读取 JSON/ZIP Blob，与 API 获取文件的 SHA-256 和字节数完全相同；16 条尝试完整，O001 只出现一次送达事件 |
| 本地下载落盘 | **未通过自动化验收**：agent-browser download 多次返回 Download was canceled，包括新会话/指定目录。未确认该取消来自工具或浏览器策略，未冒称磁盘下载成功；有效数据文件已由只读 API 保存为证据 |
| 窄屏 | 390×844 截图和宽度记录已保存；没有新增大控制台 |

截图：

- [恢复等待](../logs/stage3-0-3/browser-recovery-waiting.png)、[已携货拒绝](../logs/stage3-0-3/browser-onboard-refused.png)。
- [D03 接手](../logs/stage3-0-3/browser-reassigned.png)、[尝试详情](../logs/stage3-0-3/browser-attempt-details.png)、[自然结束](../logs/stage3-0-3/browser-terminal.png)。
- [重派前三维回放](../logs/stage3-0-3/browser-replay-before.png)、[重派后三维回放](../logs/stage3-0-3/browser-replay-reassigned.png)、[历史尝试详情](../logs/stage3-0-3/browser-replay-attempts.png)。

机器证据位于 `logs/stage3-0-3/acceptance.json`、`browser-proof.json`、`browser-trace-record.json`、`browser-export-proof.json`、`export.json`、`export.zip`。没有把 API 文件冒充为浏览器本地下载文件。

浏览器开发过程中，顶部新计数函数分两步编辑时短暂出现缺少 import 的 ReferenceError；补齐后 TypeScript/build 及全量前端测试通过，重新打开干净会话 `mozi-303-final` 验证页面正常、错误列表为空。原错误记录保留，未通过隐藏异常交付。浏览器本次实际使用在线底图失败后的备用图；未扩展声称天地图正常或重做全部地图回退验收。

## 9. 自动化、进程恢复和数据保护

最终结果：

- `npm --prefix frontend run build`：通过，含 TypeScript。
- `npm --prefix frontend run lint`：通过；仍有 ScenarioWorkbench 77/145 两条原有 effect 警告，无新增 lint 错误。
- `npm --prefix frontend test`：**107/107**。
- 后端全部 unittest：**324/324**。本轮新增 21 个后端、5 个前端测试。

覆盖未取货恢复、已取货拒绝、交接未知、缺失证据、无可用机等待、同时故障、唯一归属、唯一送达、暂停、请求/故障幂等、重试上限、不可达起飞前尝试恢复、保留 deadline、返站故障不撤销送达、自然停钟、大/小时间步一致、SQLite 恢复、完整序列复现、导出、旧协议、正常十机负载、检查点身份篡改拒绝和只读查询。

另在**自建临时 ASGI 进程和临时数据库**进行真实停止/重启：保存 60 秒的恢复等待状态，关闭自己的进程树并确认其临时端口不再监听，再启动；订单、货物、尝试、指标、时间完全一致。恢复后完成三单，4 次尝试，920 秒自然结束。结果在 `restart-verification.json`。该试验未停止可信 8002 或旧 8001。

修改前按表、rowid、整行 SHA-256 冻结五个数据库。验收后逐行核对，旧数据**全部不变**：

- 工作台 26 条既有运行及其原有表行；本轮仅新增场景和浏览器运行。
- 原比较数据库 36 条、研究数据库 141 条、3.0.1 隔离库 30 条、3.0.2 隔离库 30 条及所有原有表行。
- 新恢复数据库 30 条记录重新读取与原始结果相同，检查过程只读。

复现命令（PowerShell，根目录）：

```powershell
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
backend\.venv\Scripts\python.exe -m experiments.recovery_dispatch --output experiments/recovery_dispatch_results/NEW-UNUSED-DIRECTORY
backend\.venv\Scripts\python.exe logs/stage3-0-3/restart_recovery.py
backend\.venv\Scripts\python.exe logs/stage3-0-3/verify_recovery.py
```

输出目录必须不存在，避免覆盖。日志和返回码分别在同目录 frontend-*、backend-test.log、backend-exit.json、integration.log、verification.log 中。环境变量仅在测试命令进程内设 Python 搜索路径，不编辑环境文件。

## 10. 未解决问题与限制

1. 原生浏览器下载落盘尚未验收通过，详见上表；内容生成、编码、完整性和浏览器读取已验证，不能混为同一结论。
2. 货物归属是模拟假设及历史时间线的保守判定，未接入仓储交接或真实货物传感器。交接中与证据缺失均不重派。
3. 不恢复已取货货物，不提供人工救援、故障机维修、跨机交接、任务抢占、拼单或空间避碰。
4. 新协议必须显式启用；旧运行不自动升级。现有算法评估页面继续读取旧冻结比较，新增恢复评价通过独立 Python 协议和真实历史/导出提供数据，不能与旧结果混比。
5. 未做所有浏览器、200 单长时间压力、故障与复杂空域实时重规划的全排列测试。默认 2 次重派和 30 秒应急下降均为仿真假设。
6. 当前工作台展示几何三维对象，没有新增精细无人机模型。本阶段不开始 AI Agent 或新的调度算法。

核心恢复、统计、确定性、存档和三维回放闭环已验证；由于本地下载落盘仍未通过，不能宣称所有浏览器验收项全部完成。

## 11. 3.0.3-Final：真实浏览器下载验收收尾

日期：2026-10-25。本章补齐上文的下载遗留项，保留此前未通过记录作为过程证据。**本次真实浏览器 JSON、ZIP 下载及文件校验均通过，阶段 3.0.3 的该项验收缺口已关闭。** 未开发 3.0.4。

### 11.1 调查结果与取消原因的证据边界

1. 5175 的现有验收代理仍指向 8002；本地、8002、5175 的源码指纹仍为 `50a80a2b61d4b5e2ab6f387ecba25a7b9a80d77c80dcf0bfeed01dbdb62176f2`。未操作 8001。
2. 现有前端完整读取有大小上限的响应，验证实验 ID 和 Content-Type 后创建 Blob；临时 `a.download` 点击后移除节点，1 秒后释放 Object URL。请求超时为 60 秒，组件卸载才会主动 abort。此次选择的历史详情在下载期间保持打开，未发现请求中断、组件卸载、超时、错误格式或资源提前释放的证据。
3. 两个响应均为 HTTP 200，JSON 为 `application/json`、ZIP 为 `application/zip`，均有正确的 attachment 文件名、Content-Length、X-Experiment-ID、ETag 和 `nosniff`。文件名均绑定本次选中运行 ID，没有混用其他实验。
4. **旧 agent-browser 的“Download was canceled”不能直接归因于产品缺陷。** 其底层取消来源仍未完全证实。本轮改用已有普通 Google Chrome，通过 Windows UI Automation 操作真实页面按钮、查看浏览器自己的完成记录，再读取浏览器实际保存的文件，而非继续用 HTTP 响应充当浏览器下载证据。
5. 普通 Chrome 的 JSON 下载完成后，ZIP 路径实际遇到该站点的“下载多个文件”许可提示，截图保存了 `http://127.0.0.1:5175 想要下载多个文件`。提示解除后，普通 Chrome 下载队列中出现两个已落盘 ZIP，其中一个是重试产生的 `(1)` 副本。尝试点击“允许”的自动化命令返回控件标识已失效，因此**不将该命令描述为已确认成功点击许可**；通过截图、完成记录和实际文件确认最终结果。未修改全局下载设置，也未绕过浏览器安全保护。
6. 启动带远程调试端口的独立 Chrome 曾被自动审批拒绝，该启动未执行；后续成功的验收使用普通 Chrome 和 Windows 窗口控件，不依赖该被拒操作。

结论：没有发现需要修改产品代码的导出缺陷；已确认普通浏览器有多文件许可这一环境交互条件。旧 CLI 取消的精确内部原因仍保留为工具诊断边界，不将其与产品是否可下载混为一谈。

### 11.2 真实浏览器操作与实际文件

普通 Google Chrome 窗口 HWND `29232984`，打开 `http://127.0.0.1:5175/`，进入深圳配送工作台 → 历史实验存档 → 选择 `eb6c41fbd85048da8a2577dab9c32d0a` → 点击“下载 JSON”“下载 CSV 数据包”。整个过程没有创建或启动运行。

浏览器原有下载位置为 `D:\应用软件`，通过 Chrome 的下载设置界面只读确认，没有更改下载目录。实际下载文件：

| 文件 | 普通 Chrome 实际保存位置 | 字节数 | 校验 |
| --- | --- | --- | --- |
| JSON | `D:\应用软件\mozi-experiment-eb6c41fbd85048da8a2577dab9c32d0a.json` | 1,490,940 | 可解析，与原始存档及 ZIP 内 JSON 一致 |
| ZIP | `D:\应用软件\mozi-experiment-eb6c41fbd85048da8a2577dab9c32d0a.zip` | 121,404 | CRC、解压及包内清单哈希全部通过 |

SHA-256：

```text
JSON 32922578d662d3d28d485b162e10245426b83d7bd1fbc2ea8d7dda4241ee635b
ZIP  6fbddb227e6fdc4e8f25b5f3ac7e40d061c12e2483f47ae67b33fa5305d2bb61
```

重试副本 `D:\应用软件\mozi-experiment-eb6c41fbd85048da8a2577dab9c32d0a (1).zip` 与原 ZIP **逐字节相同**。它只是重复文件下载，没有新增实验、订单或恢复尝试，未删除或覆盖这些文件。

从上述浏览器原始文件复制的证据副本位于 `logs/stage3-0-3-final/downloads/`；实际解压文件位于 `logs/stage3-0-3-final/unpacked/`。复制前先读取、解析并校验原始下载文件，证据副本没有使用接口下载内容替代。

### 11.3 内容、历史与只读性校验

`logs/stage3-0-3-final/verify_native_exports.py` 从普通 Chrome 的实际文件路径开始校验，结果保存在同目录 `acceptance.json` 和 `verification.log`：

| 检查 | 结果 |
| --- | --- |
| 独立 JSON 与 ZIP 中 `experiment.json` | **逐字节相同** |
| ZIP 完整性与解压 | `testzip()` 无错误；全部文件安全解压，manifest 中字节数和 SHA-256 均一致 |
| 原订单 ID | 15 个，与原始历史记录完全相同，没有生成替代订单 ID |
| 完整任务尝试 | 16 条，与原始 `recovery.attempts` 完全相同，含完整 job 与恢复判定 |
| 恢复成功 | O001 保留 D01 的失败尝试及 D03 的第二次尝试；460 仿真秒分配给 D03，仅有一次实际 DELIVERED 事件 |
| 不合法重派 | O002 的货物随 D02 携带，最终失败，仍只有一次尝试，没有从原取货点复制货物 |
| 最终统计 | 送达 14、最终失败 1、尝试失败 2、恢复后送达 1，与原始快照完全一致 |
| 故障时刻 | F-D01=50、F-D02=150 仿真秒，与原始事件一致 |
| 历史检查点 | 508 帧，与数据库逐帧比较时间、序号、事件序号、订单变化、飞机及三维坐标一致 |
| 数据库不变 | 导出前后**六个数据库全部表的行数和内容摘要完全相同**，无新运行或检查点 |
| 产品代码不变 | 下载相关文件与本轮前置哈希相同；产品/实验源码也与 3.0.3 交付源快照一致 |

九张 CSV 均以 UTF-8 BOM 正常解析，所有行的 run_id 均为所选实验，列中单位保持原定义：

| CSV | 数据行数 |
| --- | --- |
| metrics.csv | 1 |
| orders.csv | 15 |
| drone_trajectory.csv | 2540 |
| events.csv | 355 |
| dispatch_inputs.csv | 15 |
| dispatch_decisions.csv | 115 |
| dispatch_orders.csv | 15 |
| rolling_events.csv | 355 |
| recovery_attempts.csv | 16 |

指标、订单归属/结果、事件时间/文字、轨迹每个位置/高度/电量、完整滚动事件 JSON、调度决策 JSON、恢复尝试的 job/cargo/判定 JSON 均与原始历史和包内 JSON 对照通过。局部米坐标没有被当作经纬度。

六个只读校验数据库为原工作台、旧比较、算法研究、3.0.1 多机、3.0.2 动态调度、3.0.3 恢复实验库；完整前后摘要在 `db-before.json`、`db-after.json`。

### 11.4 本轮回归与浏览器证据

**没有修改前端或后端产品代码，没有修改环境变量、数据库或核心调度算法。** 本轮仅增加验收脚本、原始文件证据并追加本文档。因此按收尾范围只执行针对性回归：

- 后端导出、故障恢复导出、动态队列导出测试：**16/16 通过**，详见 `backend-targeted.log`。
- 前端导出与恢复展示测试：**10/10 通过**，详见 `frontend-targeted.log`。
- 真实浏览器下载及文件完整性验证：通过。
- 上一阶段的前端 107、后端 324 项全量结果保持为已有结果；**本轮没有重新宣称运行全量 build/lint/test**。

命令（PowerShell，根目录）：

```powershell
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_experiment_export backend.tests.test_delivery_recovery.RecoveryTests.test_archive_and_export_include_full_attempts_and_read_only_queries backend.tests.test_delivery_rolling.RollingTests.test_export_preserves_complete_inputs_decisions_waiting_checkpoints_and_units -v
node --experimental-strip-types --test frontend/tests/experimentExport.test.mjs frontend/tests/deliveryRecovery.test.mjs
backend\.venv\Scripts\python.exe logs/stage3-0-3-final/verify_native_exports.py
```

浏览器证据：

- [普通 Chrome 的 JSON 完成记录](../logs/stage3-0-3-final/native-after-json.png)。
- [本地站点多文件下载许可提示](../logs/stage3-0-3-final/native-completed-both.png)。
- [JSON、ZIP 及重试副本的最终下载记录](../logs/stage3-0-3-final/native-final-downloads.png)。
- `native-files.json`：真实磁盘路径、字节数、修改时间和哈希。
- `native-final-file-status.json`：Chrome 下载控件的原始状态。
- `response-json.json` / `response-zip.json`：响应头及内容哈希；只用于对照，没有充当浏览器下载文件。

### 11.5 人工复验与最终结论

使用普通 Chrome/Edge 打开可信 5175，进入“历史实验存档”，找到上述运行 ID，下载 JSON 和 CSV 数据包。若提示本地站点下载多个文件，确认该提示；在浏览器下载记录中确认两文件完成，并用“在文件夹中显示”定位实际文件。浏览器可能为重复下载增加 `(1)` 后缀，这不代表新增实验。随后运行上述只读校验脚本或按本章的订单、尝试、故障和结果进行对照；脚本路径清单绑定本次留存文件，换位置时需相应提供实际下载路径。

**最终结论：阶段 3.0.3 的故障恢复导出验收通过，真实浏览器落盘缺口已补齐。** 没有为了消除工具取消提示而修改产品逻辑。旧 CLI 取消的精确底层原因仍未证实，但已不再阻碍普通浏览器的功能验收；后续换浏览器或新配置目录时仍可能出现多文件下载许可提示。此前软件仿真、货物归属模型及非真实救援能力的限制不变。

### 11.6 重复请求复核（2026-10-25 20:45）

本次读取并复核上一轮普通 Chrome 下载的磁盘原件，没有重新执行浏览器下载，也没有以 HTTP 响应代替下载文件。原 JSON、ZIP、重试 ZIP 的字节数及哈希保持一致；JSON 与 ZIP 内 JSON、九张 CSV、16 次任务尝试、355 条事件及 508 帧历史检查点再次逐项核对通过。O001 由 D03 接手且只送达一次，已携货的 O002 未被非法重派。

重新执行后端针对性测试 **16/16 通过（0.810 秒）**，前端针对性测试 **10/10 通过**。六个数据库在此次验证及测试前后的全部表行数和内容摘要一致，也与此前验收基线一致；39 个产品及实验源码文件与 3.0.3 源码快照一致。5175 代理、8002 与本地源码指纹一致，未访问或操作 8001。未修改产品代码、环境变量或历史记录。

本次证据另存于 `logs/stage3-0-3-final-recheck-20261025-204552/`，保留上一轮验收文件。`recheck-summary.json` 中三个子进程均退出为 0，`acceptance.json` 为完整内容校验结果，前后端日志记录实际测试数量。外层汇总命令最初打印前端日志时遇到 Windows GBK 无法输出 Unicode 勾号的问题；这是测试全部结束后的终端输出错误，随后通过独立断言复核子进程退出码和日志，验证通过，并未将该输出错误计作测试失败或产品缺陷。

验收结论保持通过；本次浏览器证据沿用第 11.4 节的真实下载截图，不宣称本次重新进行了浏览器操作。未重新运行全量 build/lint/test，未启动阶段 3.0.4。
