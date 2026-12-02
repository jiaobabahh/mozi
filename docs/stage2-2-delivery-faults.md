# 阶段 2.2：配送故障仿真闭环交付记录

验收日期：2026-10-24。全部处理属于软件仿真，不是实际飞行安全能力。

## 1. 修改前确认与本轮边界

检查了 `delivery_runtime.py`、`delivery_api.py`、`delivery_store.py`、`delivery_evaluation.py`、相关运行/持久化/结束测试，以及前端 `deliveryRuntime.ts`、`DeliverySimulation.tsx`、`LiveDeliveryControls.tsx`。

原运行状态为 READY / RUNNING / PAUSED / STOPPED；`end_reason` 仅区分 COMPLETED 和 MANUAL。订单原有 `accepted`、防御性的 `outcome=FAILED`、派单及航线时间表；无人机 `phase` 从任务时间表推导。此前没有公开的定时故障注入接口。派单会拒绝预计超时的候选，动态绕行仍可能造成已受理订单迟到。

本轮在原运行实例内增加故障时间边界、故障记录和有限应急过程。保留三种派单策略的决策函数、现有暂停/继续、自然停钟及原空域受阻后暂停流程。没有修改后端调度策略、`delivery_evaluation.py`、天地图配置、环境变量文件或主页面布局。

## 2. 修改文件

| 文件 | 修改内容 |
| --- | --- |
| `backend/delivery_runtime.py` | 确定性故障、应急生命周期、失败处理、顺序推进、兼容检查点、迟到指标、故障场景导出 |
| `backend/delivery_api.py` | 故障接口、幂等冲突响应、版本 4 场景导入及检查 |
| `backend/delivery_store.py` | 历史摘要补充失败和迟到送达数量，无 SQLite 表迁移 |
| `backend/tests/test_delivery_faults.py` | 25 项可控时间测试 |
| `frontend/src/services/deliveryRuntime.ts` | 兼容类型、故障校验及中文结果标签 |
| `frontend/src/services/deliveryPlayback.ts` | 任务可选取消字段 |
| `frontend/src/components/LiveDeliveryControls.tsx` | 小型故障折叠区、故障机队状态、迟到/失败统计及订单标签 |
| `frontend/src/components/DeliverySimulation.tsx` | 隐藏已取消任务的无效后续路线；飞机位置仍使用后端快照 |
| `frontend/src/components/DeliverySimulation.css` | 仅给故障区独立类名的 summary 复用现有样式，避免原设置区的隐藏规则 |
| `frontend/tests/deliveryRuntime.test.mjs` | 新增 2 项故障协议及迟到标签测试 |
| `docs/stage2-2-delivery-faults.md` | 本记录 |

验收辅助文件位于 `logs/stage2-2/`：独立后端启动器、HTTP 验收脚本、测试日志、来源记录、重启证据和浏览器截图。它们不修改用户的日常数据库。

## 3. 故障接口与稳定标识

新增 `POST /api/delivery/runs/{run_id}/faults`，例如：

```json
{
  "id": "experiment-a-drone-failure",
  "kind": "DRONE_FAILURE",
  "at": 10,
  "order_id": "订单-001"
}
```

也可以使用 `drone_id`，但目标只能二选一。编号须为 1–100 字符，每个运行最多 100 条；触发时间为绝对仿真秒数，不能早于注册时的当前仿真时间。目标必须已存在，不支持预先引用尚未创建的订单。

同编号同参数请求返回原记录，包括结束后的重试；同编号不同参数返回 409。编号由调用方提供，前端为一次操作保留同一请求编号。UUID 仅用于标识，不决定故障发生时间或故障概率。

快照增加 `faults`，每项包含 `id/kind/at/order_id/drone_id/status/registered_at`；执行后增加 `processed_at`、实际关联的 `affected_order_id/affected_drone_id`，跳过时有 `reason`。

| 故障状态 | 含义 |
| --- | --- |
| PENDING | 尚未到触发时间；READY、PAUSED 不执行故障 |
| TRIGGERED | 已执行的历史事实；不表示应急过程仍在推进 |
| SKIPPED | 阶段不匹配、目标无可执行任务或运行已结束；不会反复尝试 |

推进按仿真时间处理；同一时刻按故障编号排序。故障先于尚未提交的同刻起飞/送达事件。大步推进与小步推进得到同样的事件、位置、订单和指标。已经记录的起飞不能再被“起飞前故障”追溯撤销，已经记录的送达也不会被返程故障撤销。

## 4. 订单、无人机与结束生命周期

