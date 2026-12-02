# 阶段 2.3.3：实验数据导出系统

交付与验收日期：2026-10-25。本轮实现历史配送实验的只读 JSON / CSV 数据包导出，不开发新策略、AI Agent，不修改播放器或 Cesium 地图。

## 1. 架构检查

检查了历史存储、运行模型、历史 API、回放服务/详情页及已有导出实现。

| 已有能力 | 本轮处理 |
| --- | --- |
| SQLite `delivery_runs` 检查点、摘要、订单/机队/故障/完整事件 | 复用，不新增导出记录或实验 ID |
| `delivery_run_frames` 原始时间戳和三维轨迹帧 | 按原序号导出，无坐标插值或算法重算 |
| 阶段 2.3.2 的 `last_seq` / `last_event_id` / 缺口元信息 | 在导出记录中保留 |
| `/runs/{id}/export` 场景文件 | 会接入实时运行，不用于只读历史导出；保持原功能 |
| 工作台算法对比 CSV | 属于另一种实验结果，未拿来冒充历史运行指标 |
| 前端现有 Blob 下载方式 | 沿用浏览器下载机制，另加 ID/类型/大小校验、取消和错误提示 |

实际运行指标是：`accepted`、`rejected`、`failed`、`delivered`、`on_time`、`late_delivered`、`overdue`、`average_delivery_seconds`、`p95_delivery_seconds`、`planned_distance_m`。它们分别为计数、仿真秒和计划航程米；本轮没有自行增加平均等待、实际累计航程或准时率。

订单具有创建/时限/预计送达/开始等仿真时刻、局部取送点、派单解释和终态；故障订单还有实际保存的 `failed_at`。轨迹帧具有 `seq,time,state,kind,event_sequence,metrics,drones,order_changes`，设备包含经纬度、高度、电量、阶段、关联订单和故障状态。

`experiment.*_at_utc` 是真实日期；订单/事件/检查点中的时间是运行起点以来的仿真秒。取送点 `pickup_local/dropoff_local` 是中心附近的局部平面米坐标，不能标为经纬度。旧记录的轨迹缺失以空帧/缺口标识表示，不能从最终规划补造。

## 2. 修改文件

| 文件 | 变更 |
| --- | --- |
| `backend/experiment_export.py`（新增） | 确定性 JSON/ZIP、CSV、字段说明、校验清单、输出白名单和大小/并发限制 |
| `backend/delivery_store.py` | 复用历史详情投影，增加单次只读事务的一致存档读取及读取前大小检查 |
| `backend/delivery_api.py` | 新增历史导出 GET；流式文件响应及取消时资源清理 |
| `backend/tests/test_experiment_export.py`（新增） | 14 项公共 ASGI/HTTP 边界测试 |
| `frontend/src/services/experimentExport.ts`（新增） | 安全 URL、下载校验、有界读取、取消/超时、Blob 保存 |
| `frontend/src/components/ExperimentExport.tsx`（新增） | 历史详情下载区、准备状态和错误反馈 |
| `frontend/src/components/DeliveryHistory.tsx` | 挂载下载区，切换实验后取消旧下载 |
| `frontend/tests/experimentExport.test.mjs`（新增） | 5 项下载服务边界测试 |
| 本文档 | 结构、字段单位、验收及限制 |

没有新增运行时依赖；后端只用标准库生成 CSV、JSON、ZIP 和校验值。未修改数据库表结构、原记录、环境文件、天地图、配送算法、故障引擎或状态机。

## 3. API

```http
GET /api/delivery/history/{run_id}/export?format=json
GET /api/delivery/history/{run_id}/export?format=zip
```

默认 `format=zip`。ID 为 1–100 位 ASCII 字母/数字/下划线/短横线，首位必须为字母或数字；参数使用 SQL 绑定，不成为文件路径或 ZIP 成员名。格式只接受 json/zip。

成功响应：

- `Content-Disposition: attachment; filename="mozi-experiment-{run_id}.json|zip"`
- `X-Experiment-ID`：严格绑定所选历史运行。
- `Content-Length`：完整生成后的实际字节数。
- `ETag`：完整下载文件的 SHA-256。
- `Cache-Control: no-store`、`X-Content-Type-Options: nosniff`。
- JSON 为 UTF-8 `application/json`；数据包为 `application/zip`。

