# 阶段 3.0.4.1：仿真快照与持久化性能优化

**最新结论（2026-10-26）：工程问题修复 01 已通过独立 5176→8003 浏览器验收，阶段 3.0.4.1 在本报告限定范围内完成。** 原 8002 保持旧进程，不再作为优化版本验收环境。此前的“浏览器未验证”是 2026-10-25 的历史状态，最新证据、边界和启动命令见文末“隔离环境最终验收”。大存档导出限制及内存峰值未改善等既有边界仍保留。

## 修改前审计与基线

本轮首先冻结现有工作树的 backend、algorithms、实验脚本与依赖清单到 `experiments/performance_optimization_results/stage3-0-4-1-20261025-01/source/baseline/`，不以 Git HEAD 代替当前真实源码。记录六个已有业务/研究库及上一阶段 49 个压力库的逻辑内容摘要，环境文件只记录哈希，不复制或输出密钥。

上一阶段 `measurements.csv`、`matrix.csv`、`raw-results.json` 与完整报告确认：正常 10 机／120 单耗时 69.796 秒，capture 1890 次累计 37.010 秒、快照 1952 次累计 32.239 秒、保存 62 次累计 29.892 秒，其中 to_record 累计 15.671 秒。计时存在嵌套，不可相加。

cProfile 的受限诊断样本有 deepcopy 26071954 次（包含递归），累计 103.005 秒；`_snapshot_current` 1169 次累计 75.487 秒、`to_record` 56 次累计 26.294 秒、json.dumps 2166 次累计 8.103 秒，而 SQLite 事务退出 56 次累计 0.738 秒。诊断包含分析器开销，只用于定位热点，不作为生产速度。

调用边界：

1. `sync → rolling.advance` 推进状态、释放订单、调度与故障恢复；本轮不修改。
2. `DeliveryRecording.capture → _snapshot_current(False)` 为每 5 秒和关键点构造完整界面快照，再仅摘取少量订单状态、机队、指标和 dispatch。被丢弃的候选、最近 200 条事件、输入和站点投影仍已深复制，属于可消除工作。
3. `DeliveryStore.save → to_record` 深复制全部运行、事件、恢复尝试与待写帧；编码后不再保留复制对象。公开 to_record 仍必须保持隔离，存储路径可以在运行锁保护下直接编码只用于该次提交的内部视图。
4. JSON 编码、SQLite 语句与 FULL/WAL 事务独立观察；不能把整个 save 包容耗时称为纯磁盘 I/O。
5. 导出 GET 在读取正文前按数据库 UTF-8 源字节数检查，超过 16 MiB 直接拒绝。不是请求体超限、浏览器主动取消或实际测得的 OOM。输出另有 32 MiB、帧数和轨迹点数限制；前端另有 32 MiB 与 60 秒限制。

最小方案：共享快照计算规则，为 recorder 增加私有的轻量字段投影；维持历史字段、签名、顺序、5 秒采样和关键点。存储在运行锁内编码内部视图，不降低写入频率、FULL 提交、原子事务、失败重试或幂等保证。公开快照和 to_record 保持深隔离。

配对场景使用当前合法协议的 5 机／20 单、10 机／60 单、16 机／120 单，固定 shortest、动态释放和未取货/携货故障，冻结完全相同输入，交错运行 baseline/optimized。后两项是补测组合，不能冒称上一阶段已经测过。

## 实际修改

生产代码只修改以下三个文件，源码差异由 `source-diff.json` 核验，其他冻结的算法、运行推进及导出模块均相同。

| 文件 | 修改及目的 |
| --- | --- |
| `backend/delivery_recording.py` | 集中已有历史订单字段清单；capture 使用自有的轻量投影，避免再复制已经隔离的 cargo/attempts；新增只供存储同步编码的私有 checkpoint 视图。公开 checkpoint 仍深复制。 |
| `backend/delivery_runtime.py` | `_snapshot_current(..., for_recording=True)` 复用原来的状态、位置、货物和阶段计算，仅省去历史帧不会保存的候选、解释、事件尾部、输入、站点及计划构建；保留取货坐标等计算依赖。共享 `_record_payload` 字段生成，公开 `to_record` 保持深复制，私有 `_record_for_storage` 仅在运行锁内借用嵌套数据。 |
| `backend/delivery_store.py` | save 持有 run 锁至编码、事务提交及确认完成；在数据库事务前编码借用视图、summary、待写帧和幂等参数，复用一次 archive_snapshot 的指标。提交成功后才更新 saved_at 和清空 pending。 |

新增验证与交付文件：

- `backend/tests/test_snapshot_optimization.py`：12 项有状态隔离、故障、事务和计量回归测试。
- `experiments/snapshot_optimization.py`：冻结源码的串行配对实验、组件计时、cProfile 与原始内容比较。
- `experiments/verify_snapshot_optimization.py`：重新读取源码、38 个新库、历史帧和 55 个保护库进行只读核验。
- `experiments/verify_snapshot_http.py`：独立临时数据库上的真实 HTTP / ASGI 生命周期集成验收，不控制现有服务。
- 本报告与 [大型历史导出独立设计](stage3-0-4-1-export-streaming-design.md)。

没有修改前端、调度策略、故障/恢复规则、数据库 schema、格式版本、地图配置、环境文件或 16 机上限。没有迁移或覆盖原库。

## 持久化、隔离和崩溃边界

### 快照所有权

轻量投影依然深复制需要保留的可变订单字段，机队位置、货物、任务尝试及指标属于该次投影。capture 保存的是这些自有对象；运行更新与公开 snapshot/checkpoint/record 的调用方无法反向修改历史帧。省去的是不保存的界面字段和自有对象的重复复制，并非把运行中的可变列表直接放进历史。

私有存储视图只借用运行数据用于同步 JSON 编码，不对外暴露。锁顺序保持 `run.lock → store.lock`，run 锁覆盖编码与提交，避免编码期间源对象变更。公开 `to_record()` 仍用于 API 回滚等场景，隔离语义不变；本轮没有把所有深复制一概删除。

### 提交与恢复

