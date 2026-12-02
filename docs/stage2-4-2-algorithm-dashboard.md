# 阶段 2.4.2：算法实验评估可视化工作台

交付日期：2026-10-25。入口为现有顶部导航中的“算法评估”，可信地址为 `http://127.0.0.1:5175/`，代理后端为 8002。

本轮提供只读评估页面，不运行实验、不调用实时推进/控制接口、不更改调度策略。没有引入图表框架、AI Agent、故障引擎或修改 Cesium 页面。

## 1. 架构检查与实施范围

- 现有 `/api/delivery/benchmarks` 列表和 `/{comparison_id}` 详情已经包含比较 ID、场景 ID/指纹、冻结协议、种子、运行软件版本、策略参数、指标及关联运行。
- `result[]` 分别保存三种策略，具有实际初始状态指纹、结果指纹、逐单受理/分配、任务时序、航线和故障信息，可以判断“选出的方案是否相同”，不必重跑策略。
- 同一冻结配置和种子的两次重复保存为不同 comparison_id，结果指纹对应相同；没有单独的 repetition 字段。本页通过严格配置分组恢复重复关联，不依赖 ID 前缀或创建时间猜测。
- 阶段 2.4.1 的真实 12 组比较、36 次运行保存在 `logs/stage2-4-1/release-benchmark.sqlite3`。8002 的现有验证库保留原 23 次运行，比较表为空，不能把空列表误当阶段 2.4.1 没有结果。
- 采用固定档案库的 SQLite 只读读取；不将 36 次运行复制或导入当前库，不迁移、重建或改写档案。
- 前端是 React 19、TypeScript、Vite，原有主导航为“指挥总览／实时配送／算法实验”，没有图表依赖。沿用导航和深色风格，采用轻量 SVG 条形图。

## 2. 修改文件

| 文件 | 变更 |
| --- | --- |
| `backend/delivery_benchmark_api.py` | 追加只读来源查询、固定档案来源参数、可选协议/结果指纹核验；原创建引擎及默认详情格式保留 |
| `backend/tests/test_benchmark_dashboard.py`（新增） | 6 项真实临时 SQLite 与 ASGI 查询测试 |
| `frontend/src/services/algorithmBenchmark.ts`（新增） | GET 数据服务、格式及可比性检查、严格重复分组、数值格式和决策一致性观察 |
| `frontend/src/components/AlgorithmDashboard.tsx`（新增） | 筛选、KPI、五组图表、原始结果、重复记录、协议详情、加载/空数据/错误状态 |
| `frontend/src/components/AlgorithmDashboard.css`（新增） | 深色响应式布局、窄屏表格局部滚动和策略列固定、键盘焦点样式 |
| `frontend/src/components/WorkspaceNavigation.tsx` | 增加“算法评估”及共享页面类型 |
| `frontend/src/App.tsx` | 挂载入口；按需加载页面，避免增加所有地图页面的首屏图表代码 |
| `frontend/src/components/ScenarioWorkbench.tsx` | 复用扩展后的导航类型，未改实验业务 |
| `frontend/src/components/DeliverySimulation.tsx` | 扩展导航类型及无父级导航时的返回保护，未改配送逻辑 |
| `frontend/tests/algorithmBenchmark.test.mjs`（新增） | 13 项服务、分组、格式、隔离及证据判断测试 |
| 本文档 | 来源、定义、验收、截图和限制 |

没有修改 `.env`、天地图、数据库结构或原有数据；没有修改 `delivery_policy.py`、`delivery_runtime.py` 或 `algorithms/city_delivery.py`。

## 3. 数据来源与只读 API

```http
GET /api/delivery/benchmarks/sources
GET /api/delivery/benchmarks?source=workspace
GET /api/delivery/benchmarks?source=stage2-4-1
GET /api/delivery/benchmarks/{comparison_id}?source=stage2-4-1&validate=true
```