| 场景 | 订单 | 无人机 | 结束条件 |
| --- | --- | --- | --- |
| DRONE_FAILURE，执行中的飞行任务 | 尚未送达的当前单及同机后续队列标记 `outcome=FAILED`，显示已失败 | 记录触发位置和电量；固定经纬度，30 仿真秒内高度线性降至模型地面 0，随后故障停用 | 等应急过程和其他任务全部结束 |
| 已送达后的返程故障 | 已送达仍保留，后续未执行单失败 | 同样执行有限模拟应急下降，不记录伪返站 | 等应急过程结束 |
| ROUTE_UNREACHABLE，目标尚未起飞 | 当前目标任务失败，仍属于已受理，不混入拒单 | 取消其待执行飞行和充电预约；飞机可继续接新单 | 无其他工作时可立即自然结束 |
| 迟到但成功送达 | 状态仍为已送达；`late_delivered=true` | 正常返站 | 等返站，不因超时提前失败 |
| 派单时不满足载重/路线/时限等条件 | 原拒单路径，`accepted=false` | 不占任务 | 原结束规则 |

无人机应急状态由持久化的 `emergencies` 记录驱动，快照显示“模拟应急下降中”或“模拟迫降完成 · 故障停用”，附带 `fault_id/faulted/emergency_until`。故障飞机不会瞬移回站，也不能参与新的候选派单。本轮不做修复、货物转运或失败订单自动重派。

30 秒下降、固定经纬度和模型地面 0 均为仿真假设，没有真实地形、动力学、迫降点选择或真实安全保证。

取消任务保留原计划供追溯，以 `cancelled_at/fault_id/flight_ended_at` 标明实际终止；不会再发出其后续送达/返站事件。自然完成计算使用实际终止和应急结束时间，保留对未知/孤立任务及外部待释放订单的原有保护。故障安排在正常工作全部结束之后时，记录为跳过，不为了一个不适用的远期故障拖长运行。

`end_reason` 不增加失败枚举：COMPLETED 表示处理及模拟飞行过程结束，允许有失败和拒单；MANUAL 表示手动停止。手动停止会冻结尚未结束的应急过程，并跳过未触发故障。暂停不会执行未来故障，恢复后从原仿真时间继续。零订单交互运行仍等待首单，沿用阶段 2.1。

## 5. 统计、事件与持久化

`failed` 仅统计已受理后失败；`rejected` 仍为未派出；`delivered` 包含准时和迟到送达。新增 `late_delivered`；`on_time` 仍只包含在时限内送达。订单等待送达且已超过时限时显示 `overdue`，不会自动变成失败。平均/P95 送达时间只统计真正送达的订单。

`planned_distance_m` 仍为原计划航程口径，包含失败前已制定的计划，不应解释为故障后的实际飞行里程。

新增事件：FAULT_SCHEDULED、FAULT_TRIGGERED、FAULT_SKIPPED、ORDER_FAILED、EMERGENCY_ENDED；故障事件带稳定 `fault_id` 与 `drone_id`。原 COMPLETED 事件会列出成功、拒单、失败数量。前端复用机队详情、订单说明及现有事件页。

SQLite 检查点沿用 schema 1、原算法版本，增加可选 `faults/emergencies`；旧记录缺少字段时使用空集合。保存包含已执行故障、应急状态及事件去重标记。运行中重启恢复为暂停，停机期间不推进。保存失败仍回滚内存，重试不会多创建故障。

无故障的可移植场景继续按旧版本 1/2/3 导入导出；有故障时使用版本 4、`algorithm_version=delivery-runtime-faults-v1`，导出精确检查点，避免重新只计算订单/禁飞区而丢失故障。导入创建新的运行 ID，保留故障 ID、任务结果与时间；活动运行恢复暂停，终态保持终态。版本 4 是检查点恢复文件，不是从零重播每个控制动作；需要从零重现实验时，使用相同场景、故障参数和仿真时刻重新运行。

## 6. 自动化测试结果

最终源代码验收：

| 命令 | 实际结果 |
| --- | --- |
| `npm --prefix frontend run build` | 通过，包含 `tsc -b`，无 TypeScript 错误 |
| `npm --prefix frontend run lint` | 退出码 0，无新增警告；原 `ScenarioWorkbench.tsx:77,145` 两条 `react(set-state-in-effect)` 警告仍在 |
| `npm --prefix frontend test` | 57/57 通过 |
| `backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q` | 196/196 通过，需下述临时 PYTHONPATH |
| `backend/.venv/Scripts/python.exe -m unittest backend.tests.test_delivery_faults -q` | 新增 25/25 通过，不依赖真实等待 |

后端全套测试的 PowerShell 命令，临时变量只作用于本进程，不改环境文件：

```powershell
$previousPythonPath = $env:PYTHONPATH
try {
  $env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
  backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q
} finally {
  $env:PYTHONPATH = $previousPythonPath
}
```

25 项新增测试覆盖：三种策略正常完成、按无人机/订单触发、起飞前阻止起飞与资源释放、同机后续队列失败、混合成功/失败/拒单、故障机退出候选、暂停恢复、重复注册和停止、大小步推进等价、未来或不适用故障跳过、同时故障稳定排序、返程故障保留送达、送达临界时刻、已提交起飞不可追溯撤销、起飞前不能伪造飞行故障、真实禁飞区绕行后的迟到成功、旧检查点、磁盘失败回滚、409 冲突、应急中与终态重启、版本 4/旧格式导入及损坏记录拒绝。

