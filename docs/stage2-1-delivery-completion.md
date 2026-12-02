# 阶段 2.1：环境一致性与配送自然结束

日期：2026-10-24。修改范围为运行生命周期、结束原因、终态展示和验证，不修改派单核心决策、天地图配置、环境文件或布局样式。

## 修改前检查

- 运行核心为 `backend/delivery_runtime.py`。原 `sync()` 持续累计 RUNNING 时间并发出里程碑，没有自然结束分支；所有送达不等于无人机已经返站。
- `delivery_api.py` 的快照和控制接口通过 `persisted_response()` 在运行锁内同步并保存 SQLite，保存失败会恢复操作前记录。
- `backend/main.py` 每 2 秒检查 RUNNING 实例。无需新建每运行定时线程；STOPPED 实例会退出该检查集合。
- 前端 `requestJson()` 使用相对 `/api`；正式 Vite 5173 的代理仍为 8001。`DeliverySimulation` 接收后端时间，没有另行推进实时运行的前端时钟；`LiveDeliveryControls` 原本每 500ms 持续轮询，包括已结束运行。
- `delivery_evaluation.py` 用可控时钟注入未来订单。若忽略未释放订单，会在两次到单之间错误结束。
- 现有 8001 为 PID 28160，启动父进程命令指向桌面副本的虚拟环境，运行源码指纹与 E 盘不同。Windows CIM 不提供可靠的进程工作目录字段，因此不将父进程路径冒充实际 cwd 核验结果。

修改前常规状态转换：READY 等待启动；RUNNING 累计时间；PAUSED 冻结；手动 stop 设置 STOPPED；航线重规划失败设置 blocked 并暂停。原 STOPPED 无结束原因，重复 stop 会报错。

## 状态及兼容性变化

| 场景 | 本轮行为 |
|---|---|
| 正常受理并配送 | 保留原路线及决策，送达后继续等待返站 |
| 最后一个飞行任务和里程碑结束 | STOPPED，`end_reason: COMPLETED`，记录一次 COMPLETED 事件 |
| 手动结束 | STOPPED，`end_reason: MANUAL`，不把未完成订单统计为送达 |
| 重复 stop | 幂等返回，时间、原因和事件均不改变 |
| stop 与自然完成同时发生 | 自然完成若已发生，保留 COMPLETED 原因 |
| 暂停、空域受阻 | 不因墙钟经过或任务预计时间到达而自然完成 |
| 零订单开放运行 | 等待首单，不自动结束；可手动结束 |
| 全部拒单 | 启动后自然结束，但送达为 0，拒单单独统计 |
| 尚未释放订单、尚待调度订单 | 保持运行，不提前结束 |
| 订单暂空但仍有飞行任务 | 保守保持运行，不能只看订单数组长度结束 |
| 历史 STOPPED 无原因 | 保持 STOPPED，前端显示“已结束”，不推断为成功或手动结束 |

自然完成判断覆盖全部任务的起飞、取货、配送、送达、返站里程碑，并等待已登记的未来订单。新实例在最后任务结束时刻冻结，不累加到下一次轮询时刻。对于旧存档已经超出的 elapsed，保留已有时间，避免恢复时倒退。

新增字段均为向后兼容的附加字段：

- 快照及 SQLite 记录：`end_reason` 为 null / COMPLETED / MANUAL。
- 快照及 SQLite 记录：`pending_order_count` 记录有限实验尚未释放的订单，重复提交同一订单不重复消耗计数。
- 指标：`failed` 单独统计明确标记的失败结果。前端对旧响应缺失该字段按 0 处理。
- 历史摘要：附加 `end_reason`。SQLite 版本及原有四种状态不变，旧记录缺失的新字段使用默认值。

失败范围：现有 API 没有独立的飞行中失败指令或故障执行引擎。本轮对持久化订单的 `outcome: FAILED` 做防御性识别，既不计为送达，也不发出新的 DELIVERED 事件，保留剩余飞行任务的结束屏障；该分支使用故障注入单元测试验证，不声称真实故障处置通过。现有规划拒单、航线受阻暂停和超时风险行为保持原规则。

前端在接收 STOPPED 时立即清除轮询定时器并取消剩余轮询请求。重新创建或打开运行仍能启动新的订阅。运行区和历史列表区分“自然结束”“手动结束”；本次摘要展示耗时、送达、拒单、失败及未送达数。没有修改 CSS 或面板位置。

## 修改文件

1. `backend/delivery_runtime.py`：完成屏障、精确停钟、原因、幂等 stop、旧存档兼容和失败统计。
2. `backend/delivery_evaluation.py`：登记有限动态实验的未释放订单，不改变 shortest / nearest / distance_eta 的选机规则。
3. `backend/delivery_store.py`：保存历史摘要的结束原因。
4. `frontend/src/services/deliveryRuntime.ts`：兼容字段、结束标签、轮询判断及验证。
5. `frontend/src/components/LiveDeliveryControls.tsx`：终态停轮询、结束摘要及历史原因。
6. `frontend/src/components/DeliverySimulation.tsx`：结束后“未送达”展示，失败不显示成待配送。
7. 新增 `backend/tests/test_delivery_completion.py`；扩充 `frontend/tests/deliveryRuntime.test.mjs`。
8. 本交付记录。验收启动器、临时 Vite 配置、数据库和证据均在 `logs/stage2-1/`，不替换正式配置。