- `workspace` 保持现有比较查询语义；`stage2-4-1` 仅指向项目内已知固定档案路径。
- source 使用白名单 Literal；不接收客户端文件路径。档案不存在返回 404；不可读返回 503，未创建替代文件。来源列表会将缺失档案标记为不可用。
- 固定档案使用 URI `mode=ro` 与 `PRAGMA query_only=ON`，关闭连接后释放资源，不使用会执行迁移/恢复的 `DeliveryStore` 打开档案。
- 前端每批最多并行读取 4 份详情，沿用最近 100 组列表上限。没有定时轮询；刷新由用户触发，刷新保留当前场景、种子和比较 ID。
- 来源切换取消旧请求并清空旧图表；过期响应不得覆盖新来源。详情 ID 必须与所请求 ID 完全一致。
- 所有页面请求均为 GET，没有调用 POST 比较创建、运行创建、推进、故障或控制接口。

`validate=true` 增加只读 `read_validation`：

```json
{
  "protocol_fingerprint_matches": true,
  "result_fingerprints_match": true
}
```

后端使用阶段 2.4.1 原 SHA-256 序列化规则核对完整协议与每份行为结果。不能直接用 JavaScript JSON 重算 Python 哈希，因为 Python 中 `0.0` 与 JavaScript 中 `0` 的序列化文本不同。缺少字段或哈希不符不会修改存档来“修好”它。

该参数默认关闭，旧 API 详情内容保持兼容；后台新增来源无需修改环境变量。历史运行的软件版本保持生成实验时的值，本次服务代码版本变化不会重标历史实验。

## 4. 可比性规则

绘图前逐项检查：

1. 比较格式为 `delivery-comparison-v1`、协议版本受支持且状态为 FINISHED。
2. 后端确认冻结协议及所有原始行为结果指纹一致。
3. 三种算法各有且仅有一份结果。
4. 比较 ID、场景版本 ID、完整场景指纹、种子在父比较与子运行中一致。
5. 三个实际初始 scene 指纹、非算法初始条件指纹一致且存在。
6. 子运行软件版本与父比较一致，包括源码指纹、内核、Python/包版本等版本内容。
7. shortest/nearest 参数为空；distance_eta 的距离容差必须与冻结协议一致。
8. 冻结订单数量与实际指标声明一致，所用指标单位与原协议一致。

任一检查失败，页面显示“不可直接比较”及原因，并停止绘图，保留单次原始表格。缺少证据不能按“默认一致”处理。

筛选场景以真实文档名称组织列表，示例名称显示为更易读的“小规模／中规模／复杂场景”。名称相同不意味着配置相同。图表始终只显示所选 comparison_id 的三种策略；选择“全部已记录种子”只扩大记录列表，不合并不同种子的曲线或均值。

重复关联键包含场景 ID、场景指纹、种子、完整冻结协议、完整软件版本及各策略参数。订单、机队、障碍、释放时刻、故障计划、步长、运行上限或版本不同都会隔离。相同名称和种子下被排除的记录会提示，不混入当前组。

## 5. 指标与图表

| 图表/字段 | 定义与单位 |
| --- | --- |
| 订单处理结果 | delivered_count / rejected_count / failed_count，单位“单”，分别绘制，不把失败、拒单计入成功 |
| 准时率 | 准时送达数除以可选的全部订单、已受理订单或成功送达订单，原始比率 0–1，展示 % |
| 平均送达 | 成功送达时刻−订单释放时刻，包含等待；仿真秒转换为分钟 |
| P95 配送时长 | 成功送达时长的原最近秩 P95；转换为分钟，不对失败订单补预计时间 |
| 已执行飞行距离 | executed_horizontal_distance_m 转换为公里；不使用包含取消/未来航段的 planned_distance_m 冒充 |
| 仿真自然结束时刻 | simulation_end_time_seconds 转换为分钟，包含返站与应急过程；TIME_LIMIT 为 N/A |
| 迟到送达 | late_delivered_count，仍包含在成功送达数中，不归为失败 |

五组图表分别为“订单数”“准时率”“配送时间”“已执行航程”“自然结束时间”。均值与 P95 共用分钟轴，其他单位不混用数值轴。