## 7. 真实 API 与运行来源

前端：`http://127.0.0.1:5175/`，PID 54416，Vite 配置 `logs/stage2-1/vite-verification.config.mts`，root 为 `E:/mozi/frontend`，API 代理到 8002。

后端：`http://127.0.0.1:8002`，最终 PID 45632，启动器 `logs/stage2-2/run_isolated_backend.py`，工作目录 `E:\mozi`，数据库 `E:\mozi\logs\stage2-2\verification.sqlite3`。其 PX4 开关仅在隔离启动进程内关闭，不修改环境文件。

最终本地源码、8002 `/api/build`、5175 代理 `/api/build` 三方指纹一致：

```text
63b913ff3d68f8653b1e4aeeac7739997b61a0abc3c1fc18bc7f19188d2dd873
```

8001 开始与结束的监听 PID 均为 28160，本轮没有向它发送配送验收请求，没有终止、覆盖或接管它。

真实 HTTP 验证结果：正常单送达 1；起飞前故障失败 1、起飞事件 0；绕行迟到成功 1、失败 0；混合场景送达 2、失败 2。故障重启场景在第 120 秒触发，处理中重启，恢复暂停，继续后在第 150 秒自然结束并冻结，FAULT_TRIGGERED 与 EMERGENCY_ENDED 各 1 次；版本 4 终态导入结果一致。

重现辅助流程：

```powershell
# 仅当确认 8002 没有服务时启动，不能重复抢占端口。
backend/.venv/Scripts/python.exe logs/stage2-2/run_isolated_backend.py
# 另一终端；只会请求 8002 和 5175，且先核验指纹。
backend/.venv/Scripts/python.exe logs/stage2-2/integration.py
# 按输出 run ID 在模拟应急期间，仅重启身份已核实的本启动器进程。
backend/.venv/Scripts/python.exe logs/stage2-2/integration.py after-restart
```

辅助脚本每轮生成新的创建请求标识，故障及订单仿真参数固定。重启步骤需要在 30 仿真秒的应急窗口内进行；证据 JSON 保存了实际检查点。日常重现也可使用页面“创建 1 单 → 故障仿真 → 订单-001 → 第 10 仿真秒飞行故障 → 安排 → 启动”，第 40 秒应自然结束；路线故障应在启动前安排第 0 秒，任务不应起飞。

## 8. 浏览器实测与未通过项

使用 agent-browser 独立会话 `skymind-stage2-2` 操作 5175，未使用用户当前浏览器会话：

- 实际点击创建、选择故障类型和订单/无人机目标、安排故障、启动、暂停、继续。
- 暂停时第 0.032 秒保持不变，故障保持 PENDING；恢复后第 1 秒触发，机队显示模拟应急下降，订单显示失败，送达数为 0。
- 倍速继续后第 31 秒自然结束，未来 1.2 秒没有新的状态轮询；再次读取 API 的时间与指标不变。
- 另一实例在启动前安排路线不可达，第 0 秒自然结束、失败 1、DEPARTED 事件为 0、飞机站内待命。
- 检查 1280px 和 390px；390px 页面滚动宽度 390，侧栏 clientWidth/scrollWidth 均为 364，无横向溢出。
- 事件页可见故障与应急结束消息。最终源码重启后再次从浏览器读取历史终态，仍保持原失败、故障和停钟结果。

**三维渲染完整验收未通过。** 浏览器在注入故障前就出现此前阶段已记录的 `InvalidStateError: The source image could not be decoded.`，Cesium 提示渲染停止。曾在本测试会话中阻断在线瓦片请求以尝试已有本地回退，仍出现解码问题。关闭错误提示后上述配送控件和 API 交互可用，但不能将截图中的三维显示或无人机下降动画声称为通过。本轮不修改底图或天地图配置；该问题需独立排查图像资源、浏览器渲染及 Cesium 资源加载。

没有验证真实飞控、实际迫降安全、真实建筑避障、全部浏览器/GPU，也没有做完整多分辨率与浏览器缩放矩阵。地图库故障下的完整三维验收仍是未解决项。

## 9. 证据分类

- **代码确认：** 原三种策略选择器不变，新增字段有旧记录默认值，取消任务不再发伪送达/返站，故障机不再参与候选，无仿真时间以外的故障触发来源。
- **实际运行确认：** 上述 196 后端/57 前端测试、构建/lint、最终来源指纹、独立数据库 HTTP 验证、应急中进程重启和浏览器故障控件流程。
- **未确认：** 完整地图渲染与动画、真实无人机执行能力及上述未覆盖平台，不据此推断通过。

证据目录：`logs/stage2-2/`，包括 `environment.json`、`ports-before.json`、`integration-before-restart.json`、`integration-after-restart.json`、`browser-proof.json`、`browser-emergency.png`、`browser-terminal.png`、`browser-390.png` 和四类自动检查日志。
