# 阶段 2.3.1：历史实验存档交付记录

验收日期：2026-10-25。范围为配送运行的历史存档和只读查看；没有开发三维回放播放器、AI Agent 或新调度算法。所有无人机故障均为软件仿真。

## 1. 修改前检查与复用范围

检查了 `delivery_runtime.py`、`delivery_store.py`、`delivery_api.py`、`delivery_evaluation.py`、相关测试，以及前端 `deliveryRuntime.ts`、`DeliverySimulation.tsx`、`LiveDeliveryControls.tsx`。

原系统已有稳定 UUID 运行 ID、创建时间、请求幂等键、SQLite 检查点、订单/机队最终状态、故障和事件持久化、自然/手动结束原因及重启恢复。原来的历史列表只能打开运行并接入实时查询；没有独立的只读详情，也没有保存执行过程中的位置帧。开始/结束的墙上时间缺失。

本次沿用原运行 ID 和原数据库，增加运行过程记录器、独立帧表和只读接口。原 `delivery_experiments` 是场景工作台的算法对比实验，保留其用途；本次存档的是实际配送运行，不再创建另一套重复实验 ID。

## 2. 可信环境与数据库保护

| 项目 | 实测值 |
| --- | --- |
| 前端 | `http://127.0.0.1:5175/`，Vite PID 54416 |
| 前端验收配置 | `logs/stage2-1/vite-verification.config.mts`，`/api` 和遥测 WebSocket 代理到 8002 |
| 后端 | `http://127.0.0.1:8002/`，最终 PID 50828 |
| 启动器 | `E:\mozi\logs\stage2-2\run_isolated_backend.py`，工作目录 `E:\mozi` |
| 独立数据库 | `E:\mozi\logs\stage2-2\verification.sqlite3`，沿用原路径 |
| 源码指纹 | `2593db1566a72c6069d2116bc8591f13b6494b842931ec42e8e03054152efa26` |
| 旧 8001 | PID 28160，未停止、覆盖或接管 |

本地 `backend.build_info.capture_build_info()`、8002 `/api/build`、5175 代理的 `/api/build` 三者指纹一致。仅重启了核对过启动命令的 8002 进程两次，第二次用于持久化恢复验证。未改动环境文件、密钥或天地图配置。项目日常 Vite 配置的默认端口/代理未被改写；本轮验收使用上述独立配置。

现有验收服务的启动命令如下，应先检查端口归属，已运行时不要重复启动或接管其他进程：

```powershell
# 在 E:\mozi 的两个终端分别运行；沿用原独立数据库。
backend/.venv/Scripts/python.exe logs/stage2-2/run_isolated_backend.py
node frontend/node_modules/vite/bin/vite.js --config logs/stage2-1/vite-verification.config.mts
```

迁移前通过 SQLite backup API 备份正在使用的独立数据库，包含原有 **19 条运行记录**：

- 备份：`logs/stage2-3-1/pre-history-migration-20261025-095337.sqlite3`
- SHA-256：`03f00959382ce2edacc351c7bcf9a7900412d9ff78f90ad436adbc1fbf13b0e9`
- 原始 ID 和备份路径清单：`logs/stage2-3-1/migration-backup.json`

升级后上述 19 条 ID 均可查询。数据库没有清空或替换。

## 3. 修改文件

| 文件 | 改动 |
| --- | --- |
| `backend/delivery_recording.py`（新增） | 仿真时间采样、关键检查点、帧去重、采样降密度和待提交帧 |
| `backend/delivery_runtime.py` | 开始/结束时间；在原推进、控制、故障、改道边界记录状态；独立无推进快照 |
| `backend/delivery_store.py` | 加法迁移、检查点与帧原子提交、分页只读历史查询、旧记录兼容 |
| `backend/delivery_api.py` | 四个只读历史接口；导入运行标记历史缺口 |
| `backend/tests/test_delivery_history.py`（新增） | 18 个可控时间、事务、迁移、恢复和历史隔离测试 |
| `frontend/src/services/deliveryHistory.ts`（新增） | 历史类型、返回格式校验、算法和日期显示 |
| `frontend/src/services/deliveryRuntime.ts` | 可选日期及超时指标类型，兼容原快照 |
| `frontend/src/components/DeliveryHistory.tsx`（新增） | 历史列表、分页、只读详情、故障/机队/采样信息 |
| `frontend/src/components/LiveDeliveryControls.tsx` | 用历史组件替换原简单运行列表；保留显式进入实时控制入口 |
| `frontend/src/components/DeliverySimulation.css` | 历史详情样式、长 ID 换行和内容滚动 |
| `frontend/tests/deliveryHistory.test.mjs`（新增） | 4 个历史类型/兼容性/显示测试 |
| 本文档 | 交付与证据记录 |

