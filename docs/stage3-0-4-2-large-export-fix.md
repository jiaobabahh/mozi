# 阶段 3.0.4.2：大型历史实验导出容量限制修复

日期：2026-10-26。结论：此前失败的 16 机／120 单历史仿真存档已经完整导出，隔离普通 Chrome 下载、内容校验、取消清理和完整回归均通过。保留明确的输入、输出、并发和时间限制，不提供无限容量导出。

证据根目录：`logs/stage3-0-4-2-20261026-01/`。

## 1. 修改前诊断

检查了阶段 3.0.3、3.0.4、3.0.4.1 报告、当前导出 API、存储读取、序列化、ZIP/CSV、前端 Blob 下载及测试。修改前冻结实际工作树到 `baseline-source/`，没有用 Git HEAD 替代当前源码。

原调用链：

`GET /api/delivery/history/{run_id}/export → build_export → history_export_data → 全量 record/frames 解析 → export_document → JSON/ZIP 文件 → HistoryExportResponse → 前端 fetch/Blob → Chrome 下载`

从既有存档只读取得的实际规模：

| 存档 | record 字节 | summary 字节 | 帧数 | 帧字节合计 | 最大单帧字节 | 源总字节 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 机／20 单 | 505,794 | 801 | 564 | 1,499,440 | 5,428 | 2,006,035 |
| 10 机／60 单 | 3,853,009 | 790 | 911 | 4,128,844 | 8,132 | 7,982,643 |
| 16 机／120 单 | 17,682,174 | 807 | 1,404 | 9,435,391 | 10,063 | 27,118,372 |

证据：`diagnosis.json`。这些是原始历史**仿真**存档，不是真实飞行记录。

### 触发点与原有机制

- 最先触发的是后端 **16 MiB 源数据上限**。SQL 在取正文之前检查 record+summary+frames 字节合计，120 单输入超过上限，返回 413；不是请求体或浏览器限制。
- 原后端还有 **32 MiB 输出／ZIP 未压缩成员合计上限**。本次完整 ZIP 解压后共 67,880,579 字节，因此只放开源上限仍不足以完成 ZIP。
- 原路径 `SELECT ... fetchall()` 保存全部帧字符串，再解析为全部帧对象；export_document 再投影成另一份完整帧列表。运行 record 也作为一行完整 JSON 解码。响应分块不能消除这部分内存。
- 原 JSON 已使用 iterencode；原 ZIP 已按成员写入、CSV 已逐行写入。没有把它们误判为“一次构建完整字符串”。原 SpooledTemporaryFile 在 2 MiB 后会转磁盘，但小块 write/tell 调用很多，整个源对象仍留在内存。
- 原前端为 32 MiB Blob、60 秒超时、同源 GET，无 Base64 转换。没有发现额外的 Vite 响应大小限制；本轮测得 JSON 约 24.93 MiB、ZIP 约 2.93 MiB，现有前端边界足够。
- 原响应 finally 和生成器已经关闭传输文件，但同步构建期间无法感知前端取消。本次补上构建阶段的协作取消和关闭错误时的并发槽释放。

旧版默认大文件拒绝结果及实际耗时保留在每个 before worker 的 `baseline_default_result`、`baseline_default_wall_seconds`。没有用“文件大”推断浏览器故障。

## 2. 实际修改文件

| 文件 | 修改原因 |
| --- | --- |
| `backend/history_export_source.py`（新增） | 独立只读连接、稳定读事务、逐帧重复迭代、输入限制及 SQLite 进度检查 |
| `backend/delivery_store.py` | 仅增加 history_export_source 入口；保留原 materializing 方法供兼容及参考验证 |
| `backend/experiment_export.py` | 惰性帧投影、约 64 KiB 编码聚合、受限磁盘临时文件、资源限制、取消／截止时间和可靠关闭 |
| `backend/delivery_api.py` | 异步协调构建线程，检测断开、等待线程清理；I/O／SQLite 错误返回不泄露路径的 503 提示 |
| `frontend/src/components/ExperimentExport.tsx` | 增加“取消导出”与取消状态，防止旧请求 finally 清空新请求状态 |
| `backend/tests/test_large_experiment_export.py`（新增） | 15 项大源数据、只读快照、资源与取消回归 |
| `backend/tests/test_experiment_export.py` | 直接调用 API 的并发测试适配 async；原并发及释放断言保留 |
| `frontend/tests/experimentExport.test.mjs` | 新增读取 body 期间取消及随后重试测试 |
| `experiments/large_export_benchmark.py`（新增） | 冻结前后源码、同一输入的隔离生成测量 |
| `experiments/verify_large_export.py`（新增） | 全文件、全部 CSV、冻结协议、原库与源码一致性复核 |

