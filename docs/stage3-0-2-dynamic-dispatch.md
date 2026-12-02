# 阶段 3.0.2：动态订单与滚动调度

交付日期：2026-10-25。范围仅为软件配送仿真，不代表真实飞行安全、空间避碰或真机控制能力。

## 1. 原有能力审计与实施边界

修改前检查了 `delivery_runtime.py`、`delivery_policy.py`、`delivery_api.py`、`delivery_store.py`、`delivery_evaluation.py`、`city_delivery.py` 和实时配送、历史、回放、导出组件。

| 能力 | 修改前的实际实现 | 本轮处理 |
| --- | --- | --- |
| 运行中提交订单、请求幂等 | 已有 `/runs/{id}/orders` | 扩展 ID、释放时间和绝对截止时间，复用接口与锁 |
| 仿真时间释放订单 | 评估引擎在运行外部按冻结计划提交 | 滚动运行本身持有有限释放计划与输入日志 |
| 等待执行 | 已分配到某机的未来预约，飞机可预留返站后的任务 | 新增尚未占有飞机的全局等待队列 |
| 无人机返站后分配 | 继续执行事先预约的任务 | 返站事件触发重新评估等待单 |
| 多机互斥、载重、电量、绕障 | 已有 | 复用 `_route`、充电预约和 `select_candidate` |
| 故障、终态停钟、存档、回放、导出 | 已有 | 保存新输入、等待状态、候选决策和队列检查点 |

采用显式 `dispatch_mode`：旧 API、旧评估及缺少该字段的记录仍使用 `reserved`；新的实时创建表单默认明确提交 `rolling`，也能选择原预约模式。三种策略及距离容差规则没有修改。这里改变的是候选飞机的可用性和分配时机，并不把新旧调度协议下的结果当作同一实验条件。

可信环境核验：5175 使用 `logs/stage2-1/vite-verification.config.mts`，API 和 WebSocket 代理到 8002；8002 通过项目虚拟环境执行 `logs/stage2-2/run_isolated_backend.py`，仍使用原独立验收数据库。默认 Vite 配置不是这次验收入口。未读取或修改环境文件、地图 Token；未请求、终止或接管 8001。

## 2. 修改文件

| 文件 | 修改内容 |
| --- | --- |
| `backend/delivery_rolling.py`（新增） | 输入登记、FIFO 等待队列、事件驱动推进、候选可用性、派单解释及派生指标 |
| `backend/delivery_runtime.py` | 显式模式、滚动推进、结束屏障、输入/控制/故障记录、检查点恢复及 v5 便携导入导出 |
| `backend/delivery_api.py` | 兼容扩展请求、规范化旧创建幂等参数；已结束运行的实时 GET 改为只读 |
| `backend/delivery_recording.py` | 仅滚动模式增加队列和订单调度状态检查点 |
| `backend/delivery_store.py` | 复用原 SQLite 表，导出配置携带完整订单输入 |
| `backend/experiment_export.py` | 滚动 JSON 扩展及四个附加 CSV；保留旧输出格式 |
| `backend/tests/test_delivery_rolling.py`（新增） | 16 项确定性回归测试 |
| `frontend/src/services/deliveryRuntime.ts` | 可选类型、校验、暂停登记规则及等待单统计 |
| `frontend/src/components/LiveDeliveryControls.tsx` | 模式、简洁输入字段、队列/机队/等待指标和输入记录 |
| `frontend/src/components/DeliverySimulation.tsx` | 顶部未派出统计兼容等待和停止等待单；没有重写地图 |
| `frontend/src/services/historyReplay.ts` | 按保存检查点读取队列状态 |
| `frontend/src/components/HistoryReplay.tsx` | 展示历史等待、待释放、可用及忙碌数 |
| `frontend/tests/rollingDispatch.test.mjs`（新增） | 4 项前端测试 |
| `experiments/dynamic_dispatch.py`（新增） | 有限隔离实验矩阵、源文件快照、完整外部输入序列复现工具 |
| 本文件 | 协议、结果、证据及限制 |

调度策略文件、`city_delivery.py`、Cesium 地图逻辑、数据库表结构和环境变量均未修改。工作区原有其他改动未清理或覆盖。