错误：无效 ID/格式/存档数据为 422，不存在为 404，大小超限为 413，已有两个下载占用名额为 429。失败在发送下载响应头前返回，不发送伪装成功的截断包。

这个 JSON 是独立的分析导出格式，不能当作原 `/scenes/import` 的场景文件；原场景导出/导入协议保持不变。

## 4. 文件结构与 schema

ZIP 固定包含：

```text
mozi-experiment-{run_id}.zip
  experiment.json
  metrics.csv
  orders.csv
  drone_trajectory.csv
  events.csv
  FIELDS.md
  manifest.json
```

### experiment.json

顶层 `schema_version: 1`、`format: "mozi-experiment-export"`：

| 字段 | 内容 |
| --- | --- |
| `experiment` | ID、城市、原算法 ID/名称/版本、原运行状态/结束原因、UTC 日期、存档仿真时刻、订单数 |
| `configuration` | 保存的 seed、deadline_seconds、distance_tolerance；不适用/未知可为空 |
| `coordinates` / `units` | 经纬度、局部原点、局部轴向、模拟高度及各单位语义 |
| `recording` | 原采样版本、来源、数量、范围、序号上界、间隔、缺口及 trajectory_status |
| `metrics` | 原保存快照的指标，无新算法或额外指标重算 |
| `orders` | 原订单结果、取送点、候选、解释、失败时间等已知业务字段 |
| `drones` | 保存时的最终/当前机队状态 |
| `faults` / `events` | 完整已存故障与事件，事件不局限于详情页面最近 200 条 |
| `checkpoints` | 全部已存帧，保持原 seq/time/状态/坐标，不插值 |
| `trajectory` | `encoding: "checkpoints[].drones"`、点数及 `interpolated: false`，避免在 JSON 再重复存一份轨迹 |

导出采用已知业务字段白名单，不输出数据库路径、原始内部检查点、环境字典、Token 或密码。字段缺失继续缺失或为空，不推断未知结束原因。旧记录可保留原有订单/机队/指标，但 `checkpoints=[]`、点数 0、`trajectory_status=missing`；部分记录为 partial，不补齐早期轨迹。

### CSV 字段

四表均为标准 CSV、UTF-8 BOM、CRLF。每个数据行均带 `run_id`，空表仍有完整表头。完整逐列说明随包写入 `FIELDS.md`。

| 表 | 主要列及单位 |
| --- | --- |
| `metrics.csv` | 城市、algorithm/version、state/end_reason、`*_at_utc`、`checkpoint_sim_seconds`、各 `*_count`、平均/P95 仿真秒、`planned_distance_m` |
| `orders.csv` | order/drone/fault ID、accepted/state/outcome、`failed_sim_seconds`、创建/时限/开始/预计送达秒、送达/返站事件秒、late/overdue、payload_kg、`pickup/dropoff_x/y_local_m`、解释 |
| `drone_trajectory.csv` | frame_seq、sim_time_seconds、run_state/end_reason、drone_id、lon_deg/lat_deg/altitude_m、battery_percent、phase、关联订单/故障、应急截止秒、event_sequence |
| `events.csv` | event_id、sim_time_seconds、kind/message、订单/无人机/故障 ID |

必须保留的语义：

- JSON 原订单 `created_at/deadline_at/start_at/estimated_delivery_at/failed_at`、事件 `time`、故障 `at/registered_at/processed_at`、帧 `time` 和设备 `emergency_until` 均为**仿真秒**。CSV 相应列显式带单位。
- `*_at_utc` 为原保存的真实 UTC ISO 8601 日期；未知留空。
- `lon_deg/lat_deg` 为模拟使用的 WGS84 度坐标。局部 x 向东米、y 向北米，原点在 JSON；不是测绘级投影转换。
- `altitude_m` 为传给 Cesium 的模拟椭球高度米，不声称是实测离地高度。
- `battery_percent` 为 0–100；布尔 CSV 编码 1/0，未知留空。
- `planned_distance_m` 是计划航程，不能改名为实际累计飞行距离。
- `delivered_event_sim_seconds` / `returned_event_sim_seconds` 只从已存 DELIVERED / RETURNED 事件读取；没有事件留空，绝不把预计时间当作实际完成时间。
- 同一仿真时刻允许多帧，使用 frame_seq 确定顺序。没有把时间强行改为严格递增。
- 失败/拒单不计入送达；迟到成功仍计送达；MANUAL 不代表订单全部完成。