没有修改 `DeliverySimulation.tsx`、地图渲染、配送评估模块或 `shortest` / `nearest` / `distance_eta` 核心选择逻辑。原 READY / RUNNING / PAUSED / STOPPED 和 COMPLETED / MANUAL 语义保持不变。

## 4. 存储结构与采样

### 4.1 运行检查点

继续使用 `delivery_runs(id, state, saved_at, record, summary)`，`delivery_keys` 继续负责请求幂等。JSON 增加可兼容字段：

- `created_at`：原创建 UTC 时间。
- `started_at`：首次开始运行的 UTC 时间，暂停/继续不覆盖。
- `ended_at`：首次自然或手动结束的 UTC 时间，重复停止不覆盖。
- `archive_snapshot`：本次保存时的只读运行快照，不含重复的完整规划。
- `recording`：格式版本、记录来源、开始/最后记录时刻、序号、采样步长、上次订单状态和去重摘要。

时间分为 UTC 运行元数据和以秒为单位的仿真时间。前端将 UTC 日期转换为浏览器本地时间，历史帧始终使用仿真时间。

订单、故障、事件、场景及执行时间线继续由原检查点持久化；最终摘要包含算法/版本、订单数量、受理/送达/失败/拒单/准时/迟到送达/进行中超时，以及平均/P95 送达时间和计划航程。

### 4.2 轨迹帧

```sql
CREATE TABLE IF NOT EXISTS delivery_run_frames (
  run_id TEXT NOT NULL REFERENCES delivery_runs(id),
  seq INTEGER NOT NULL,
  time REAL NOT NULL,
  sample_tick INTEGER,
  frame TEXT NOT NULL,
  PRIMARY KEY (run_id, seq)
);
```

`frame` 保存：`seq`、`time`、帧类别、运行状态/倍速/结束原因、全部无人机的 ID、经纬度/高度、电池、阶段、关联订单/故障、指标、订单状态变化和 `event_sequence`。完整事件通过事件接口读取；`event_sequence` 将帧与已发生事件关联。初始帧包含初始机队，订单创建会产生订单状态检查点，后续保存订单状态变化量。

默认每 **5 仿真秒**记录常规帧，同时保留航段转折/阶段边界、订单变化、时限边界、启动/暂停/继续/结束、改道、故障注册/触发/跳过及应急结束检查点。同一仿真时刻允许多帧，用递增 `seq` 保留操作和事件的先后顺序；内容完全一致的重复保存不新增帧。

记录器接在原运行推进流程中，在未来故障或改道修改执行路径**之前**记录已推进区间。后台定时保存一次跨过多个仿真秒时，会从当时实际执行的时间线取得所需样本，不重新派单，也不在历史查询时重跑算法。大步推进与逐秒推进一致性、故障恰在送达时刻及改道前帧不变均有测试。

常规帧超过约 4000 帧时，间隔按 5、10、20……秒倍增，删除不在新网格上的**普通采样帧**，保留事件/状态/转折帧。总帧数还包含这些关键帧，并非硬性限制为 4000；用户大量操作和事件仍可能增加存储。分页游标使用 `seq`，允许降密度后的序号缺口。

检查点、摘要、新帧、采样清理和请求幂等键在同一 SQLite 事务提交。只有提交成功才清空内存待写帧；写入失败可重试，不会留下只有最终检查点、缺少对应帧的半成品。单事务故障回滚有专门测试。

### 4.3 兼容与回退

迁移仅新增 `delivery_run_frames`，不删除/重命名原表；日期、记录元数据均为可选 JSON 字段。旧格式导入继续可用。

- 原来已结束、未记录轨迹的运行：仍可看原检查点、指标和事件，帧数为 0，开始/结束日期显示“未记录”。
- 升级后继续使用的旧运行：从升级检查点开始记录，标记 `legacy_checkpoint`，更早部分显示缺口。
- 导入的运行：新运行 ID，标记 `imported_checkpoint` 或 `imported_scene`，不将导入前或重新构建的过程冒充已记录历史。
- 老检查点的只读详情仅在隔离对象中投影其保存时状态，不进入实时注册表，不推进时钟，不落库，也不生成历史帧。
- 已完成的原阶段 2.1/2.2 运行恢复后仍保持终态和停钟；未完成 RUNNING 的原恢复规则继续为 PAUSED。

回退应用代码时，可保留新表，旧程序忽略它即可，但旧程序运行期间不会继续记录历史帧。若确需回退数据库，应先停止核对过来源的 **8002**，保留现数据库及 WAL 的备份，再恢复上述备份到独立路径并使用隔离启动配置；恢复备份会舍弃备份之后的新实验，不应自动执行。此次未执行数据库回退。

## 5. 只读 API