- 未批量延迟提交，也未降低保存次数。原有 5 仿真秒采样、关键事件检查点、重复签名和超长记录自适应保留规则全部不变。本轮场景没有触发新的采样稀疏化。
- 仍使用 SQLite WAL、`synchronous=FULL`，run record、summary、帧和幂等 key 在同一事务提交。
- 序列化失败不进入写事务；SQL 失败回滚全部修改。两种失败都保留待写帧和上一次 saved_at，重试后按 run/seq 去重。
- 提交成功后才清空 pending。如果提交后进程在内存确认前退出，数据库已经保存对应 record、帧和 key；重启读取已提交状态，不依靠重算推断故障或恢复过程。
- 没有新增可延迟持久化的数据类别。生产后台原有循环在每轮等待约 2 墙钟秒后发起 checkpoint，API 操作也按现有规则保存；这个调度间隔不是“异常退出最多丢 2 秒”的硬保证，锁等待和执行时间可能更长。未提交进度的风险窗口仍为上次成功提交至异常退出，本轮未扩大窗口，已确认提交的恢复保证不变。

实验中的“每 60 仿真秒保存”仅为两组一致的离线测量协议，没有应用到生产后台。

## 测量协议与原始数据

证据根目录：

`experiments/performance_optimization_results/stage3-0-4-1-20261025-01/`

| 项目 | 实际设置 |
| --- | --- |
| 主实验 | 3 种规模 × 3 种子 × 2 次技术重复 × 前后版本 = 36 次，全部自然完成 |
| 独立种子 | 42、137、2026；相同种子的技术重复不计为新独立样本 |
| 诊断实验 | 10 机／60 单／种子 42，前后各 1 次 cProfile，共 2 次；不混入主实验速度 |
| 配对顺序 | 每个种子第一遍 baseline→optimized，第二遍 optimized→baseline，串行运行 |
| 场景 | 复用 3.0.4 的 recovery 冻结器，同一订单位置、重量、机队、释放计划和环境 |
| 策略与故障 | shortest；每批 5 单、间隔 30 仿真秒；D01 在 20 秒未取货故障，D02 在 100 秒携货故障；最大重派次数 2 |
| 时钟 | 可控时钟，每外层步 30 仿真秒；历史仍按 5 仿真秒及关键点采样 |
| 保存 | 初始、每 60 仿真秒、终态；两组完全相同 |
| 上限 | 14400 仿真秒、480 外层步、单次 180 墙钟秒协作检查、父进程最多 195 秒硬超时、整批 1800 秒 |
| 内存预算 | 768 MiB OS 峰值工作集的步间检查，属于协作限制，不冒充内核硬配额 |

每次子进程使用自己的 SQLite；两个版本的运行状态不共享。`source/baseline` 和 `source/optimized` 来自真实工作树，记录逐文件 SHA-256；差异恰好是上述三个生产文件。两组使用完全相同的冻结测量脚本，`common_harness_sha256` 为 `8cbb99c9ee62c73b39d2e104774a1a78682109cc6765f2504872eff9577b86cd`。

机器为 AMD Ryzen 7 7840H、8 核／16 逻辑处理器，物理内存 16,312,553,472 字节，操作系统报告 Windows 10 build 26200，Python 3.11.9、Node 24.16.0、npm 11.13.0。使用同一 Python 虚拟环境和机器，测量时不并行跑构建或测试。未锁 CPU 频率、亲和性或禁止系统后台进程，因此是本机配对诊断，不是跨机器承诺。

主要证据：

- `run-index.json`：38 次实际执行及独立目录索引。
- `measurements.csv`、`raw-results.json`：全部计时、内存、规模、指纹和运行级指标，包含退化数值。
- `summary.json`：不含 cProfile 的均值、极值、样本标准差与均值之比。
- `paired-checks.json`：19 对逐项比较证明。
- 每次目录的 `input.json`、`business.json`、`frames.jsonl`、`run.sqlite3`、`result.json`；可导出的记录另有 JSON/ZIP。
- 两个诊断目录的 `components.pstats`、`components.txt`：可重新查看函数调用和累计耗时。
- `verification.json`、`protected-before.json`、`protected-after.json`、源码清单、环境文件哈希。
- `analysis-and-verification-source/`：修正后的分析器、验证脚本及测试源文件副本和哈希。

### 计量口径

wall 和 CPU 的区间均为创建运行、注入计划、调度、推进、必要正确性审计及最终保存；不包含随后历史读取、导出和恢复验证。CPU 是进程 CPU 秒，wall 是 `perf_counter` 墙钟秒，二者都不是仿真时间。

JSON 计时仅在运行初始化至终态保存期间统计 `json.dumps`。SQLite 列为 native execute/executemany/事务退出累计耗时，排除 Python JSON 准备，但包含 SQL 计算和缓存等开销，不称为纯物理磁盘延迟。组件计时有嵌套，禁止直接相加。

OS 峰值工作集为进程生命周期峰值，包含导入/native 内存及尾部读取/导出校验，不是“仿真阶段独占内存”。主实验未启用 tracemalloc，Python heap 峰值为 N/A。深复制的单独累计时间仅在 cProfile 诊断中提供，未混算主实验。

存档大小为 record+summary+全部帧 UTF-8 逻辑字节数，不是含空闲页和 WAL 的 SQLite 物理文件大小。推进吞吐为外层步数/wall，不是送达订单数/秒。

## 优化前后结果

每格为 6 次实测（3 种子 × 2 技术重复）；标准差是这 6 次运行的描述统计，不作为 6 个独立场景推断显著性。

| 机队／订单 | 修改前均值秒 | 前最小—最大秒 | 前标准差秒 | 修改后均值秒 | 后最小—最大秒 | 后标准差秒 | 前后均值之比 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 5／20 | 2.635680 | 2.605230—2.697057 | 0.033010 | 0.977931 | 0.956778—0.996006 | 0.017578 | 2.695× |
| 10／60 | 17.218735 | 16.895340—17.442148 | 0.222597 | 5.808247 | 5.624419—6.173695 | 0.232078 | 2.965× |
| 16／120 | 69.375611 | 63.986877—73.621716 | 3.392542 | 27.760866 | 26.814842—28.388017 | 0.738028 | 2.499× |

其余同口径运行级均值如下，箭头表示修改前→后：

| 机队／订单 | CPU 秒 | OS 峰值工作集均值 MiB | JSON 累计秒 | SQLite native 累计秒 | 推进步／墙钟秒 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 5／20 | 2.606771→0.947917 | 68.798→69.236 | 0.321265→0.317754 | 0.114944→0.116003 | 26.941→72.622 |
| 10／60 | 16.591146→5.528646 | 123.861→123.110 | 2.407238→2.061564 | 1.008647→0.782888 | 4.705→13.964 |
| 16／120 | 66.546875→26.049479 | 299.321→299.739 | 9.469748→9.414073 | 4.229234→4.218187 | 1.329→3.316 |