`frontend/src/services/experimentExport.ts` 的 32 MiB／60 秒、字段校验、Blob 与 object URL 清理未修改。没有引入新依赖、迁移、表或导出 schema 版本。

已核验 delivery_runtime、delivery_recording、city_delivery、delivery_policy 与基线字节相同；store 的 save、_save_locked AST 相同。没有改动已验收的快照性能优化或三种策略语义。

## 3. 新的生成和一致性机制

### 读取

只在主 store 锁内取得数据库路径，随后用 `mode=ro`、`query_only=ON` 的独立连接建立 BEGIN 读快照。先检查字节数、帧数和最大单帧，再读取有上限的单行 record/summary；帧用游标逐条读取，不使用全量 fetchall。

JSON、轨迹 CSV 等需要不同遍历时，对同一事务内的原始帧重新 SELECT，而不是保留多个完整列表。并发写入不会使一个导出混合不同时间的保存状态；测试验证读事务建立后写者删除帧，当前导出仍看到原快照。主 store 锁不会覆盖完整生成过程。

旧 schema 的单行 record 仍需完整 json.loads。本轮没有声称达到与记录体积完全无关的恒定内存；将其明确限制为 32 MiB，并将单帧限制为 2 MiB。总轨迹内存不再随着全部帧对象一起增长，但峰值仍受 record 的 Python 对象展开影响。

### JSON

保留现有字段白名单、类型、顺序、单位、结束原因、缺口及恢复语义。内部惰性帧序列只交给 Python JSONEncoder.iterencode；它不是供外部任意 json.dumps 使用的通用容器。对外仍是一个完整、合法的 JSON 文档。

编码结果聚合到约 64 KiB 再写入磁盘，减少小块 Python 文件 write/tell 调用。单个 JSON 字符串仍可能超过 64 KiB，受单条输入大小限制，不能把 64 KiB 宣称为整个过程的硬内存峰值。

生成完毕并计算 SHA-256 后才创建下载响应，构建失败不会返回已截断的 JSON 附件。

### ZIP／CSV

沿用标准库 zipfile、固定成员时间、权限、字段说明、manifest 和原 CSV 生成器。CSV 根据当前协议动态组合，不硬编码数量；本次 rolling+recovery 存档有 9 个 CSV、JSON、FIELDS.md 和 manifest，共 12 个成员。

每个成员直接写入磁盘 ZIP，CSV 逐行写，JSON 使用相同的增量编码。所有成员关闭、中央目录完成并计算文件哈希后才开始响应。JSON 和 ZIP 内 JSON 保持字节相同，manifest 校验成员未压缩字节数和 SHA-256，CSV 列顺序、UTF-8 BOM、公式保护均保留。

### 资源上限

| 资源 | 当前限制 |
| --- | --- |
| record+summary | 32 MiB，仍为兼容旧单行 JSON 的完整解析上限 |
| 单帧源 JSON | 2 MiB |
| 源记录及全部帧合计 | 128 MiB |
| JSON 输出／ZIP 未压缩成员合计 | 128 MiB |
| 单个临时磁盘文件逻辑大小 | 128 MiB，含 ZIP 中央目录写入检查 |
| 帧数／轨迹行数 | 20,000／100,000，维持原值 |
| 同进程构建或下载并发 | 2，维持原值；合计临时文件逻辑容量最多约 256 MiB |
| 构建截止时间 | 120 秒，按协作检查执行 |
| 长读事务 WAL 增长 | 相对初值增长超过 64 MiB 时，通过 SQLite 进度检查中止 |
| 前端 Blob／请求时间 | 32 MiB／60 秒，维持原值 |

这不是简单把所有限制删除。源、单条、输出、帧数、行数、磁盘、并发和时间分别受控。WAL 和截止时间检查是协作式，不能当作硬磁盘配额或强制线程中断；单条 JSON 解码期间的取消也需要等到下一检查点。