| 方法与路径 | 返回与用途 |
| --- | --- |
| `GET /api/delivery/history?limit=20&offset=0` | `runs,total,limit,offset`；按创建插入次序倒序；limit 1–100 |
| `GET /api/delivery/history/{id}` | 摘要、保存时快照、完整故障、最近 200 条事件及采样元信息 |
| `GET /api/delivery/history/{id}/frames?after_seq=0&limit=200` | `run_id,frames,has_more,next_after_seq`；limit 最大 1000 |
| `GET /api/delivery/history/{id}/events?after_id=0&limit=200` | `run_id,events,has_more,next_after_id`；limit 最大 1000 |

不存在的运行返回 404，分页参数使用 FastAPI 参数校验。这些接口只读数据库，不调用实时 `get_run` / `sync` / `save`，不启动、恢复或推进仿真。正在运行的记录仍可能被**原有后台驱动**正常更新，历史查询不是冻结/暂停功能。终态存档多次查询保持时间、指标、故障和帧一致。

现有 `/runs`、`/runs/{id}`、控制、保存和导入导出接口继续保留。历史页按 20 条分页，不在前端一次加载全部轨迹。

## 6. 前端使用

进入 5175 → 选择城市 → 进入实时配送，在现有侧栏展开 **“历史实验存档”**。列表显示运行 ID、日期、算法、结束原因和订单统计，点击 **“查看实验详情”** 查看只读快照、订单、机队、故障和采样范围。

查看详情不会替换当前地图或运行 ID。保留了单独的 **“进入该运行的实时控制”** 按钮，以兼容原先恢复运行的功能；只有明确点击它才切换到原实时接口。详情有“只读存档”标记，旧历史缺口单独提示。本轮没有播放、拖动进度或重新运行算法的行为。

## 7. 自动化测试

在 `E:\mozi` 执行：

```powershell
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q
```

| 检查 | 实际结果 |
| --- | --- |
| TypeScript + Vite 构建 | 通过，1942 modules，6.01 秒 |
| 前端 lint | 退出码 0；原有 `ScenarioWorkbench.tsx:77`、`:145` 两处 `set-state-in-effect` 警告；本次无新增 lint 警告 |
| 前端测试 | **62/62 通过**，新增历史测试 4 项 |
| 后端完整 unittest | **214/214 通过**，24.683 秒，新增历史测试 18 项 |

后端新测试覆盖：初次建档、两次独立运行、自然/手动结束日期与原因、每 5 秒样本、已知速度/位置/高度/电池一致性、部分成功/失败、迟到仍算送达、无人机故障、暂停继续、同输入大/小步推进一致性、送达瞬间故障、改道前历史不被覆盖、只读查询不推进运行、重复保存/请求去重、重启恢复、导入缺口、分页、长运行降采样、事务写入失败回滚以及旧数据库/其他原表保留。

本轮测试输出保存在 `logs/stage2-3-1/backend-test.txt`、`frontend-build.txt`、`frontend-lint.txt`、`frontend-test.txt`。PowerShell 会将 Python unittest 写入 stderr 的正常摘要包装为 `NativeCommandError` 文本；进程真实退出码为 0、末尾为 `Ran 214 tests ... OK`，并非 unittest 失败。

## 8. 可信 HTTP 集成与重启实测

通过 **5175 代理到 8002** 实际创建、控制和存档了以下运行：

| 运行 ID | 结束原因 | 送达/失败/拒单 | 帧数 | 最终仿真秒 |
| --- | --- | --- | --- | --- |
| `bfca330ff6cd4afb9bb9cc3d82129cfb` | COMPLETED | 1 / 0 / 0 | 186 | 871.7446281545708 |
| `a4604bc7b0d841f49ed1022252cd19a6` | MANUAL | 0 / 0 / 0 | 7 | 0.1239999999961583 |
| `91221fe5b1494d2eb01d2d1efe9bec49` | COMPLETED | 2 / 2 / 0 | 205 | 908.4104363262957 |

第三条在仿真第 10 秒触发指定无人机故障，记录包含故障标识及应急过程；失败订单没有计入送达。未完成飞行仍按阶段 2.2 生命周期处理。

实测断言包括：相同创建请求返回相同 ID；三条记录独立；暂停期间重复历史读取一致；游标分页没有重复帧且时间非降序；最后一帧与终态时间一致；重复保存不新增帧；旧 19 条记录仍存在；旧已结束记录为 0 帧且明确缺口。

随后只重启了 8002（PID 53292 → 50828），重新查询上述三条：全部指标、起止时间、结束原因、最终仿真时刻和**全部历史帧逐项一致**。并再次核对本地/代理/后端指纹。

证据：

- `logs/stage2-3-1/http-verification.json`
- `logs/stage2-3-1/restart-verification.json`
- `logs/stage2-3-1/{运行ID}-detail.json`、`{运行ID}-frames.json`
- 复现脚本：`backend/.venv/Scripts/python.exe logs/stage2-3-1/verify_http.py`。该脚本会在当前可信独立数据库**新增三条验收运行**，不清理或覆盖旧记录；服务需先用原隔离启动器运行。