## 可信环境与集成验收

正式 5173/8001 组合未用于本轮通过结论。保留 8001 进程与数据库，不终止、不覆盖、不接管。

可信验收地址：

- 前端：`http://127.0.0.1:5175/`，启动工作目录 `E:\mozi`，Vite root 为 `E:\mozi\frontend`。
- 后端：`http://127.0.0.1:8002`，工作目录由验收启动器实际设置并打印为 `E:\mozi`。
- 独立数据库：`E:\mozi\logs\stage2-1\verification.sqlite3`。
- Vite 明确将 API 和遥测代理至 8002。直接 `/api/build`、经 Vite 的 `/api/build` 及本地 `backend.build_info` 指纹一致。
- 核验指纹：`425f20c1cfe5b704da441b1c015b5439207e4c858360d843ab440e2526269f4d`。
- 前端 PID 54416；首次后端 PID 55240；只重启自建验收后端后 PID 为 50536。源文件路径、命令、工作目录及 PID 证据见环境 JSON。

实际操作与结果：

1. 浏览器选择深圳、创建 1 单、启动、暂停、继续，并调整倍速。暂停期间 API 时间相等。
2. 最后返站后自然结束；时间精确等于 makespan，结束事件只有一次；多次读取时间及指标不变。
3. 前端实际显示自然结束摘要。监测配送 GET 数量，终态之后不再新增轮询请求。
4. 通过界面新建另一运行并手动结束，显示 MANUAL；未配送完成的订单不计为送达，重复 stop 不增加事件，轮询停止。
5. HTTP 验证零订单等待首单、全部拒单自然结束且 0 送达、重复 stop 幂等。
6. 重启仅由本轮创建的 8002 服务，四个测试运行（自然、手动、空运行手动、全部拒单）恢复的时间、状态、原因、订单、无人机、指标、事件全部一致。
7. 复核原 8001 PID 和源码指纹均未变化。

验收服务保留用于查看结果。5173 仍代理原 8001；要查看本次后端功能，请使用 5175，不将旧服务视为本次版本。

## 自动测试与命令

前端：

```powershell
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
```

后端（仅为本次命令设置搜索路径，执行后恢复，不修改环境文件）：

```powershell
$previousPath = $env:PYTHONPATH
try {
  $env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
  backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -q
} finally { $env:PYTHONPATH = $previousPath }
```

独立服务启动命令（端口已占用时不要重复执行）：

```powershell
backend\.venv\Scripts\python.exe logs/stage2-1/run_isolated_backend.py
node frontend/node_modules/vite/bin/vite.js --config logs/stage2-1/vite-verification.config.mts
```

验收启动器只给自身进程设置独立数据库和禁用物理桥接的测试参数；没有读写 `.env` 文件。HTTP 验收脚本为 `logs/stage2-1/api_verification.py`，在任何请求前先校验 8002 的源码指纹；后端重启后使用 `--after-restart` 比较终态基线。

结果：前端构建及 TypeScript 通过；前端测试 55 项通过；后端全量 171 项通过（新增 18 项确定性用例）。Lint 退出码 0，仍只有 `ScenarioWorkbench.tsx` 第 77、145 行原有的两条 effect 警告。新增测试使用可控时钟，没有墙钟等待。

新增后端用例覆盖三种策略自然完成、送达但未返站、暂停/恢复、零订单、全部/部分拒单、故障注入、孤立飞行任务、待调度订单、未来到单与幂等提交、队列与延迟里程碑、受阻暂停、重复停止、结束竞争、旧记录、待释放工作恢复、SQLite 重启、落盘失败回滚与重试。

## 证据与剩余问题

- `logs/stage2-1/environment-before.json`、`environment-isolated.json`、`environment-after.json`：环境与来源核验。
- `browser-proof.json`、`terminal-baseline.json`、`restart-proof.json`：UI、API、终态持久化证据。
- `natural-summary.png`、`manual-summary.png`：实际结束摘要截图。
- `backend-tests.txt`、`frontend-tests.txt`、`build.txt`、`lint.txt`：自动检查输出。
- 本轮在线地图出现一次 `InvalidStateError: The source image could not be decoded`，Cesium 停止渲染；配送控制、后端停钟和 React 摘要仍完成上述验证。未确定资源错误原因，按本轮约束未修改天地图或地图代码，不声称已解决。
- 原后端默认 discovery 的模块路径问题仍需临时 PYTHONPATH；原两条 lint 警告保留。
- 不包含真实飞行故障、真机验证、生产服务迁移或长期压力测试。空运行是等待首单的开放接单流，不属于已完成批次；有限未来到单需登记 pending_order_count，当前实验入口已登记。