OS 峰值在六次内的范围分别为：5／20 前 67.762—69.723、后 68.551—69.742 MiB；10／60 前 122.746—125.109、后 122.391—123.910 MiB；16／120 前 294.973—302.801、后 295.199—303.219 MiB。

**没有观察到明显内存峰值下降。** 5／20 的 SQLite 耗时略增，5／20 和 16／120 的内存均值略增，均保留在原始数据中。大场景 JSON 编码时间几乎没有改善；本次收益主要来自少构造和少复制，不能声称数据库或 JSON 编码本身加速了 2.5 倍。

| 机队／订单 | 前后每对相同的逻辑存档字节范围 |
| --- | ---: |
| 5／20 | 2,006,035—2,014,874 |
| 10／60 | 7,921,793—8,063,624 |
| 16／120 | 27,118,372—27,804,620 |

### 热点调用证据

10／60、种子 42 的配对 cProfile（两次均完整结束）：

| 函数／边界 | 修改前调用次数 | 修改后调用次数 | 前累计秒 | 后累计秒 |
| --- | ---: | ---: | ---: | ---: |
| copy.deepcopy，含递归 | 37,977,804 | 4,314,997 | 62.136538 | 6.335929 |
| copy.deepcopy，primitive calls | 778,285 | 416,705 | 同上 | 同上 |
| DeliveryRecording.capture | 1,127 | 1,127 | 50.977870 | 9.309644 |
| _snapshot_current | 1,169 | 1,169 | 48.253410 | 9.563144 |
| 存储 record 构建：原 to_record／新私有 _record_for_storage | 42 | 42 | 14.618448 | 0.004758 |
| json.dumps | 2,122 | 2,122 | 2.735762 | 2.448696 |

调用次数不减少的 capture、snapshot 和 dumps 说明没有以省略采样或提交获得速度。存储新边界是私有借用构建，不代表公开 to_record 不再深复制。诊断 wall 为 72.863349→15.200868 秒，受 cProfile 开销影响，不用这个比值作为对外加速结论。

## 业务一致性、回放与旧记录

38 次均 COMPLETED；18 对主实验加 1 对诊断实验全部匹配。验证重新打开 38 个独立数据库，逐帧检查 **36,674 帧** 的 seq、仿真 time、无人机经纬度/高度、电量、阶段、订单变化、货物和尝试记录；末帧时间与实际自然结束时间一致。

每对比较包括输入指纹、订单最终结果、全部业务指标、事件完整序列、故障、恢复、任务尝试、检查点和全部历史帧。相同配置的技术重复及额外诊断执行也具有相同业务指纹和帧摘要。历史读取、终态再次推进与导出前后均核对不变性。新测试覆盖 reserved/rolling 录制路径，以及三种策略的轻量/完整投影等价性。

身份与真实 UTC 时间在不同实验间本来就不同，比较仅规范化该次精确 run UUID 和已知真实 UTC 字符串，不规范化仿真数值时间、订单 ID、故障 ID、坐标或状态。最初报告聚合因遗漏 `*_utc` 规范化而中止，38 次测量本身已经完成；修正的是分析器与相应测试，重新解析原始 JSON 验证，没有修改冻结测量脚本、原始文件或运行结果。原 `result.json` 内旧 JSON semantic hash 可能包含真实日期，因此最终证明使用重新解析的 `paired-checks.json`；CSV 原比较已处理 UTC 列。分析器另在 `analysis-source.json` 留存哈希。

格式仍为原 schema_version/recording version，未迁移。保护的六个业务/研究库与上一阶段 49 个压力库（共 **55 个**）的表集合、内容摘要和记录数前后一致，环境文件哈希一致；核验使用只读连接。这里没有单独对建表 SQL 或页布局做哈希，不能把 SQLite 文件元信息或页布局相同作为内容不变性的替代。

前端回放消费的帧字段、序号、断点和事件未变，已有历史回放测试通过。本轮没有在加载优化源码的 5175→8002 浏览器中再次实测 Cesium，因此不声称已补做三维视觉验收；精确帧一致性和自动化覆盖是本轮已取得的兼容证据。

## 导出限制：定位明确，容量问题未解决

26 次较小存档的 JSON 和 ZIP 均实际生成并解析；ZIP 内 experiment.json 与相应 JSON 相同，全部 CSV 行按原语义和单位比较，包含 recovery_attempts、故障、事件、轨迹和输入。比较排除真实 UTC/运行 UUID 差异，不排除业务差异。

12 次 16／120 存档的 JSON/ZIP 均按原边界返回 BOUNDED_LIMIT：其逻辑源数据约 25.86—26.52 MiB，超过服务端 **16 MiB 源数据上限**。未生成大文件，不声称这些 JSON/ZIP 导出成功；其数据库检查点和完整帧仍逐项匹配。

该限制发生在无请求体的 GET 的服务端预检查，不是请求大小、下载工具取消或已经观测到内存耗尽。原有 32 MiB 输出上限、20000 帧、100000 轨迹点、2 并发槽、前端 32 MiB Blob 与 60 秒超时均保留。

当前已有 2 MiB 临时文件转磁盘和 64 KiB 响应分块，下载中断后的文件/槽清理测试通过；但源 JSON 单行解析、fetchall 和 export_document 仍会完整材料化，不能称为有界源流式导出。本轮不简单放大上限。真正流式源读取需要单独兼容方案，详见 [设计与后续验收清单](stage3-0-4-1-export-streaming-design.md)。本轮未修改下载取消或清理代码。

## 实际 HTTP 验收与服务来源

隔离 HTTP 验收使用本地优化源码 `4af900d11451b827f35cba0b1192e14c40b6f3c97a3c96168284c1ba365fe729`，独立库位于证据目录的 `http-integration/integration.sqlite3`。实际临时端口为 **57961、57979**，只启动和停止脚本自己创建的服务。

| 检查 | 实际结果 |
| --- | --- |
| 五机六单，真实 POST 创建、故障输入及运行 | 通过；无新业务引擎或专用伪接口 |
| 暂停后时间、机队、订单、故障与指标冻结 | 通过 |
| 关闭并重新启动 ASGI lifespan 后从独立库恢复 | 通过；同一 Python 进程中的两次完整 lifespan，不冒充冷进程重启 |
| 恢复后的幂等创建与继续 | 通过；未创建重复运行 |
| 自然完成与时钟冻结 | 通过；5 送达、1 最终失败、1 恢复后送达、2 次尝试失败、0 拒单 |
| 历史帧 | 178 帧，范围 0—601 仿真秒，5 秒基础采样及关键点 |
| 真实 HTTP JSON/ZIP 落盘及内容 | 通过；ZIP 内 JSON 与单独 JSON 字节相等，9 个 CSV 可解析并绑定同一运行 ID |
| 只读历史与终态查询、导出不修改库 | 通过 |
| 加载新源码的可信 5175→8002 浏览器 | 未验证，原因如下 |