为避免电子表格把不可信文本当公式，去掉前导空白后以 `= + - @` 开头的**字符串**在 CSV 中加单引号；数值负坐标不改变。JSON 保留原文本。标准 CSV 引号规则保留中文、逗号、双引号和换行。

### manifest 与确定性

`manifest.json` 绑定 run_id、源保存时间、采样元信息，并列出其余六个文件的 SHA-256 和未压缩字节数；不递归校验自身。ZIP 成员名固定，时间戳固定为 1980-01-01，不写本次导出的系统时间。JSON 排序键，CSV 和帧/事件顺序稳定。

同一**已保存快照**重复导出 JSON 或 ZIP 字节一致。若后台正常推进/保存更新了源记录，源保存时间和数据改变，导出自然可能不同；导出本身不冻结或暂停实时实验。

## 5. 只读、一致性和资源限制

存储层在同一连接锁及 SQLite SAVEPOINT 只读事务中读取记录、摘要与全部对应帧，避免 JSON、CSV 分别查询时混入不同版本。解析/序列化使用该次读取的固定数据；所有文件来自同一份 document。

此路径不使用实时 `get_run`、`sync`、`save`、控制、故障注入或创建接口。原历史详情的旧检查点投影继续复用，不生成旧轨迹。源文件读取完即结束数据库读事务，下载慢不会一直持有数据库锁。

当前限制：

- 源记录、摘要和帧 JSON 总量最多 **16 MiB**，取出/解析前先 SQL 统计。
- 最多 **20,000 帧、100,000 条设备轨迹行**。
- 单文件/ZIP 累计未压缩输出最多 **32 MiB**，ZIP 成品也不超过 32 MiB；超限整体失败，不截断。
- 临时输出超过 **2 MiB** 自动由内存转入系统临时文件，按 64 KiB 流式发送。
- 同时最多 **2 个**正在生成或下载的导出；完成、取消或异常均关闭临时文件并释放名额。
- 前端一次一份下载、60 秒超时；校验实验 ID 响应头和 Content-Type，有界读取最多 32 MiB，切换详情/离开时取消旧请求。

测试曾复现连接在响应头阶段断开后文件/名额未释放的问题，现通过自有 StreamingResponse 的 finally 清理修复，取消/并发回归通过。没有仅隐藏异常。

## 6. 可信环境和数据库保护

| 项目 | 最终核验值 |
| --- | --- |
| 前端 | `http://127.0.0.1:5175/`，PID 54416 |
| 代理 | `logs/stage2-1/vite-verification.config.mts`，API/遥测到 8002 |
| 后端 | `http://127.0.0.1:8002/`，最终 PID 30032 |
| 真实源码/工作目录 | `E:\mozi`；原 `logs/stage2-2/run_isolated_backend.py` 启动器 |
| 原独立数据库 | `logs/stage2-2/verification.sqlite3`，保留 |
| 旧 8001 | PID 28160，未操作 |
| 源码指纹 | `4a3871b5d2201c009a3df8f7667e0f0f90de7c5eadf2d38324178342a08c6e13` |

修改前确认阶段 2.3.2 的本地/5175/8002 指纹一致；最终三者再次一致。只重启了核对过启动命令和监听 PID 的 8002（56232 → 52480 → 30032），没有改环境文件、数据库路径或 8001。

保护性 SQLite 备份：`logs/stage2-3-3/pre-export-20261025-104558.sqlite3`，包含 23 条运行；SHA-256 `8e0e98715411ef3516038c4be4b21f2d963d6bed2e5ae9ab6f7a26cb7fb97618`。没有执行数据清理或迁移。

现有验收服务启动命令，在项目根目录两个终端分别运行；已运行时不要重复启动：