## 3. 状态机与自然结束

订单生命周期：

1. **登记**：写入稳定 `sequence`、`submitted_at`、`release_at`、`deadline_at`、ID、请求号、取送点、重量及原始时限；此时还不是已到达订单。
2. **到达 / WAITING**：运行达到释放时刻，产生 `ORDER_ARRIVED`，进入全局队列，不占飞机。
3. **ASSIGNED**：只有空闲、健康且符合既有航线、电量、载重、时限约束的飞机进入策略候选；确认后才占用飞机。
4. **执行、送达、返站**：沿用原生命周期；送达不等于已经返站。
5. **REJECTED**：过期、超载、不可达或其他已知永久不可执行情况进入明确终态，不永久占用飞机。
6. **FAILED**：沿用原故障终态。失败任务不转移；等待单可以在健康飞机空闲后获得首次分配。
7. **手动停止等待**：等待单标为 `dispatch_status=STOPPED`，未来输入记录取消事件；不伪装为失败、拒单或送达。

旧 `accepted` 仍表示已经分配，而非“HTTP 输入登记成功”。所以 WAITING 的 `accepted=false` 不计入拒单，必须结合新增 `dispatch_status` 判断。原预约模式的订单语义不变。

返站、故障和应急中的飞机不能接收新分配。充电或已确定但尚未起飞的任务仍占用该机，不被新单抢占。每单最多一个 job，每机未结束的 job 时间不重叠。

暂停时允许**登记**滚动输入，但不释放订单、不派单、不推进时间；恢复后在原仿真时刻处理。`reserved` 暂停接单禁令保留。

自然结束同时要求：已登记未来输入全部处理、没有 WAITING、既有订单都进入终态、飞机完成返站或模拟应急、既有待处理故障等结束屏障满足。空的交互运行等待首单，不会刚开始即停止；第一批有限工作全部结束后自然停止，不能再提交新输入。需要后续到达的已知订单应提前登记。结束后只能对既有幂等请求返回原结果，不能新增订单。

## 4. 稳定事件顺序、幂等与可解释性

- 全部优先级依赖仿真时间，不依赖真实日期或字典偶然顺序。
- 同时刻处理顺序：此前航线里程碑 → 按 `(故障时间, 故障 ID)` 处理故障 → 稳定无人机顺序结束应急 → 已有同刻里程碑/返站 → 按 `(释放时间, 输入 sequence, 订单 ID)` 批量到达 → FIFO 评估 → 新任务起飞事件。
- FIFO 键为 `(到达时间, 输入 sequence, 订单 ID)`。同刻 `Z、A、M` 按登记顺序服务，而不是按字母改变顺序。
- 仅输入/恢复、订单到达、飞机返站、故障/应急变化、截止时刻和现有空域有效变化触发评估；普通读取和定时刷新不重复派单。大时间跨度会逐个经过事件边界。
- 忙碌飞机的未来航线仅用于判断“以后是否仍可能满足约束”，不提前分配给它；没有空闲候选但存在未来可行飞机则保留 WAITING。
- 每次实际评估产生 `DISPATCH_DECISION`，保存触发原因、所有候选、可行性、距离、最早送达、等待、选择或拒单原因。原事件页可直接查看触发文字，订单详情仍有候选解释。
- 相同请求号和相同原始参数只登记一次；同号不同参数、重复订单 ID 拒绝。原始请求保存在检查点 commands，解析后的完整输入参数保存在 input journal 和事件；恢复后幂等信息仍存在。
- `CONTROL`、`FAULT_SCHEDULED`、`AIRSPACE` 等滚动外部事件也保存完整参数。固定种子不能代替这些运行中输入。

## 5. API、存档、回放与导出

创建仍为 `POST /api/delivery/runs`，新增可选 `dispatch_mode`。已保存场景可提供 `release_schedule: [{order_id, released_at}]`，复用原释放计划校验；未提供计划的初始订单在仿真 0 秒释放。

运行中提交仍为 `POST /api/delivery/runs/{id}/orders`，例如：