## 4. 临时文件、取消和异常

使用标准库 TemporaryFile 安全创建不可预测名称；Windows 为 OS 删除关闭句柄语义，POSIX 通常创建后立即 unlink。run ID 不参与临时路径生成。没有共享导出缓存目录，也没有启动时 glob 删除全局 TEMP 的逻辑。

- 构建异常：关闭私有读连接、回滚只读事务、关闭文件并释放并发槽。
- 关闭时 I/O 异常：槽释放放在 finally 中，重复 close 不重复释放。
- 构建中取消：API 检查 Request.is_disconnected 并设置线程 Event；SQLite 扫描、帧读取、文件写入及哈希阶段检查取消。asyncio 任务取消也会等待并回收线程返回的文件，避免完成／取消竞态留下孤儿文件。
- 响应中断：沿用 HistoryExportResponse.__call__ finally 和 chunks finally，文件读取结束或客户端断开后关闭；不会在浏览器仍读取响应时提前删除。
- 前端取消：立即 abort 请求并清除保存提示，显示“导出已取消，未发起文件下载”。组件卸载继续 abort。已交给 Chrome 的 Blob 下载由浏览器管理，页面仅显示“已发起”，不冒称已保存完成。
- 进程退出：自动化测试强杀本轮独立子进程后，命名临时文件不存在；不会误删其他任务文件。真实断电／操作系统崩溃后的 TEMP 恢复未验证，不提供跨操作系统故障的绝对清理承诺；应用不盲扫全局 TEMP。

普通完成、显式取消、组件卸载、响应第一块后断开、模拟磁盘满、坏 JSON、限额失败、关闭 I/O 错误均验证了清理和槽释放。真实把磁盘写满没有执行，磁盘错误是受控注入。

主动客户端断开在当前 Starlette/Uvicorn 日志中会记录 ClientDisconnect 栈；这是验收主动取消触发的诊断噪声。浏览器没有未捕获异常，文件与槽已释放；本轮保留日志，未隐藏它或声称消除了全部服务日志。

## 5. 隔离环境与数据来源

首先核对已有 5176→8003，指纹为 `4af900d11451b827f35cba0b1192e14c40b6f3c97a3c96168284c1ba365fe729`。本轮未重启这组既有环境，也未操作 8001／8002。

新增独立验收：**http://127.0.0.1:5177/ → 8004**，只在本轮临时 Vite 配置中指定代理；新后端只在自己的进程中设置测试数据库和关闭 PX4。没有写入正式环境文件或更改原代理。

新前后端及当前源码指纹一致：

`bb2076c817061ce00a5a10426fcce2858c5e2f0883e8011eeb99e67637d7188a`

证据：`diagnosis.json`、`builds.json`、`backend-start.json`、`source-before.json`、`final-after-source-manifest.json`。最初服务刚启动时的健康请求曾早于监听就绪，稍后检查成功；没有策略拒绝、端口接管或绕过。

使用只读连接读取旧归档，再复制到本轮 `fixtures.sqlite3`／`browser.sqlite3`。原始运行 ID 不改变，不在原库执行故障或破坏测试：

- 普通规模：`fe06a5f0dde74371af046c9558605f8f`，5 机／20 单，含原有故障恢复。
- 大型：`b8a8ff4df6c44db2ad6edd489efdf6d4`，16 机／120 单，含原有未取货恢复和携货失败。
- `legacy-partial-export`／`legacy-missing-export`：从小归档副本构造的**合成旧协议兼容测试**，明确保留缺口／无轨迹，不冒充用户原始历史实验。

## 6. 实际文件与内容结果

普通有窗口 Chrome（headed=true）的私有会话完成 8 次原生下载，8 个 completed 事件及实际文件保存于 `browser-downloads/`。不是用 urllib 落盘替代浏览器下载，也没有将文件转为 Base64。

