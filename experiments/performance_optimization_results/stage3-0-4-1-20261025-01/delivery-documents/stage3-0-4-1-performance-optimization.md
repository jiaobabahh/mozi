# 阶段 3.0.4.1：仿真快照与持久化性能优化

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

格式仍为原 schema_version/recording version，未迁移。保护的六个业务/研究库与上一阶段 49 个压力库（共 **55 个**）的逐表 schema、内容摘要和记录数前后一致，环境文件哈希一致；核验使用只读连接。不能把 SQLite 文件元信息或页布局相同作为内容不变性的替代。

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