```json
{
  "request_id": "input-006",
  "order_id": "O006",
  "pickup": [1000, 0],
  "dropoff": [2000, 0],
  "payload_kg": 1,
  "release_at": 30,
  "deadline_minutes": 60
}
```

`release_at` 和可选 `deadline_at` 是**绝对仿真秒**；省略释放时刻则使用登记时的仿真时间，省略绝对截止时刻则从释放时刻加时限。取送点为城市中心局部东/北**米**，不是经纬度。位置限制为东西、南北各 10 km；每运行最多登记 200 单。已经过去的截止时间允许作为研究输入，在到达时明确拒单，而不是无限等待。

运行快照增加可选 `dispatch`、`dispatch_mode`、`input_events`；旧记录缺省为原模式。SQLite 沿用原表和事务保存，不进行破坏性迁移。滚动运行算法协议标识为 `delivery-runtime-rolling-v1`；运行检查点仍 schema 1，通过显式协议字段区分。便携运行导出新增 schema 5，保存精确检查点；旧便携格式继续读取。

历史轨迹继续按原 5 仿真秒及关键事件采样，并沿用长运行的采样降密规则。帧中增加调度快照和订单变化；回放使用这些实际记录，不重新运行算法、不根据坐标猜订单状态。

历史只读 JSON/ZIP API 不变。滚动数据保留完整输入、决策和帧计数，ZIP 在原文件之外新增：

- `dispatch_inputs.csv`：登记顺序、登记/释放/截止仿真秒、局部坐标米、载重 kg。
- `dispatch_decisions.csv`：触发原因和完整候选决策 JSON。
- `dispatch_orders.csv`：调度状态、顺序、分配时间、到达至起飞等待秒。
- `rolling_events.csv`：完整滚动事件 JSON，包括控制和故障输入。

旧运行的原 CSV 列不变。沿用导出 16 MiB 源数据、32 MiB 输出等边界；超限明确失败，不截断后伪装完整。

## 6. 指标口径

| 字段 | 单位和分母 |
| --- | --- |
| waiting_count | 已到达尚未分配的订单数 |
| future_count | 已登记尚未释放的输入数，暂停期间到达时刻等于当前时间的待处理输入也在此 |
| assigned_unfinished_count | 已分配、未送达且未失败订单数；送达后返站单不计入 |
| available_drone_count | 本运行中当前可接单的飞机数；STOPPED 或全局阻塞时为 0 |
| busy_drone_count | 健康机尚有未结束任务的数量，含充电和返站 |
| unavailable_drone_count | 模拟故障/应急及故障停用数量 |
| waiting_seconds_by_order | WAITING 单当前仿真秒减释放秒 |
| average_start_wait_seconds | 已实际发生 DEPARTED 的 job，其起飞减到达秒的平均值；包含充电等待和之后失败的已起飞任务，未起飞不计 |
| start_wait_sample_count | 上项实际起飞任务的分母；零样本均值为 null |

送达、失败、拒单、准时和迟到沿用原规则；拒单明确排除 WAITING 和手动停止等待。未新增能耗或利用率估计。

## 7. 隔离多机实验

原始结果：`experiments/dynamic_dispatch_results/stage3-0-2-20261025-01/`。包含 `results.json`、独立 `dynamic.sqlite3`、源文件副本和哈希 `manifest.json`。

5 类场景 × 3 策略 × 2 次确定性执行 = **30 次运行、15 对重复**；15 对完整行为指纹一致。每次都保存独立运行与轨迹，共核对 **12,618 帧**。该矩阵预先登记有限释放输入，另有运行中暂停登记的浏览器和输入序列测试。

下表为各场景 shortest 首次运行的真实结果，其余策略及重复结果见原始文件。它验证调度闭环，不构成算法优劣排名。