| 情况 | JSON 字节 | ZIP 字节 | 帧数 | 轨迹行 | 事件数 | 任务尝试 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 20 单原始仿真归档 | 1,796,722 | 167,598 | 564 | 2,820 | 579 | 21 |
| 120 单原始仿真归档 | 26,142,964 | 3,067,286 | 1,404 | 22,464 | 11,721 | 121 |
| 合成部分轨迹旧记录 | 994,822 | 107,803 | 261 | 1,305 | 579 | 21 |
| 合成无轨迹旧记录 | 339,513 | 63,543 | 0 | 0 | 579 | 21 |

大型 JSON SHA-256：`213b29c454f7677e383b0ac6959835633828f8977e10f95527bec70e2452f4ed`。

大型 ZIP SHA-256：`de166f874dda7e813458185ef86d58d9e9502259611b16bad6ed3ed438f8ac85`。

大型结果保留 120 个唯一订单、119 送达、1 最终失败、1 恢复后送达、121 次尝试，没有重复统计成功。所有检查点、坐标、电量、阶段、关联订单、故障及恢复事件与存档一致，包含失败原尝试和新执行机。

核验方法：

1. 用冻结的修复前 export_document 作为协议参考，对原始存档投影，与新下载 JSON 逐项比较。
2. ZIP 解压检查通过，内含 JSON 与独立 JSON 字节相同。
3. 根据 ZIP manifest 遍历所有成员并复核字节数／哈希；所有 CSV 正常解析，每个单元格与冻结旧版 csv_rows 结果比较，含完整任务 job 和 decision JSON。
4. 无轨迹旧记录保持 checkpoints=[]、trajectory_status=missing、未知 end_reason=null；部分轨迹保持 has_earlier_gap，不补算或制造轨迹。
5. 前后实验的正常输出完全相同；17 对测量结果的 JSON/ZIP 哈希相等。

证据：`file-content-proof.json`、`paired-proof.json`、`latency-paired-proof.json`、`download-events.json`、`browser-result.json`、`verification.json`。

浏览器检查还覆盖取消按钮、切换实验导致卸载和响应第一块后 abort，最后活动导出文件为 0、命名临时文件全部不存在。补拍取消状态时 CLI 点击曾遇到界面切换时序超时，改为在页面内按真实按钮事件及时点击并确认取消文字；未修改组件状态或生成结果。记录见 `capture_cancel.py`、`cancel-screen-proof.json`。

截图：[大型下载](../logs/stage3-0-4-2-20261026-01/large-export.png)、[取消提示](../logs/stage3-0-4-2-20261026-01/cancel-export.png)、[无轨迹旧记录](../logs/stage3-0-4-2-20261026-01/missing-export.png)。

## 7. 前后测量

### 方法与可比性

同一机器、Python 3.11.9、同一份冻结归档和格式，每种前后版本两个技术重复；串行交错执行 before→after、after→before。主耗时不启用 SQL／编码／文件探针或 tracemalloc。源码来自 `baseline-source/` 与 `final-after-source/`，每次独立进程和数据库副本，不重跑调度算法。

机器为 AMD Ryzen 7 7840H（8 核／16 线程），物理内存 16,312,553,472 字节；CIM 报告 Windows 11 家庭版、build 26200，记录见 `test-machine.json`。未固定 CPU 频率、亲和性或排除系统后台进程，结论限于本机及本次样本，不作为跨机器性能承诺。

**旧版默认在约 0.02 秒的源预检查后拒绝 120 单，不能与成功生成的耗时计算“加速倍数”。** 为研究生成开销，测量脚本另在旧版进程内临时把源和输出阈值设为 128 MiB，保留原读取／生成逻辑。下表的“旧生成诊断”就是这条受控参考路径，不代表旧版默认可以导出。

主测量 16 个 worker／8 对；组件诊断另 18 个 worker／9 对，其中 2 个是 tracemalloc 诊断。关闭异常释放的最终补强后重新测量了 after 版本；早期诊断、被替代的 12 次执行仍保留，没有混入最终统计。实际共执行 46 个生成 worker，正式统计使用其中 34 个。副本校验后删除了 46 个中间 copy.sqlite3 及其锁文件，释放约 1.83 GB；源副本、原始输出、结果和源码均保留用于复现。

### 无探针主测量

秒为真实墙钟秒，MiB 为进程生命周期 OS 峰值工作集的运行级均值；每格两个技术重复，不作独立随机样本推断。