结果及文件在 `http-integration/result.json`、`export.json`、`export.zip`。这里是 urllib 的实际 HTTP 文件读取，不冒充浏览器下载、Cesium 帧率或三维视觉检查。完整后端回归另外覆盖独立子进程的冷启动/异常退出恢复。

原服务核验确认 Vite 5175 代理 8002；两处 `/api/build` 都仍返回原指纹 `50a80a2b61d4b5e2ab6f387ecba25a7b9a80d77c80dcf0bfeed01dbdb62176f2`，与当前优化源码不一致。原计划核对 PID、启动脚本和无活动工作后按原参数重启，但**自动审批检查拒绝该停止/重启动作，命令未执行，工具仅返回 “blocked by policy” 而未给出更细理由**。没有换用其他命令绕过，8002 保持运行；8001 未操作。`service-status.json` 保存最终只读核验结果。

因此本轮交付结论是：**离线性能优化、数据兼容和隔离 HTTP 验收通过；8002 加载新源码及其浏览器复验尚未完成。** 不能把现有 8002 或二维时间轴可见当作优化部署通过。手动按现有启动方式重新启动可信 8002 后，应先比较 `/api/build`，再做工作台的暂停/继续、恢复、回放及下载抽查。

## 自动化回归

| 命令 | 实际结果 |
| --- | --- |
| `backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v` | **349/349**，42.839 秒（原 337 + 本轮 12） |
| `npm --prefix frontend run build` | 通过，包括 TypeScript 编译 |
| `npm --prefix frontend run lint` | 退出码 0；原有 2 条 ScenarioWorkbench.tsx:77/145 set-state-in-effect 警告，无新增前端修改 |
| `npm --prefix frontend test` | **107/107**，约 1.617 秒 |
| `experiments.verify_snapshot_optimization` | 38 库、19 对、36,674 帧、55 保护库及环境文件核验通过 |
| `experiments.verify_snapshot_http` | 实际隔离 HTTP / lifespan / 故障恢复 / 文件语义通过 |

日志：`logs/stage3-0-4-1/backend-all.log`、`frontend-build.log`、`frontend-lint.log`、`frontend-test.log`、`regression.json`。完整测试覆盖旧格式、自然停钟、故障、任务恢复、动态订单互斥、回放协议、导出及进程重启。本轮新增测试还验证序列化失败、SQL 事务失败、重试、并发编码锁、历史对象不能被后续修改，以及比较器拒绝被改变的历史帧。

## 复现命令

以下环境变量仅设置当前验证进程的 import 路径，不改 `.env`。原证据目录禁止重跑覆盖；只读复核和重新生成派生统计可直接运行：

```powershell
Set-Location E:\mozi
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
backend\.venv\Scripts\python.exe -m experiments.snapshot_optimization --compare-only --output experiments/performance_optimization_results/stage3-0-4-1-20261025-01
backend\.venv\Scripts\python.exe -m experiments.verify_snapshot_optimization --output experiments/performance_optimization_results/stage3-0-4-1-20261025-01
```

从冻结源码重测一个固定输入，使用全新输出目录（第二次执行请改目录名）：

```powershell
$pairedRoot = 'E:\mozi\experiments\performance_optimization_results\stage3-0-4-1-20261025-01'
$pairedPython = 'E:\mozi\backend\.venv\Scripts\python.exe'
foreach ($pairedVariant in @('baseline', 'optimized')) {
    $pairedSource = "$pairedRoot\source\$pairedVariant"
    Push-Location $pairedSource
    try {
        $env:PYTHONPATH = "$pairedSource;$pairedSource\backend"
        & $pairedPython -m experiments.snapshot_optimization `
            --worker "$pairedRoot\u10-o60-s42-r0-baseline-input.json" `
            --output "E:\mozi\logs\stage3-0-4-1-reproduce-01\$pairedVariant"
    } finally { Pop-Location }
}
```

把 `--worker` 换成对应规模/种子的根目录 `*-input.json` 即可复测其他组合；增加 `--profile` 可生成 cProfile。正式比较至少交错跑两次，保留独立结果，不把一次耗时当稳定改进。完整 38 次输入、执行顺序和源码均已留存，不需要重新生成订单。

隔离 HTTP 复验同样需要不存在的新目录：

```powershell
Set-Location E:\mozi
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
backend\.venv\Scripts\python.exe -m experiments.verify_snapshot_http --output logs/stage3-0-4-1-http-reproduce-01
```

脚本仅在自己的进程中指定新数据库和关闭 PX4，不修改环境文件，也不停止 8002/8001。

## 剩余风险与后续建议

1. 120 单大档案导出仍受限，应独立实现有界源读取与前端大文件下载，不移除现有安全上限。
2. 存储体积和最终导出物化没有缩减，内存峰值未显著改善；大场景剩余约 9.4 秒 JSON 编码是下一步实测候选。
3. 所有新存储私有借用调用都必须保持运行锁；未来新增异步编码或把视图缓存到锁外会破坏当前保证，不能照搬使用。
4. 离线协议每 60 仿真秒保存，真实 API 轮询/背景保存频率不同；API 回滚仍有公开 to_record 深复制。这里的 2.499—2.965 倍是本机这三个离线场景的均值之比，不能外推 HTTP 并发或所有端点。
5. 未测长期内存增长、磁盘满、真实断电、20 机（仍不允许）及优化服务上的 Cesium 帧率；FULL/WAL 也不等于完成硬件掉电试验。
6. 8002 重启受工具自动审批阻止，优化代码尚未部署到当前可信浏览器链路；保留此未验证项，不冒称线上完整验收完成。

本轮没有启动 AI Agent、空间避碰或新阶段，也没有改动任何核心算法决策语义。

## 2026-10-26：工程问题修复 01——隔离环境最终验收

### 排查结论与安全方案