原始表格保留受理、送达、拒单、失败和迟到的绝对数量。时间与百分比保留两位小数，公里保留三位小数；零显示为 0/0.00，null/缺失/零样本显示 N/A。未完成与空场景显示独立状态，不用 0 冒充未观测到的自然结束。Wh 能耗明确不支持，没有估算图表。

重复区显示三种策略各两次原始记录、不同关联运行 ID 和对应结果指纹，不计算“重复平均”或置信区间。每个同配置组为“两次确定性重复、一个独立种子”，不会把重复当成两个独立随机样本。

## 6. shortest 与 distance_eta 的一致性观察

本轮真实浏览器检查了三个场景、种子 42 和 43，共 18 种场景/种子/策略组合。

- 六个场景/种子组中，两者本页展示指标均相同。
- 对应比较的逐单受理/拒单、选中无人机、起飞/取货/配送/返站时序以及保存航线也一致。
- 对于已受理订单，要求存在匹配的任务、非空且有效的三维坐标/时间序列和必要时序字段，否则只显示“证据不足”。
- 若指标相同但逐单证据不同，显示“只是最终指标相同”；若缺少派单/航线证据，明确显示暂时无法判断。

这证明的是这批档案中保存的选择和轨迹相同；没有完整记录策略搜索和候选剪枝全过程，不能据此证明算法等价、断言选择相同的普遍原因或宣称某算法普遍最优。没有修改距离容差或策略制造差异。

## 7. 自动化测试

| 命令 | 实际结果 |
| --- | --- |
| `npm --prefix frontend run build` | 通过，包含 TypeScript 编译；主包 481.21 kB，评估页面独立 JS 约 25.48 kB，无新增大包警告 |
| `npm --prefix frontend run lint` | 退出 0；保留 ScenarioWorkbench.tsx:77、145 两条原有 set-state-in-effect 警告 |
| `npm --prefix frontend test` | 93/93，通过；原 80 项＋本轮 13 项 |
| `backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q` | 258/258，通过；原 252 项＋本轮 6 项 |

前端测试覆盖三策略读数、场景/种子过滤、重复与种子分开统计、协议/版本/指纹不匹配、指标单位、零/null/未完成、失败拒单迟到、数值精度、相同选择与仅相同指标、缺失航线、GET 限制、错误 ID 和取消读取。

后端使用真实临时 SQLite 和真实 ASGI 路由，覆盖来源与列表、原始详情兼容、协议/指标被改动时哈希失败且不修复、只读文件与实时状态隔离、重启读取、缺失/非法来源不创建文件。不依赖生产档案文件存在，也不伪造算法返回。