## 9. 真实浏览器验收

使用 agent-browser 的独立 Chrome 会话 `mozi-stage231`，真实访问 `http://127.0.0.1:5175/`，未使用 8001。

| 项目 | 结果与证据 |
| --- | --- |
| 历史列表与分页 | 通过，23 条（19 条原记录 + 3 条 HTTP 验收 + 1 条浏览器验收），可翻至第二页再返回 |
| 查看自然/手动/故障历史 | API 三类已验证；浏览器查看自然及故障详情，订单统计、算法、日期、205 帧和模拟迫降状态正确显示 |
| 旧记录提示 | 通过，浏览器显示 0 帧、日期未记录和“未补算或生成缺失轨迹” |
| 详情只读隔离 | 通过，当前运行 ID 未变，4 个无人机坐标未变，Cesium 实例未重建；对所选旧实验只发 GET `/history/{id}`，未接入其 `/runs/{id}` |
| 原实时查询 | 当前运行原轮询继续存在，和选中的历史详情查询区分；正常后台运行不因看历史而暂停 |
| 暂停期间查看详情 | 通过，当前位置冻结，切换历史不影响暂停状态和地图 |
| 相同详情重复打开 | 通过，不停留在加载状态 |
| 后端重启后查看故障历史 | 通过，重启后刷新仍显示相同记录、2 送达/2 失败、205 帧 |
| Cesium 回归 | scene mode 3、天地图加载完成、4 个三维定位点、1 条订单航线，诊断期间无 renderError |
| 继续运行与自然结束 | 通过，浏览器继续后位置发生变化；随后 STOPPED/COMPLETED，750ms 间隔再次读取时间/指标/位置均冻结 |
| 窄屏 | 390 / 760 / 1280 / 1920px 实测，document scrollWidth 与窗口宽度一致，详情无横向溢出，canvas 始终只有 1 个 |
| 页面未捕获异常 | 浏览器 `errors --json` 返回空数组 |

截图：

- [桌面故障详情与现有地图](../logs/stage2-3-1/history-desktop.png)
- [旧记录兼容提示](../logs/stage2-3-1/history-legacy.png)
- [390px 详情](../logs/stage2-3-1/history-mobile.png)
- [390px 故障详情](../logs/stage2-3-1/history-mobile-fault.png)
- [重启后详情](../logs/stage2-3-1/history-after-restart.png)
- [最终工作台](../logs/stage2-3-1/history-final.png)

数值证据：`browser-desktop-proof.json`、`browser-paused-proof.json`、`browser-completion-proof.json`、`browser-mobile-proof.json`、`browser-widths.txt`、`browser-errors.json`，均在 `logs/stage2-3-1/`。

浏览器脚本调试中出现过一次旧 ref 失效、一次未等待异步详情加载以及一次诊断脚本顶层变量重复声明，随后通过重新获取 snapshot、等待详情选择器和 IIFE 修正；它们是验收脚本问题，最终页面异常记录为空，不计为产品通过或失败的替代证据。

## 10. 边界、未验证项和剩余风险

- **代码确认：**查询路径不推进仿真；帧由执行推进过程中产生；保存是原子事务；核心策略、状态机、地图逻辑未重写。
- **运行验证：**214 后端/62 前端测试、构建、可信 HTTP、数据库迁移/重启以及上述浏览器交互均实际完成。
- **未验证：**本轮未重新进行完整的底图断网回退矩阵、所有城市三维验收、全部浏览器缩放/键盘/读屏测试；本轮没有更改相应地图代码，不能把前阶段验收当成本轮逐项重新实测。
- 不是逐渲染帧录像；普通采样默认 5 秒，长运行进一步变稀，但保留关键事件和转折。将来播放器应遵守采样范围与事件顺序，不能宣称恢复每个渲染帧。
- 在线查看 RUNNING 历史显示最近持久化检查点，可能滞后于实时画面；同一运行仍会由正常执行继续追加数据。页面显式刷新，不新增历史轮询。
- 故障事件和关键帧未设总量硬上限；没有进行万级实验、大规模机队或多进程压力测试。现有单 worker/数据库租约约束继续适用。
- 突然进程崩溃可能丢失最后一次 SQLite 提交之后尚在内存的状态，通常受原有约 2 秒墙上时间后台保存周期限制；完整提交之前的数据不声称已经落盘。事务失败、正常重启与原进程恢复测试通过，不等同于掉电可靠性认证。
- 旧缺失轨迹无法恢复，未推测或伪造。存档页保留显式进入实时控制的旧功能，查看详情本身保持只读。

阶段 2.3.1 的历史存档范围已达到本轮验收目标；三维回放与新算法不属于本轮交付。