| 场景 | 飞机 / 订单 | 送达 / 失败 / 拒单 | 峰值等待 | 峰值忙碌机 | 自然结束秒 | 平均到达至起飞秒 |
| --- | --- | --- | --- | --- | --- | --- |
| single | 1 / 6 | 6 / 0 / 0 | 5 | 1 | 2760 | 1100 |
| three | 3 / 12 | 12 / 0 / 0 | 9 | 3 | 1840 | 660 |
| five-load | 5 / 20 | 20 / 0 / 0 | 15 | 5 | 1840 | 660 |
| ten-load | 10 / 30 | 30 / 0 / 0 | 20 | 10 | 1380 | 440 |
| five-fault | 5 / 15 | 14 / 1 / 0 | 10 | 5 | 1840 | 532 |

矩阵源快照在本轮末尾补齐手动停止控制元信息和终态 GET 保护之前生成，未事后覆盖快照。最终源码重新执行 single、five-load、five-fault 的 shortest，完整行为指纹仍与该批次相同；旧研究中 12 次代表运行（含 distance_eta 容差针对性场景）与原结果指纹一致。算法函数未改。

## 8. 真实浏览器验收

独立浏览器会话 `mozi-302`，Chrome，5175 → 8002。运行 ID：`e57ffdfdc23a484fa47542528724e516`。五机、20 个预登记订单，分别在 0、30、60、500 仿真秒释放；另在暂停时通过真实新增表单提交 `UI-P`。D01 在 60 秒触发模拟故障。

| 验收 | 实测结果 |
| --- | --- |
| 分时到达 | 释放前不混入已到达订单列表，最终 21 单全部到达 |
| 五机独立移动 | SceneMode=3，五个实体均显示，前后采样各移动约 106.2 m，Cesium 坐标与状态吻合 |
| 暂停接单 | 16.57 秒登记 UI-P，位置和时钟不变，订单仍为 5，输入增加 1；恢复后才到达 |
| 忙碌等待 | 44.69 秒等待 6 单；70.16 秒等待 11 单 |
| 返站再次分配 | 460 秒返站后 UI-P 首次派给 D02，到达至起飞等待 443.43 秒；482.66 秒队列降到 7，仍有 5 单待释放 |
| 故障隔离 | D01 应急下降后故障停用，不再接单；另外四机继续执行，原失败任务未转派 |
| 自然结束 | 2300 秒 COMPLETED；送达 20、失败 1、拒单 0；重复观测时钟、指标和位置不再变化 |
| 三维历史 | 跳转 0/20/40/70/80/482/501/2300 秒，等待状态与帧一致；故障机在 70、80 秒分别为 80、40 m；播放后暂停冻结 |
| 实时/历史隔离 | 退出回放实时终态一致；历史浏览、导出和修复后的终态实时 GET 前后数据库逻辑摘要完全相同 |
| 完整输入复现 | 根据这场真实运行的输入、控制、故障事件重放，413 条事件、全部 jobs、订单及指标完全相同，不只是最终汇总相同 |
| 导出 | 真实代理下载 JSON/ZIP，21 条输入、126 条有效候选评估全部保留，时间和回放一致 |
| 窄屏 | 390×844 页面 scrollWidth=clientWidth=390，无页面横向溢出；未覆盖所有设备 |

截图及机器证据：

- [暂停登记](../logs/stage3-0-2/browser-paused-input.png)、[等待队列](../logs/stage3-0-2/browser-waiting.png)、[模拟故障](../logs/stage3-0-2/browser-fault.png)。
- [返站再次分配](../logs/stage3-0-2/browser-return-dispatch.png)、[自然结束](../logs/stage3-0-2/browser-terminal.png)。
- [历史等待](../logs/stage3-0-2/browser-replay-waiting.png)、[历史再次接单](../logs/stage3-0-2/browser-replay-return.png)、[窄屏](../logs/stage3-0-2/browser-mobile.png)。
- `logs/stage3-0-2/acceptance.json`、`browser-proof.json`、`browser-trace-record.json`、`browser-export.json/.zip`、`browser-errors.json`。

验收中发现 Vite 服务对 `historyReplay.ts` 仍返回旧转换缓存；核对磁盘源文件与实际 HTTP 模块后，通过文件变更通知使其重新编译，重新完成回放检查。没有通过隐藏错误解决问题。浏览器错误列表及观测的 Cesium renderError 均为空。本轮没有重做全部底图回退验收，不能据此扩展声称所有地图服务均已验证。