| 规模／格式 | 旧生成诊断均值秒（范围） | 新版均值秒（范围） | CPU 秒旧→新 | OS 峰值 MiB 旧→新 | 临时磁盘峰值字节旧→新 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 20 单 JSON | 0.235271（0.233702–0.236841） | 0.171078（0.167971–0.174186） | 0.234375→0.171875 | 47.070→34.213 | 0→1,796,722 |
| 20 单 ZIP | 0.573569（0.568716–0.578422） | 0.259538（0.257148–0.261927） | 0.578125→0.257812 | 43.475→34.906 | 0→167,598 |
| 120 单 JSON | 6.206430（6.183685–6.229175） | 2.021077（2.017709–2.024445） | 6.195312→2.007812 | 178.598→116.938 | 26,142,964→26,142,964 |
| 120 单 ZIP | 8.009904（7.997556–8.022253） | 3.529357（3.517451–3.541262） | 8.000000→3.515625 | 178.598→116.943 | 3,067,286→3,067,286 |

小文件现在也直接写磁盘，这是降低内存和简化生命周期的代价，未隐藏这项磁盘开销增加。峰值不包含随后解析下载文件的验证过程；OS 峰值包括解释器导入和基线默认检查，不等同于纯导出增量内存，也不是整个三维平台的内存峰值。

临时磁盘峰值指临时文件生成过程中的最大逻辑长度，不是文件系统分配块、页面缓存或整机磁盘占用；后几项未单独测量。

### 组件与 Python 分配诊断

带探针的 120 单两次重复均值，单独列出，不与上表混算：

| 累计时间 | JSON 旧→新秒 | ZIP 旧→新秒 |
| --- | ---: | ---: |
| SQLite native execute/fetch | 0.062617→0.078023 | 0.051172→0.094976 |
| Python json.loads | 0.248218→0.294020 | 0.248375→0.391837 |
| JSON iterencode 包容时间 | 1.808524→1.861707 | 1.821715→1.863658 |

iterencode 在新版包含惰性帧查询／投影，组件时间有嵌套，不能相加，也不称为纯编码或物理磁盘时间。数据库读取、解码略增是重复游标遍历换取内存下降的代价。没有声称加速 JSONEncoder 本身；主要收益来自避免全帧列表物化和减少细碎文件方法调用。

独立一次 tracemalloc JSON 诊断：Python 分配峰值 **145,248,240→85,399,022 字节**。同次 OS 峰值为 337,584,128→202,661,888 字节，受追踪器开销影响，不能混入主表。带追踪耗时 49.449→21.959 秒也不当作正常服务延迟。

ZIP 总生成时间已在主表提供，包含查询、JSON、CSV、压缩和落盘；纯压缩器耗时未单独测量。纯 JSON 编码排除所有惰性回调的耗时也未独立测量，不能伪造。浏览器／渲染内存峰值未测量。

原始数据：`latency-index.json`、`latency-results.json`、`latency-measurements.csv`、`latency-summary.json`；组件和追踪为 `final-measurement-index.json`、`measurements.csv`、`raw-results.json`、`summary.json`。保留每次实际默认拒绝结果、源码路径、CPU、OS 峰值、输出大小、哈希和残留文件数。

## 8. 自动化与原数据保护

本轮实际执行：

| 检查 | 结果 |
| --- | --- |
| 初始现有导出／恢复相关测试 | 35 项通过 |
| 新增后端专项 | 15 项通过 |
| 前端导出服务相关 | 6 项通过（新增 1 项） |
| 后端完整 unittest | **364／364**，36.723 秒 |
| 前端完整测试 | **108／108**，19.260 秒，与后端回归并行，不作为性能数据 |
| 前端 build／TypeScript | 通过 |
| 前端 lint | 退出码 0，原有 ScenarioWorkbench.tsx:77/145 两条警告，无新增警告 |
| 无探针与组件配对 | 34 次正式测量、17 对文件字节一致 |
| 普通 Chrome 实际下载 | 8 个核心验收文件 completed，全部解析／校验通过 |
| 取消／中断／异常清理 | 活动临时文件 0，残留打开临时文件 0 |

专项覆盖超旧源上限、JSON/ZIP/CSV、恢复尝试、缺口、输入／输出上限、同一读快照、构建取消、ASGI 取消、磁盘异常、关闭异常、响应中断、进程强杀清理、重复导出、协议及只读性。现有并发测试保留“两份未结束下载占满名额，第三份 429，关闭后可再导出”的断言。