```powershell
backend/.venv/Scripts/python.exe logs/stage2-2/run_isolated_backend.py
node frontend/node_modules/vite/bin/vite.js --config logs/stage2-1/vite-verification.config.mts
```

## 7. 自动化测试

```powershell
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q
```

| 项目 | 实际结果 |
| --- | --- |
| TypeScript + Vite build | 通过，1947 modules；JS 479.13 kB / gzip 146.57 kB |
| lint | 通过，退出码 0；只有原 `ScenarioWorkbench.tsx:77,145` 两处警告 |
| 前端测试 | **80/80 通过**，新增 5 项 |
| 后端完整 unittest | **230/230 通过**，最终 19.879 秒，新增 14 项 |

新增测试覆盖：正常完成、故障下降/失败时间、手动结束、JSON schema、四表解析、中文/引号/逗号/换行、CSV 公式保护、轨迹与回放帧一致、缺失轨迹/日期/结束原因、无效 ID/格式/404、重复字节一致/manifest、不同实验隔离、RUNNING 可控时间下导出不推进、SQLite 写授权被禁止时导出成功、源/帧/轨迹/输出限制、断线释放、双下载并发上限、未知内部环境字段排除，以及前端 ID/类型/体积/错误/超时/取消。

后端测试直接经过 FastAPI 的公共 ASGI HTTP 边界，使用临时 SQLite 与可控时间。现环境 TestClient 所需的 httpx2 不存在，因此没有安装新依赖，使用标准库异步 ASGI 驱动；真实 TCP/Vite 代理下载另行在浏览器验证。

日志均在 `logs/stage2-3-3/`：`frontend-build.txt`、`frontend-lint.txt`、`frontend-test.txt`、`backend-test.txt`。

## 8. 真实浏览器下载与内容验证

通过独立 Chrome 会话 `mozi-stage233` 访问 5175，进入已有历史详情，点击页面的“下载 JSON”“下载 CSV 数据包”。没有为验收创建新运行。

| 实验 | ID | 帧 / 轨迹行 / 事件 | ZIP 字节 | 结果 |
| --- | --- | --- | --- | --- |
| 正常完成 | `bfca330ff6cd4afb9bb9cc3d82129cfb` | 186 / 744 / 9 | 22964 | 1 送达，COMPLETED |
| 模拟故障 | `91221fe5b1494d2eb01d2d1efe9bec49` | 205 / 820 / 23 | 34899 | 2 送达 / 2 失败，COMPLETED |
| 手动结束 | `a4604bc7b0d841f49ed1022252cd19a6` | 7 / 28 / 7 | 7769 | 0 送达，MANUAL |
| 旧无轨迹 | `763a8bb09582469ea94aa7f515c8587e` | 0 / 0 / 10 | 7364 | 原指标保留，轨迹 CSV 只有表头，标记 missing |

正常和故障实验均下载了单独 JSON；四类实验均下载 ZIP。Python 标准库实际解析磁盘文件并核对：

1. JSON 与 ZIP 内 experiment.json 字节相同。
2. 元信息和所有 CSV 行严格绑定各自运行 ID。
3. 全部 checkpoint 与同 ID 的历史帧 API 逐项相等。
4. 每个轨迹行的 frame_seq、time、经纬度、高度、电量和阶段与原帧逐项相等。
5. 订单和指标与历史详情原快照相等，故障订单 `failed_at` 被保留。
6. 全部事件 CSV 文本与原 JSON 事件相等，包含中文。
7. manifest 的每个文件字节数/SHA-256 均正确。
8. 重复点击正常实验 ZIP 下载，与先保存的独立参考副本**字节一致**，SHA-256 为 `e484c1fae912b2e427976fa58e4b6e981f1c7510a9489aa71a1474bd0f5c691f`。
9. 下载前后 23 条运行、588 帧、23 个请求键的内容哈希完全相同；没有新增、更新或删除历史记录。
10. 原实时运行 ID、4 个设备坐标未改变，Cesium mode 3、renderError 为空；请求仅为历史 GET。

最终数据库审计摘要：