## 9. 测试、真实重启与数据库保护

前端：build 通过（含 TypeScript），lint 通过且保留 `ScenarioWorkbench.tsx:77/145` 两条原有 effect 警告，**102/102** 测试通过。后端最终全量 **303/303** 通过；本轮新增 16 项后端、4 项前端测试。

测试覆盖单机及三/五/十机持续到达、忙碌和返站等待、同刻 FIFO、暂停登记、重复请求、ID 冲突、过期/超载/不可达、故障隔离、大步与小步推进一致、空运行等待首单、未来工作屏障、手动停止、SQLite 恢复、完整控制序列复现、历史/导出、终态实时 GET 只读。

另使用临时数据库和自建临时端口进行真实 ASGI **停止—重启**验证，明确检查旧临时端口已停止监听；恢复为 PAUSED，时间和输入完全保留，重试不重复登记，未来单可导出但没有伪造到达。未为此操作可信 8002 或未知 8001。结果见 `logs/stage3-0-2/restart-verification.json`。

数据保护按表、rowid 和整行 SHA-256 对照：

- 工作台原有 **23 条**早期记录、额外第 24 条记录逐行不变。
- 36 次旧比较、141 次研究、30 次阶段 3.0.1 隔离实验及其所有原有表行均不变。
- **例外必须记录**：初次打开原实时页时，旧实时 GET 对第 25 条已有浏览器运行 `1fd630d2fa3f412b944ab47b593f13f0` 重新保存了检查点（最后保存时间 08:42:10 UTC），该行哈希改变。因此不能声称所有旧记录逐字未变。原有该运行轨迹帧全部逐行未变，终态业务指标与上一阶段浏览器记录一致；没有删除记录，也没有人为回写来伪造哈希一致。
- 由此补上已结束运行 GET 的只读保护。旧预约和新滚动终态均测试整行不再写回，最终 5175 → 8002 对两种终态重复查询后整个工作台数据库摘要不变。显式“保存”仍是原有写操作。

运行命令（PowerShell，根目录）：

```powershell
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
backend\.venv\Scripts\python.exe -m experiments.dynamic_dispatch --output experiments/dynamic_dispatch_results/NEW-UNUSED-DIRECTORY
backend\.venv\Scripts\python.exe logs/stage3-0-2/verify_delivery.py
backend\.venv\Scripts\python.exe logs/stage3-0-2/restart_integration.py
```

矩阵输出目录必须不存在，防止覆盖已有结果。测试进程的 PYTHONPATH 不修改任何环境文件。最终服务源码指纹与本地、5175 代理完全一致，完整值保存在 `acceptance.json`。前端各命令退出码、后端完整输出均在同目录日志中。

第一次全量命令未加项目既有 backend 搜索路径，`test_simulator` 导入失败；使用上述真实项目路径后重跑全部通过。早期测试还发现新增默认参数影响旧创建幂等键，已规范化并通过回归。临时重启验收工具最初未正确关闭 Windows 进程树，临时文件清理失败；修正并断言端口关闭后重新验收成功。这些过程不作为通过结果计数。

## 10. 已知限制与未验证项

- 滚动模式为显式新协议，旧预约结果继续按原协议解释；没有把旧研究报告改算成滚动结果。
- 有限 FIFO 队列最多 200 单，未来输入全部处理后自然结束；不提供永不结束的接单服务，不允许结束后追加。
- 已分配但需充电的飞机保留其任务，不做途中抢占、拼单、故障任务转移或全局优化。
- 完整外部序列复现工具要求保存的冻结场景；自动生成城市运行仍可用精确检查点恢复，不能声称该工具对所有旧便携格式都能从零复现。
- 只验收 Chrome 桌面和 390 px 窄屏，未完成所有浏览器、长时间 200 单压力和网络中断组合测试。
- 此前第 25 条旧运行的整行刷新是本轮实际发生的数据审计例外；保护已修复，但不能追溯宣称刷新未发生。
- 本轮没有新增策略、空间避碰、真机能力、AI Agent，也没有修改 3D 地图。后续研究应将调度协议和完整输入序列纳入实验可比性条件。