106 个既有数据库的表集合、行数与内容摘要前后一致；5 个原有环境／代理文件的哈希一致。只读副本上的下载和验证也不改变其内容。未把 SQLite 页布局、文件时间戳或共享锁元数据等同于逻辑内容。

原库／环境证明为 `protected-before.json`、`protected-after.json`、`environment-before.json`；浏览器副本为 `browser-db-before.json`。源码和优化函数未改变的证明由 verify_large_export 同时执行。没有清空或覆盖已有历史记录。

## 9. 复现与当前入口

当前新验收环境：**http://127.0.0.1:5177/**，后端 8004。已有 5176→8003 保留原进程，尚未加载本轮导出改动；不要把它当成本轮新代码验收入口。新配置／启动器位于证据目录的 `vite.isolated.config.mts`、`run_backend.py`。若端口已占用则禁止重复启动或接管。

```powershell
Set-Location E:\mozi
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING = 'utf-8'
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
backend\.venv\Scripts\python.exe -m experiments.verify_large_export --output logs/stage3-0-4-2-20261026-01
```

从当前源码对保留的独立数据重测（使用不存在的新输出目录）：

```powershell
backend\.venv\Scripts\python.exe -m experiments.large_export_benchmark `
  --db logs/stage3-0-4-2-20261026-01/fixtures.sqlite3 `
  --run-id b8a8ff4df6c44db2ad6edd489efdf6d4 --format json --variant after --clean `
  --output logs/stage3-0-4-2-reproduce-01
```

对比旧版需在 baseline-source 作为 cwd/PYTHONPATH 的独立进程中调用同一脚本；旧阈值只由脚本临时 patch，不修改磁盘源码。`--clean` 禁用组件探针，`--trace` 是单独内存诊断。验证工具核对实际载入模块路径，不能把新版贴成 before。脚本自己的新输出目录拒绝覆盖。

正常与旧数据 UI 操作：选择城市进入工作台→历史实验存档→按上述完整 ID 选详情→下载 JSON／CSV 数据包。不要为导出再次启动仿真。

## 10. 清理与结论

本轮独立 Chrome 会话已经关闭，私有 profile 自动删除。所有服务器临时导出文件在正常、取消、异常后均关闭；进程测试只终止自己创建的子进程，没有操作旧服务。46 个测量数据库中间副本已按已核对的绝对路径清理，保留输入副本、源码、输出与报告，见 `temporary-copy-cleanup-plan.json`、`temporary-copy-cleanup.json`、`cleanup.json`、`resources-final.json`。

5177／8004 暂保留用于用户查看；原有 5173／5175／5176／8001／8002／8003 状态不由本轮接管。没有被执行策略阻止的动作，没有绕过策略。

- **已解决：** 本次原始 120 单存档因源 16 MiB、ZIP 未压缩 32 MiB 阈值而失败的问题；全帧多列表物化；构建取消盲区；关闭异常时并发槽可能不释放。
- **已验证：** 真实历史副本的完整 JSON/ZIP/全部 CSV、故障恢复与轨迹、旧数据缺口、Chrome 文件落盘、取消与清理、只读性、前后输出一致及完整回归。
- **仍受限制：** 32 MiB 单行 record、2 MiB 单帧、128 MiB 源和输出、20,000 帧、100,000 轨迹行、两个并发；前端仍最多 32 MiB Blob／60 秒。超过边界明确拒绝，不截断。更大文件需要单独设计原生文件流下载或归档拆分。
- **未验证：** 实际磁盘满、真实断电／OS 崩溃、长期并发、跨进程全局配额、浏览器内存峰值及大于本轮数据的所有规模。临时文件空间上限不包括数据库/WAL，本轮 WAL 增长检查不等同于 OS 硬配额。
- **兼容边界：** 旧单行 JSON record 仍完整解析，内存没有降至固定 64 KiB；其他历史列表／详情路径的全量 record 读取本轮未优化。没有将导出峰值下降冒称整个仿真系统内存峰值下降。

本轮没有修改配送算法、快照采样或持久化保证，没有开发 AI Agent、空间冲突检测或无关 UI。