- delivery_runs：`1f01535481606492b8ed22c46af4a30fb25eeacec2d8e3db63da372761dac5a6`
- delivery_run_frames：`e9d80c21266c35be77229d65fb348abb4e2ea6145c7510f4b044535cedecea07`
- delivery_keys：`2def2b3380faa7f7576d9f73801e66688a6792a7364396e8542ad441fca49713`

UI 有准备状态、重复点击禁用、取消/超时和失败提示。390px 实测没有横向溢出，两个下载入口可用；最终浏览器未捕获异常为空。

### 下载验收中发现和处理的问题

- agent-browser 的 `download` 助手最初报告取消，直接 GET 下载诊断链接也同样取消。保持应用不变，仅为该独立 Chrome 会话通过 CDP 设置原生 Windows 绝对下载目录后，页面按钮正常下载到磁盘；Browser.downloadProgress 明确记录 completed 和真实路径。不能将最初取消当成通过。诊断调整没有修改用户浏览器配置或应用代码。
- 首轮内容逐项检查发现故障订单 `failed_at` 未列入白名单。新增失败测试，补齐 JSON 字段和 CSV `failed_sim_seconds` 后通过，并重新下载、核验全部最终文件。
- 修复前的诊断文件保留在 `before-failed-at-fix/`，不作为最终验收产物。最终数据在 `downloads/`。

### 证据位置

均位于 `logs/stage2-3-3/`：

- `downloads/mozi-experiment-{id}.json|zip`：真实浏览器下载文件。
- `download-verification.json`：内容校验及数据库只读结果。
- `repeat-reference.zip`、`repeat-download.json`：重复下载独立副本与校验。
- `download-events.json`：Chrome 下载开始/进度/完成事件。
- `browser-isolation.json`、`browser-errors.json`、`mobile-layout.json`。
- `source-verification.json`、`database-backup.json`、`before-download-db.json`。
- `verify_downloads.py`：只读复验脚本；已有下载文件及可信服务可用时运行 `backend/.venv/Scripts/python.exe logs/stage2-3-3/verify_downloads.py`。

截图：[桌面入口](../logs/stage2-3-3/export-desktop.png)、[故障实验下载区](../logs/stage2-3-3/fault-export-desktop.png)、[390px 下载区](../logs/stage2-3-3/export-mobile.png)。

## 9. Pandas 使用与未验证项

CSV 已由标准库 csv.DictReader 完整解析，保留准确列数、中文、引用和浮点值。当前项目虚拟环境和系统 Python 都未安装 Pandas；没有为本轮改动增加它，因此**Pandas 本身的读取未实测**。在分析环境安装后，可使用：

```python
import zipfile
import pandas as pd

with zipfile.ZipFile('mozi-experiment-RUN_ID.zip') as archive:
    metrics = pd.read_csv(archive.open('metrics.csv'), encoding='utf-8-sig')
    orders = pd.read_csv(archive.open('orders.csv'), encoding='utf-8-sig')
    trajectory = pd.read_csv(archive.open('drone_trajectory.csv'),
                             encoding='utf-8-sig', float_precision='round_trip')
    events = pd.read_csv(archive.open('events.csv'), encoding='utf-8-sig')
```

其他边界：

- 大小上限、并发和取消由确定性测试验证；未在真实大文件、慢网络或长时间多用户负载下压测。
- 临时文件转磁盘及每请求大小/并发上限是保护措施，不代表生产级资源配额或身份权限系统。
- ZIP 字节确定性以同一存档和当前 Python/压缩库版本为条件；未来版本升级可改变压缩字节，内部 JSON/CSV 内容与 manifest 仍可验证。
- 运行中的后台正常保存会产生新源快照；两次导出并非强制固定到第一次的版本。每份导出自身保持一致并携带 source saved_at/帧边界。
- 旧轨迹缺失不能恢复，原停靠高度为模拟高度，不能据此声称真实飞行执行或安全认证。
- 未重新执行完整三维回放、底图断网、多浏览器及全部缩放矩阵；相关代码未修改，原测试随回归通过，不冒充本轮完整浏览器复验。

阶段 2.3.3 的可靠历史数据导出范围已完成，阶段 2.4 尚未开展。