根因是长期运行的后端仍持有修改前导入的 Python 代码。磁盘中的三个优化文件已经更新，但旧进程不会因此自动换成新代码；先前 8002 重启被工具自动审批阻止，因此其运行时指纹一直落后。此次没有再尝试停止、重启或接管 8002，也未操作 8001。

实际检查的配置与硬编码边界如下：

- `frontend/vite.config.ts` 默认是 5173→8001，保持原样。
- 原 `logs/stage2-1/vite-verification.config.mts` 是 5175→8002，保持原样；本次检查时 5175 没有监听进程，不能声称它仍是在线可用入口。
- 前端配送、历史、回放和导出使用同源 `/api`，无需改业务代码。`api.ts` 的部分故障提示仍写默认 8001，这是提示文字，不决定实际请求目标，本轮未改动。
- `backend/delivery_api.py` 优先使用显式 path／进程级 `MOZI_DELIVERY_DB`，否则使用项目 `data/delivery.sqlite3`；支持独立库。
- 8002 的监听进程 PID 55944，父 PID 49280，来源为项目已有 `logs/stage2-2/run_isolated_backend.py`。该脚本设置项目根目录、独立库 `logs/stage2-2/verification.sqlite3` 及端口 8002。启动来源可核对，不把当前磁盘文件等同于该进程已加载的版本。
- 新环境只在新增临时配置中明确指定 5176／8003；后端仅在自己的进程内指定新库并关闭 PX4，未覆盖 `.env`。Vite 继承现有 Cesium 插件和环境加载，不复制或输出地图密钥。

实施前检查新端口无监听；如端口被占用则失败退出，不查杀占用者。新后端还先绑定自己的 socket 再启动 Uvicorn，避免意外回退到其他端口。所有新增文件和数据库位于：