复现后端测试时，在 E:\mozi 设置当前命令的 Python 模块搜索路径：

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q
```

没有修改环境文件或现有服务配置。

## 8. 真实浏览器验收

使用独立命名的 agent-browser Chromium 会话 `mozi-242`，实际访问 5175→8002；没有使用响应假数据绘图。

| 检查 | 真实结果 |
| --- | --- |
| 导航进入算法评估 | 通过，按需加载，档案来源可选 |
| 三场景×两种子×三策略 | 18 行策略结果逐单元格与所选详情 API 一致 |
| 比较与重复选择 | 点击第二次重复后 comparison_id 改变，重复仍为 2、独立种子仍为 1 |
| 准时率分母 | complex/42 中，全部订单为 50.00% / 41.67% / 50.00%；受理订单为 75.00% / 71.43% / 75.00%；成功送达为三组 100.00% |
| 故障与拒单展示 | complex/42 的 shortest 为送达 6、拒单 4、失败 2；nearest 为 5、5、2，与 API 相同 |
| 当前工作台空比较表 | 显示空数据提示，不生成图表或新实验；切回固定档案恢复 |
| 人为阻断查询请求 | 显示读取失败，图表清空；解除阻断后重新读取恢复。只阻断网络，没有替换算法数据 |
| 后端重启后刷新 | medium/43 的第二次记录 `e0d76c1456db41c78b7a2368fce50495` 仍可读取，所选场景、种子、ID 保留，五组图表恢复 |
| 390×844、760/1280/1920px | 桌面双列、窄屏单列；筛选控件在视口内，无页面横向溢出；宽表局部滚动，策略列固定 |
| 一致性说明 | 六个场景/种子组均显示已核对保存的决策记录，未声称普遍最优 |

非可比协议、未完成、空订单和迟到非零记录的浏览器截图没有伪造。当前真实固定矩阵没有这些可展示样本，相应边界由自动化测试覆盖；本轮没有为截图创建新实验。

### 截图

桌面筛选与核心指标（1920px）：

![桌面评估入口和筛选](../logs/stage2-4-2/desktop-overview.png)

独立单位的图表与一致性观察：

![真实 API 的算法图表](../logs/stage2-4-2/desktop-charts.png)

原始结果与重复记录：

![原始结果和重复实验](../logs/stage2-4-2/desktop-results.png)

窄屏入口和图表（390px）：

![390px 筛选与概况](../logs/stage2-4-2/mobile-overview.png)

![390px 图表](../logs/stage2-4-2/mobile-charts.png)

查询错误的恢复提示见 `logs/stage2-4-2/read-error.png`，空来源见 `empty-source.png`。

## 9. 数据隔离与来源核验

浏览器开始前对两份数据库的所有表逐行计算哈希，完成交互及后端重启后再次核对：表数量、记录数量和内容哈希全部保持一致。

| 数据库 | 验收前后保持不变 |
| --- | --- |
| `logs/stage2-2/verification.sqlite3` | 23 条原运行、588 帧；比较记录仍为 0；其他所有表也不变 |
| `logs/stage2-4-1/release-benchmark.sqlite3` | 12 组比较、36 次运行、17612 帧；场景及幂等键也不变 |

抓取的 155 个配送 API 请求均为 GET，没有 POST/控制/故障请求。档案请求 URL 被限定在 `/api/delivery/`；审计文件不保留请求头或地图 Token。

当前本地源码、8002 `/api/build`、5175 代理 `/api/build` 指纹一致：

`f0cd30e5e47d27e1622cd6e10afeba4ae67267e41b78b1317009cbbcf3acb86a`

可信前端 PID 54416，最终后端 PID 54440，仍使用原 `logs/stage2-2/run_isolated_backend.py` 启动器和原独立数据库。8001 仍为 PID 28160，未请求验收、终止、覆盖或接管。

审计与命令输出：

- `logs/stage2-4-2/storage-baseline.json` / `storage-verification.json`：两数据库所有表的哈希及源码匹配结果。
- `logs/stage2-4-2/browser-data-audit.json`：六个场景/种子组的实际 DOM 表格与 API 逐值核验。
- `logs/stage2-4-2/browser-layout-audit.json`：四个宽度的控件边界、图表数量和无页面溢出结果。
- `logs/stage2-4-2/browser-network.json`：仅保留请求方法、URL、资源类型的 GET 审计。
- `logs/stage2-4-2/{frontend-build,frontend-lint,frontend-tests,backend-tests}.log`：真实执行结果。
- `logs/stage2-4-2/browser-audit.js`、`verify_readonly.py`：浏览器对照和数据库只读核验脚本。

可再次运行：

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
backend/.venv/Scripts/python.exe logs/stage2-4-2/verify_readonly.py
```

## 10. 剩余边界

- 每来源暂沿用最近 100 组比较上限；页面明确显示该限制，未实现全量分页分析。
- 固定实验档案是本地已存在文件；迁移机器时需要一并保留，缺失时清楚标记不可用，不提供虚构结果。
- 较大档案需要读取完整详情以核对协议和逐单证据；已限制为四个并发请求，尚未增加独立的轻量分析投影接口。
- 当前仅两个种子，不做显著性、置信区间或普遍最优结论；确定性重复不能替代独立随机样本。
- 本轮没有新增实验或做真机验证；未重新验收三维飞行控制流程，原有阶段回归测试已通过。
- 两条原有前端 lint 警告继续保留。没有发现阻塞本轮只读评估功能的未解决问题。