`E:\mozi\logs\engineering-fix01-20261026-01\`

### 服务与源码来源

| 来源 | 本次观察到的进程／配置 | 运行时源码 SHA-256 | 结果 |
| --- | --- | --- | --- |
| 当前 E:\mozi | 修改前后 source 文件清单一致 | `4af900d11451b827f35cba0b1192e14c40b6f3c97a3c96168284c1ba365fe729` | 优化源码存在 |
| 旧 8002 | PID 55944，原启动器；未重启 | `50a80a2b61d4b5e2ab6f387ecba25a7b9a80d77c80dcf0bfeed01dbdb62176f2` | 与优化源码不同，保持原服务 |
| 新 8003 | Python 监听 PID 62140，父启动器 PID 63864，run_backend.py | `4af900d11451b827f35cba0b1192e14c40b6f3c97a3c96168284c1ba365fe729` | 通过 |
| 新 5176 /api/build | Vite PID 64452；独立 config 代理到 8003 | `4af900d11451b827f35cba0b1192e14c40b6f3c97a3c96168284c1ba365fe729` | 通过 |
| 原 5173 | PID 14928，与本轮前相同 | 不用于后端验收 | 未停止或改代理 |

进程号是本次记录，重启后应重新核对，不能拿旧 PID 直接执行清理。证据：`service-fingerprints.json`、`processes.json`、`backend-start.json`、`source-before.json`、`final-acceptance.json`。

新独立数据库是 `logs/engineering-fix01-20261026-01/acceptance.sqlite3`，从空库开始，仅包含本次两个场景及两个运行。没有从原库写回或覆盖历史。

### 本次文件清单

**生产代码修改：无。** 没有再次优化、重写故障恢复、修改算法或增加数据库迁移。

| 新增验收文件 | 用途 |
| --- | --- |
| `vite.isolated.config.mts` | 导入现有 Vite/Cesium 配置，只覆盖 frontend root、loopback host、5176 strictPort 和 8003 代理 |
| `run_backend.py` | 启动当前项目源码的独立 8003；指定自己的 SQLite；添加验收专用的函数调用计数，不改变原函数参数或返回值 |
| `browser_tools.py` | 私有 agent-browser 会话、固定输入创建、API／场景读取与证据脱敏 |
| `browser_live.py`、`browser_recovery.py` | 正常运行及同一场故障运行的 UI 控制、三维坐标、冻结和终态核验 |
| `browser_replay.py` | 两个历史实验的实际三维回放与数据库只读检查 |
| `observe_downloads.mjs` | 仅连接本轮私有 Chrome 的 CDP，设置本轮下载目录并监听完成事件；UI 仍由 agent-browser 点击 |
| `verify_files.py` | 检查 Chrome 落盘 JSON/ZIP、CSV 与 SQLite 原始存档的一致性 |
| `verify_final.py` | 原库／环境／代理／源码不变性、测试日志及最终证据汇总 |
| 本阶段文档 | 追加本次结论，不篡改上一次真实未验证的记录 |

此目录同时保留 stdout/stderr、源码和配置摘要、测试日志、固定输入、JSON 证据、截图和实际下载文件。计数器会增加少量文件写入开销，因此不拿此次交互耗时替代上一轮性能测量，也没有重跑已有 38 次性能实验。

### 两场真实运行

均使用原冻结场景构造器和 shortest／rolling，保留 5 仿真秒采样及关键检查点；不是用静态图或预设结果替代运行。

| 场景 | 运行 ID | 机队／订单 | 自然终止仿真秒 | 送达／最终失败／拒单 | 恢复后送达 |
| --- | --- | --- | ---: | --- | ---: |
| 正常 | `55262e10fbb247b3954843cb1e2cd367` | 3／6 | 601.6 | 6／0／0 | 0 |
| 故障恢复 | `b5d282e2d49f4721a524e3357771a7fb` | 5／6 | 601.0 | 5／1／0 | 1 |

故障场景：D01 在 20 仿真秒发生未取货故障，D02 在 100 秒发生携货故障。D01 的 O001 进入恢复等待，此时其他四架机忙碌，**没有强行立即派给忙碌飞机**。300.4 秒 D04 返站后接手 O001 的第 2 次尝试，原失败尝试完整保留。O002 已由 D02 携货，不合法重派被拒绝，最终失败。故障机经过有限应急下降后停用，未瞬间返站或恢复可用。

验收脚本最初误把 `reassigned_count` 放在 recovery 元信息中，并误以为故障时已有空闲机，断言停止在暂停态。核对真实 snapshot 后改用 metrics 并先验证 WAITING，再继续**同一运行**观察 D04 接手；未重造结果或修改产品。文件验证脚本另将错误的高度列名改为项目实际的 `altitude_m` 后完成逐行检查。这两处是验收脚本修正，不是故障引擎或导出缺陷。

### 浏览器验收表

浏览器为本轮专有命名会话 `mozi-fix01-d5b05bfd5681` 的真实 Headless Chrome 156，主视口 1440×1000。由 agent-browser 操作真实工作台，读取现有组件持有的真实 Cesium Viewer；没有写入实体位置、伪造 API 响应或重新运行算法推算历史。

| 验收项 | 状态 | 证据与实测范围 |
| --- | --- | --- |
| 当前源码与实际请求目标一致 | **通过** | 5176、8003、工作树指纹一致；浏览器记录没有指向 8001／8002 的请求 |
| 中国区域三维入口正常 | **通过** | scene.mode=3，相机约东经 104°、北纬 34.53°、高 4519.5 km；`china-entry.png`、`china-entry-scene.json` |
| 正常配送创建、三维无人机与航线 | **通过** | 固定场景经新代理 API 创建，使用历史入口进入实时控制；真实 UI 启动，三实体和 polylines 可见 |
| 无人机沿路线移动 | **通过** | 不同浏览器采样的实际 ECEF 位置改变；`normal-flying-before/after-scene.json`、`normal-flying.png` |
| 暂停冻结、继续移动 | **通过** | 正常与故障两场均由 UI 暂停/继续；时间、位置冻结后恢复，正常暂停点与 API 最大位置差约 1.14×10⁻⁹ m |
| 故障应急、恢复等待与安全重分配 | **通过** | 23.12 秒观察 D01 应急下降、高约 107.52 m；O001 无归属等待，之后 D04 接手；原货物归属和失败尝试保留 |
| 携货故障不得非法重派 | **通过** | O002 仅一次尝试并最终 FAILED，O001 成功仅计一次；导出与原存档逐项核对 |
| 自然停钟与位置冻结 | **通过** | 两场均 COMPLETED 后多次实测时间、指标、Cesium 位置不变 |
| 历史存档 | **通过** | 从历史列表分别选择两个实验，详情、指标、记录范围和订单一致 |
| 两场三维历史回放 | **通过** | scene.mode=3，分别 3／5 架实体；时间轴定位、4× 播放、暂停冻结及退出回放；历史图形与当前实时数据隔离 |
| 故障历史坐标与事件定位 | **通过** | 25 秒历史帧与三维实体 ECEF 最大误差约 1.04×10⁻⁹ m，D01 记录高度 100 m；点击 ORDER_REASSIGNED 事件定位 300.4 秒 |
| JSON／ZIP 浏览器下载 | **通过** | 真实 Chrome UI 四次下载，四个 completed 事件且文件存在，不以 HTTP 接口读取代替浏览器落盘 |
| 只读查询／回放／导出不改库 | **通过** | 每阶段对整个隔离库逐表内容摘要前后比较；直接检查 SQLite 原记录和帧 |
| 优化代码确实参与运行 | **通过** | 384 次 owned_recording_projection、384 次 borrowed_storage_record、384 次 store_save；原函数源路径均在 E:\mozi\backend，与已优化文件一致 |
| Console 与 Network 排查 | **通过，有记录边界** | 页面异常 0、Console error 0；已收到响应的 544 个 API 请求均 200，804 个天地图请求均 200；无持续性解码错误。详见下文 |

这里的无人机仍是已有三维定位点，不声称新增精细机模。没有用“二维底图可见”替代三维验收，证据分别包括 scene.mode、实际三维实体、polylines、位置变化、与数据一致性及截图。

截图入口：

- [正常三机飞行](../logs/engineering-fix01-20261026-01/normal-flying.png)
- [故障应急及恢复等待](../logs/engineering-fix01-20261026-01/recovery-waiting-emergency.png)
- [D04 接手后的运行](../logs/engineering-fix01-20261026-01/recovery-reassigned.png)
- [正常三维回放](../logs/engineering-fix01-20261026-01/normal-replay.png)
- [故障事件定位及历史轨迹](../logs/engineering-fix01-20261026-01/recovery-replay-reassignment-event.png)
- [中国三维入口](../logs/engineering-fix01-20261026-01/china-entry.png)

Network 明细已删除 URL 查询参数，不保存地图 Token 或完整 HAR。工具记录中另有 8 条请求缺少响应状态；结合 StrictMode／快速切换详情的清理代码，可能是 AbortController 取消，但未逐条取得底层取消事件，所以**不计为已通过响应，也不把它们伪报为 HTTP 失败**。两次有明确失败状态的是 `/favicon.ico` 404，在原 5173 同路径也复现 404，是既有图标缺失，本轮未顺带修改。没有完成请求的 API 4xx/5xx，也没有页面崩溃或业务验收失败。原始分类见 `network-summary.json`、`network-redacted.json`、`page-errors-final.json`、`console-final.json`。

### 实际下载及内容核验

所有文件实际位于：

`E:\mozi\logs\engineering-fix01-20261026-01\browser-downloads\`

| 文件 | 实际字节数 | 结果 |
| --- | ---: | --- |
| `mozi-experiment-55262e10fbb247b3954843cb1e2cd367.json` | 331,116 | 可解析，与正常运行存档绑定 |
| `mozi-experiment-55262e10fbb247b3954843cb1e2cd367.zip` | 41,743 | ZIP 完整，内含 JSON 与单独 JSON 字节相同 |
| `mozi-experiment-b5d282e2d49f4721a524e3357771a7fb.json` | 496,118 | 可解析，保留故障、恢复和全部任务尝试 |
| `mozi-experiment-b5d282e2d49f4721a524e3357771a7fb.zip` | 50,429 | ZIP 完整，内含 JSON 与单独 JSON 字节相同 |

两套各 9 个 CSV 正常解析，所有行绑定各自运行 ID。正常轨迹 498 行／事件 79 行／尝试 6 行；故障轨迹 910 行／事件 98 行／尝试 7 行。CSV 每行时间及经纬度/高度与 SQLite 对应 frame/无人机完全相同，尝试的执行机、状态和保存的完整 job 投影一致；JSON 中订单、故障、恢复、事件、机队、指标及检查点逐叶比较原始存档字段，不重新算算法。

Chrome 下载观察器只为本轮自己创建的浏览器设置专用目录，未连接用户浏览器或全局修改下载设置。`download-events.json` 保存四个 completed 事件，`download-content-proof.json` 保存文件路径、SHA-256、CSV 行数和原始数据一致性结果。

### 数据保护和本轮回归

启动前扫描工作区现有 `.sqlite3`／`.sqlite`／`.db`，对发现的 **105 个既有 SQLite 库**保存表集合、每表记录数和内容摘要。验收后全部一致，包括旧服务验收库、业务研究库、上一阶段压力库及优化配对档案。没有声称对建表 SQL、SQLite 页布局或文件元信息做字节级等同性验证，证明的是原存档内容不变。

4 个原有环境/代理文件的 SHA-256 前后相同，后端与算法完整源码清单前后相同。保留的原服务 PID 及 5173 代理未变；8001 未操作。新隔离库的历史查询、回放、终态查询、下载和离线内容核验各自也做了全库只读不变性比较。

| 本轮执行 | 实际结果 |
| --- | --- |
| 后端完整 unittest | **349／349**，31.393 秒 |
| 前端全部测试 | **107／107**，24.694 秒；与后端回归同时运行，不作为性能数据 |
| 前端 build／TypeScript | **通过** |
| 前端 lint | **通过**，保留原有 ScenarioWorkbench.tsx:77/145 两条警告 |
| 两场浏览器实时运行／历史三维回放 | **通过** |
| 实际 Chrome 文件下载／JSON、CSV、ZIP 校验 | **通过** |
| 105 旧库、环境和原代理不变性 | **通过** |
| 本轮需修复的生产代码缺陷 | **未发现**；新增隔离启动与验收工具即可完成 |

汇总为 `final-acceptance.json`；日志为本目录 `backend-all.log`、`frontend-build.log`、`frontend-lint.log`、`frontend-test.log`，退出码见 `backend-exit.json`、`frontend-exit.json`。上一轮性能改善数据继续使用原始 38 次测量，未重新筛选或更换结果。

### 新环境启动与验收命令

本轮新服务保持运行供查看：**http://127.0.0.1:5176/**，后台为 8003。若它们仍在监听，不要再次启动或结束占用者。只有确认端口空闲后，从项目根目录使用本轮临时配置启动：

```powershell
Set-Location E:\mozi
Start-Process -FilePath 'E:\mozi\backend\.venv\Scripts\python.exe' `
  -ArgumentList 'logs/engineering-fix01-20261026-01/run_backend.py' `
  -WorkingDirectory 'E:\mozi' -WindowStyle Hidden `
  -RedirectStandardOutput 'E:\mozi\logs\engineering-fix01-20261026-01/backend.stdout.log' `
  -RedirectStandardError 'E:\mozi\logs\engineering-fix01-20261026-01/backend.stderr.log'
Start-Process -FilePath (Get-Command node.exe).Source `
  -ArgumentList 'frontend/node_modules/vite/bin/vite.js --config logs/engineering-fix01-20261026-01/vite.isolated.config.mts' `
  -WorkingDirectory 'E:\mozi' -WindowStyle Hidden `
  -RedirectStandardOutput 'E:\mozi\logs\engineering-fix01-20261026-01/frontend.stdout.log' `
  -RedirectStandardError 'E:\mozi\logs\engineering-fix01-20261026-01/frontend.stderr.log'
Invoke-RestMethod http://127.0.0.1:8003/api/build | Select-Object runtime_source_sha256
Invoke-RestMethod http://127.0.0.1:5176/api/build | Select-Object runtime_source_sha256
```

这些命令复用本轮库，不会清空数据库。若重新启动应另外保存新日志以保留既有证据。若需要从空库重做验收，应创建新的输出目录、改变本轮启动器的独立库路径及请求标识，而不是删除原库或覆盖证据。

可独立重复的只读内容和保护检查（当前源码及对应证据未改变时）：

```powershell
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING = 'utf-8'
backend\.venv\Scripts\python.exe logs/engineering-fix01-20261026-01/verify_files.py
backend\.venv\Scripts\python.exe logs/engineering-fix01-20261026-01/verify_final.py
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
```

verify_final 的浏览器部分需要相同私有会话仍在，关闭后请用保存的 JSON 证据进行离线核验，或新建会话走人工流程。人工复验：5176 选择城市进入仿真→展开历史存档→按上述完整 run ID 选择详情→查看回放／下载。重新运行已经完成的实验需要另建运行，不能把终态重启为同一场新实验。仅清理本轮自己的观察器和浏览器会话，未关闭旧服务。

### 最终判定与剩余边界

**工程问题修复 01：通过。阶段 3.0.4.1：在当前三维定位点模型、冻结场景、既有采样与存储保证范围内完成。** 优化版本已经在与工作树指纹一致的 5176→8003 环境取得三维运行、故障恢复、历史回放及真实文件下载证据，不再以旧 8002 冒充验收环境。

仍须区分：

- **通过：** 上表要求的功能验收、完整自动化回归、原数据保护；没有待处理的业务验收失败。
- **已确认的既有边界：** 大型 120 单存档的 16 MiB 源导出限制仍未解除；内存峰值没有明显改善；favicon 404 及两条 lint 警告未顺带处理。
- **未验证／不在本次结论内：** 8 条缺失响应元数据请求的逐条取消原因、生产部署、旧 8002 热更新、长期内存、20 机、前端帧率上限和真实飞行安全。这些不被本次成功截图或后端测量替代。

本次新端口启动未被策略阻止。此前对 8002 重启的审批拒绝保持记录，没有通过不同命令绕过旧服务限制。未开发阶段 3.0.5、AI Agent 或空间冲突检测。

## 3.0.4.1-Final：隔离浏览器最终复核与清理

日期：2026-10-26。证据目录：`logs/stage3-0-4-1-final-20261026-01/`。

### 首先纠正验收状态

本次请求所述“尚未在浏览器复验”已由上一节的工程问题修复 01 补齐。此次先核对原始证据、端口及进程，再执行新的浏览器只读复核，**没有为了验收重新创建实验、重启终态运行或复制数据库**。

本轮开始前 5176→8003 已在运行，配置仍为上一轮独立临时配置，数据库仍是 `logs/engineering-fix01-20261026-01/acceptance.sqlite3`。它与原业务库隔离，没有将测试设置写入正式配置或持久化环境变量。8002 仍为原 PID 55944 的旧版本，不用于优化验收；本轮未向 8001 或 8002 发送浏览器/API 请求，也未停止、重启或接管它们。5173、5175 的原代理及进程状态均保持原样。

### 指纹与优化路径

当前项目、8003 `/api/build`、5176 代理后的 `/api/build` 均为：

`4af900d11451b827f35cba0b1192e14c40b6f3c97a3c96168284c1ba365fe729`

8003 的启动来源、独立库、函数源路径和实跑计数已保存在上一轮 `backend-start.json`、`optimized-calls.json`：轻量历史投影 384 次，私有借用存储 record 384 次，save 384 次，源文件均位于当前 `E:\mozi\backend`。该证明来自实际正常／故障运行，不是仅靠页面打开或文件名推断。本轮检查这些证据的 SHA-256 未变，前后源码文件清单一致。

本轮全部操作只读，没有新增这些调用；不能把沿用的 384 次描述为本轮重新跑出的计数。JSON/ZIP 只读查询得到的文件字节也与先前四个真实 Chrome 下载文件完全相同。

### 验收结果与证据来源

| 项目 | 结果 | 证据来源与范围 |
| --- | --- | --- |
| 隔离前端连接优化后端 | **通过** | 本轮重新检查两处 `/api/build`，与工作树完全一致 |
| 小规模多机正常运行 | **通过** | 复核上一轮真实 UI 实跑：3 机／6 单，运行 `55262e10fbb247b3954843cb1e2cd367`，601.6 秒自然完成、6 送达 |
| 故障恢复、暂停／继续及自然停钟 | **通过** | 复核上一轮真实 UI 实跑：5 机／6 单，运行 `b5d282e2d49f4721a524e3357771a7fb`，D01 故障后 O001 等待并由 D04 接手；携货 O002 不非法重派；5 送达、1 失败、601 秒自然结束 |
| 位置、电量与历史订单状态更新 | **通过** | 本轮新 Chrome 会话读取真实 HistoryReplayMap 当前 props 与 Cesium 实体；25 秒定位及播放后位置、电量改变，故障帧 D01 为应急下降、O001 为 WAITING |
| 暂停历史回放冻结 | **通过** | 本轮暂停后位置与渲染状态再次读取完全相同；没有修改 Viewer 实体制造运动 |
| 历史详情和三维轨迹 | **通过** | 本轮两个实验分别打开详情、时间轴定位、4× 播放及暂停，scene.mode=3，实体数为 3／5 |
| JSON／ZIP 与存档一致 | **通过** | 本轮重新 GET 导出，原始字节与上一轮真实浏览器落盘文件相同；JSON 可解析，ZIP 完整且内含 JSON 一致；沿用原先逐行 CSV／SQLite 核验 |
| 重复详情查询只读 | **通过** | 每场详情连续读取三次，响应相同；隔离库所有表内容摘要前后相同 |
| 新浏览器错误 | **未发现** | 本轮页面异常 0、Console error 0；782 条浏览器网络记录全部 GET，没有业务修改请求 |
| 原数据及环境保护 | **通过** | 本轮核对 106 库（原 105 库加已有隔离库），原始 55 库也单独与最早基线比对；4 个环境／原代理文件哈希一致 |
| 本轮资源清理 | **通过** | 新浏览器会话已关闭，其独立 Chrome 临时 profile 已自动删除；未新建服务、实验或数据库 |

新证据包括 `browser-result.json`、`normal-rendered-states.json`、`recovery-rendered-states.json`、三维场景 JSON、`normal-replay.png`、`recovery-replay.png`、`page-errors.json`、`console.json` 和脱敏网络记录。正常与故障实时运行的原始证据仍保留在上一轮目录，未覆盖成新结果。

本轮网络中有 54 条收到响应的 API 请求均为 200，另 7 条没有响应状态元数据，未将它们计为成功响应或 HTTP 失败；仍只有既有 favicon 404，没有新的完成态 API 4xx/5xx 或解码异常。缺少元数据请求的逐条取消原因不在已经证实的结论中。

### 数据不变性与测试

`protected-before.json`／`protected-after.json` 对 106 库的表集合、每表行数及行内容摘要逐项比较，全部相等；其中原始 55 库再次与性能实验最早基线比较一致。两个隔离运行的历史、轨迹和原任务尝试没有新增或改写。源码及环境／代理文件的哈希也保持一致。

此次未修改生产代码、前端配置或后端配置，因此没有无条件重跑完整性能矩阵、36,674 帧检查和完整回归。核对了上一轮后端 **349／349**、前端 **107／107**、build/lint 成功的原始日志与退出码；这些是上一轮真实执行数量，**不是声称本轮又执行了 456 项测试**。本轮执行的是新增只读浏览器脚本和最终不变性检查，均通过。

新增文件仅为本次证据目录下的 `readonly_browser.py`、`verify_final_readonly.py`、JSON 和截图，以及本报告追加内容。还将报告中先前不够准确的“逐表 schema 哈希”表述修正为实际测量的“表集合、行数与内容摘要”，未更改原始证明数据。

### 清理边界

- 本轮新建的命名浏览器会话 `mozi-final3041-d5b05bfd5681` 已关闭。
- 本轮 Chrome profile `agent-browser-chrome-4d41a9d1-11d1-493c-85c4-dbdc45044347` 关闭后不存在，见 `browser-resource-before.json`、`cleanup.json`。
- 本轮新建数据库 **0**、新建实验 **0**、启动服务 **0**，没有新建运行临时数据需要删除。
- 5176／8003 在本轮开始前已存在，依照“仅关闭本轮自己启动的服务”，本轮没有关闭它们，也没有删除其已有验收数据库。5173／5175／8002 的前后监听、PID、可执行路径及启动命令比较一致，8001 未操作。
- 新增 JSON、截图和脚本作为交付证据归档保留；没有删除上一轮下载文件或历史实验来冒充清理。

最终核验命令（只读，不依赖已关闭的浏览器）：

```powershell
Set-Location E:\mozi
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING = 'utf-8'
backend\.venv\Scripts\python.exe logs/stage3-0-4-1-final-20261026-01/verify_final_readonly.py
```

该检查以本轮进程／源码／记录不变为前提；之后若主动更新项目或服务，应另建基线，不覆盖本次证据。`final-result.json` 记录所有检查和清理结果。

### Final 判定

**阶段 3.0.4.1 完整隔离验收通过。** 判定由上一轮两场真实运行、故障恢复、真实浏览器文件下载，加上本轮新的三维回放／状态／导出／数据保护复核共同支持；不是重新创建两场实验，也不是仅依赖离线性能数字。

未新增生产功能、算法修改、采样调整或持久化保证变更。大存档 16 MiB 导出限制、未改善的内存峰值、既有 favicon/lint 提示，以及长期性能、真实飞行、20 机和生产部署等未验证边界仍保持原结论。未开始阶段 3.0.5、空间避碰或 AI Agent。
