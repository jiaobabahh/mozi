# 阶段 2.4.1：可复现的配送算法对比实验引擎

交付日期：2026-10-25。范围仅为实验引擎、协议、存档、数据接口和验证；没有增加图表、AI Agent、机模或修改 Cesium 页面。全部故障和飞行均为软件仿真，不代表真实飞行安全能力。

## 1. 修改前的架构检查

| 现有模块 | 确认的能力 | 本轮处理 |
| --- | --- | --- |
| `algorithms/city_delivery.py` | 局部坐标、固定种子生成示例、矩形缓冲与可见图绕障 | 不修改 |
| `delivery_policy.py` | shortest、nearest、distance_eta；距离容差和稳定决胜规则 | 不修改 |
| `delivery_scenarios.py` | 不可变场景文档、引用及几何校验、站点/飞机/订单/参数 | 直接复用模型，不增加一套订单或飞机模型 |
| `delivery_runtime.py` | 可注入时钟、释放订单、排队/充电、确定性故障、自然停钟、关键帧记录 | 直接创建独立实例，不修改内核和状态机 |
| `delivery_evaluation.py` | 静态/动态订单评估；有释放计划验证，但不统一故障、时限和归档关联 | 复用释放计划验证；保留原函数行为，新增基于同一运行内核的有界评估入口 |
| `delivery_workbench.py` | 已保存场景版本、原有双/三策略实验及单后台工作线程 | 保留原 API、结果格式和 UI；新比较使用独立命名空间 |
| `delivery_store.py` | SQLite、进程租约、运行检查点、历史帧、幂等键与场景版本 | 复用存档及通用版本记录操作，追加一张比较表 |
| `experiment_export.py` | 历史只读 JSON、ZIP、CSV、字段白名单及大小限制 | 不修改，直接导出关联运行 |
| `experiments/run_graduation.py` | 已有多种子研究脚本、输入冻结、重复哈希检查 | 不替换旧矩阵；新增轻量验收命令，补齐故障与运行上限协议 |

真实订单保存局部取送点、重量、相对送达时限；实际运行保存绝对仿真时限、派单候选及解释。无人机初始位置来自所属站点，高度沿用现有固定高度层。本轮没有声称支持任意初始三维位置、真实建筑、天气或物理能耗。

启动前：5175 代理指向 8002；8002 的原源码指纹为 `4a3871b5d2201c009a3df8f7667e0f0f90de7c5eadf2d38324178342a08c6e13`。核对了已知启动器 `logs/stage2-2/run_isolated_backend.py` 及其 E:\mozi 工作目录。8001 未进行请求验收、终止或接管。

## 2. 修改文件

| 文件 | 修改 |
| --- | --- |
| `backend/delivery_benchmark.py`（新增） | 严格实验协议、独立策略运行、统一指标、行为指纹、单任务与幂等比较服务 |
| `backend/delivery_benchmark_api.py`（新增） | 创建比较、只读列表和完整详情 API；绑定实际保存场景版本 |
| `backend/delivery_store.py` | 追加 `delivery_comparisons`，复用 workbench 幂等记录；中断标记；禁止修改比较输入或已终结比较 |
| `backend/delivery_api.py` | 启动恢复只在 RUNNING→PAUSED 确有状态变化时保存，避免重写未变化的 READY/PAUSED 旧记录 |
| `backend/main.py` | 挂载新比较路由；保留已有修改 |
| `backend/tests/test_delivery_benchmark.py`（新增） | 22 项确定性内核/持久化/API/导出隔离测试 |
| `experiments/run_benchmark.py`（新增） | 三规模、可多种子、每次重复独立存档的命令行矩阵；原始 JSON 与 CSV |
| 本文档 | 真实验收结果、字段定义、限制和复现方法 |

没有增加依赖；没有修改前端文件、环境文件、数据库路径、天地图、三种策略或故障引擎。

## 3. 冻结场景与实验协议

`BenchmarkScenario` 为可序列化的 Pydantic 模型，禁止未知字段和非有限数值：

```json
{
  "schema_version": 1,
  "scenario_id": "已保存的场景版本ID",
  "scenario_version": "delivery-scenario-v1",
  "document": {"说明": "完整现有 ScenarioDocument，不是这个示意占位对象"},
  "release_schedule": [{"order_id": "O1", "released_at": 0}],
  "fault_plan": [{"id": "F1", "kind": "DRONE_FAILURE", "at": 20, "order_id": "O1"}],
  "simulation_start_seconds": 0,
  "step_seconds": 5,
  "max_sim_seconds": 14400,
  "distance_tolerance": 0.05
}
```

`document` 包含中心、种子、站点、机队、订单、静态矩形障碍和明确标记“仿真假设”的现有参数。种子只从 `document.seed` 读取，避免两个种子字段互相矛盾。默认所有订单同时释放；显式计划必须完整保留订单 ID 和顺序，时间非负、非递减。

当前起点固定为 0 仿真秒；步长 1–60 秒，最大时长大于 0 且不超过 86400 秒，每策略最多 20000 个时钟步。订单/机队等上限沿用现有场景模型（200 单、16 架、8 站、16 个障碍）；故障计划最多 100 条。

API 必须指向真实已保存场景版本，冻结文档必须与该版本完全相同。编辑后应先保存新版本，不能冒用旧 ID。场景及全部释放、故障、时间参数都嵌入比较记录，保存后可以直接重新加载，不依赖再次生成示例。

## 4. 公平性与可复现机制

1. 固定顺序独立执行 shortest、nearest、distance_eta；每次深拷贝文档，建立新的 `DeliveryRun`、局部时钟、订单、机队、事件、故障及录像器。
2. 不加入实时运行注册表，不调用实时推进 API，不使用 `sleep` 或系统时钟推进仿真。
3. 时间取整数索引×步长，并插入精确订单释放边界；内核继续精确处理起降、送达、故障和应急完成边界。相同步长用于三组。
4. 释放批次和关联故障注册期间，使用现有待处理工作计数作为临时完成屏障，避免“最后一单被拒绝，尚未注册其故障就提前结束”。该屏障不改变候选评分或派单。
5. `scenario_fingerprint` 是完整规范化协议的 SHA-256；`initial_conditions_fingerprint` 排除仅作用于 distance_eta 的距离容差；`initial_state_fingerprint` 来自实际初始化后的 scene，而不只对声明的输入计算哈希。每组同时核验三种指纹。
6. `result_fingerprint` 覆盖实际指标、订单、机队、事件、故障、航线、完成状态及警告；不包含随机运行 ID、真实创建/结束日期。重复实验的元信息可以不同，业务观测必须一致。
7. 比较 ID 使用稳定保存的 UUID；子运行 ID 为比较 ID＋策略的 UUID5。同一请求重试不新建或覆盖；新请求表示新重复，三份原始运行全部保留。
8. 保存 `delivery-benchmark-v1`、后端/算法源文件 SHA-256 清单及总指纹、Python、FastAPI 和 Pydantic 版本。源码指纹在模块加载时冻结，与 `/api/build` 语义一致，不会用后来修改的磁盘文件给旧 Python 进程重新标注版本。当前实测为 Python 3.11.9、FastAPI 0.142.2、Pydantic 2.13.5。
9. 示例只在冻结之前通过现有 `random.Random(seed)` 生成；已冻结的调度过程没有随机行为，不使用共享全局随机流。没有通过给不同策略重新生成订单来制造差异。

### 故障触发规则

- 直接复用 `DRONE_FAILURE` 和 `ROUTE_UNREACHABLE`，按固定仿真时刻和订单/飞机 ID 触发。
- 飞机目标可在启动前注册；订单目标在该订单释放后注册。目标订单必须存在，故障不能早于释放。
- 内核先处理已注册的同刻故障，再处理同刻飞行里程碑，然后处理外部新订单释放。初始零时刻订单及关联故障在启动前准备。
- 不满足飞行/起飞前阶段时如实记录 `SKIPPED`，不强行让各算法故障结果一致。超出观察范围且目标尚未释放时记录 `NOT_REGISTERED`。
- 延迟订单恰好在释放时刻的“订单目标起飞前故障”存在现有里程碑注册顺序限制，本版直接拒绝该歧义协议；可在初始时刻安排，或在释放后针对尚未起飞的排队任务安排。
- 新测试中，同一固定故障对 shortest 的排队订单被跳过，对 nearest 的已起飞订单触发；两组初始条件指纹仍相同。

### 终止语义

| 子结果 `completion_status` | 含义 | 原运行 `end_reason` |
| --- | --- | --- |
| COMPLETED | 内核确认全部工作与返站/应急过程结束，真实自然停钟 | COMPLETED |
| TIME_LIMIT | 达最大仿真时长，保留未释放/未完成数量，不将预计送达当成功 | MANUAL（实验控制器调用已有 stop） |
| EMPTY | 明确无订单，零时刻结束，不伪造自然完成事件 | MANUAL（实验控制器停止空运行） |

后两者额外标记 `termination_source=benchmark_harness` 并提供警告。它们不是用户点击结束，也不是自然完成；应使用比较报告判断原因，不能仅看旧历史列表的“手动结束”标签。没有向原状态机添加互相冲突的结束原因。

比较状态为 PENDING→RUNNING→FINISHED；FINISHED 表示三组计算结束，不保证每组自然完成。执行异常为 FAILED，保留已提交子结果并记录失败策略，不用零指标补齐未完成组。进程重启后未完成比较为 INTERRUPTED；同请求返回原中断记录，新请求才能重新实验。

## 5. 指标定义

完整机器可读定义在每份比较的 `metric_definitions` 中。所有比率范围为 0–1，展示百分比需乘 100。JSON 空值为 null，CSV 空值为空字段，不能解释为观测到 0。

| 字段 | 单位/范围与分母 |
| --- | --- |
| order_count / released_count / unreleased_count | 全部冻结订单 / 已释放 / 未到释放时刻订单数 |
| accepted_count | 已受理，包含后来失败及尚未完成；不等于已送达 |
| delivered_count / failed_count / rejected_count | 已实际成功送达（含迟到）/ 受理后失败 / 派单时拒绝；互不混算 |
| pending_count | 全部订单−送达−失败−拒绝，包含未释放订单 |
| on_time_count / late_delivered_count | 成功送达中不晚于 / 晚于时限的订单数 |
| overdue_count | 已过时限但尚未成功送达、且尚未失败的受理订单数 |
| on_time_rate_all | on_time_count / order_count |
| on_time_rate_accepted | on_time_count / accepted_count |
| on_time_rate_delivered | on_time_count / delivered_count |
| average_delivery_seconds | 成功送达时刻−释放时刻的均值；样本数 delivery_sample_count=delivered_count |
| p95_delivery_seconds | 上述成功送达时长升序后的 ceil(0.95×N) 项；不对失败/未完成订单填入预计值 |
| average_wait_seconds | 已观察到起飞订单的“起飞−释放”均值，分母 departed_count；包含起飞前排队和充电等待 |
| executed_horizontal_distance_m | 已执行分段轨迹的水平距离，按实际观察/取消时刻截断；不含故障后的未飞航段及应急垂直下降 |
| planned_distance_m | 所有已受理任务完整计划往返米数，包含后来取消及尚未执行航段；不能当实际飞行距离 |
| observed_sim_seconds | 最后观察到的仿真时刻，未完成实验也有值 |
| simulation_end_time_seconds | 自然完成的精确仿真时刻；空场景为 0；时限截断为 null |
| fault_event_count | 实际 FAULT_TRIGGERED 事件数，不是计划条数或失败订单数 |
| energy_consumption_wh | 恒为 null；百分比电池加上中途充电，不能准确得到 Wh |

实际水平航程使用运行内核已保存的分段航线及时间插值积分，不使用稀疏检查点直线连线，也不执行另一套路径算法。经纬度差通过原 `LocalFrame` 米/度比例转换；局部订单坐标仍为米，不伪装为经纬度。浮点运算可产生极小的米级以下误差，测试使用合理数值容差。

## 6. API 与持久化

```http
POST /api/delivery/benchmarks
Content-Type: application/json

{"request_id":"一个新的比较请求ID","scenario":{完整 BenchmarkScenario 协议}}

GET /api/delivery/benchmarks
GET /api/delivery/benchmarks/{comparison_id}
```

新创建是同步有界操作，每进程只允许一个比较任务；忙时返回 409，不无限排队。场景不存在返回 404，冒用旧场景版本或幂等键内容冲突返回 409，模型错误返回 422。无效/未知比较 ID 分别为 422/404。长实验调用方需设置足够的 HTTP 超时；重试同一 request_id 不会再次创建已保存结果。

比较记录包含 `format=delivery-comparison-v1`、id/comparison_id、创建时间、状态、冻结 document、scenario_id、scenario_fingerprint、seed、runtime_version、metric_definitions、result。每个 result 包含 algorithm、policy_parameters、metrics、completion_status、warnings、associated_run_id、结果指纹，以及真实订单、机队、完整事件、故障和计划。

前端后续可直接按 `result[].algorithm` 分组读取 `metrics`、`orders` 和 `faults`；先核对 completion_status、pending_count 和分母，再画图，不需要重算调度。

仅追加 `delivery_comparisons(id,record)`；幂等键使用现有 `workbench_keys` 的 `comparison:` 前缀，避免与场景/旧实验混用。已结束比较和输入不可更新。新表可被旧程序忽略，回退代码不需要删表或清空数据；本轮没有删除、覆盖或重写旧格式记录。

关联运行使用原 `delivery_runs` 和 `delivery_run_frames`，沿用每 5 仿真秒采样、关键事件及转折点检查点、自适应 4000 常规帧限制。可继续用现有历史详情、回放与只读导出：

```http
GET /api/delivery/history/{associated_run_id}
GET /api/delivery/history/{associated_run_id}/export?format=json
GET /api/delivery/history/{associated_run_id}/export?format=zip
```

旧导出格式的字段白名单保持原样：标准运行指标和轨迹在子运行导出中，比较新增指标、完整冻结协议及逐单 policy 在比较详情或批次 results.json 中。不能声称旧 metrics.csv 自动增加了本轮派生指标。

## 7. 真实矩阵验收

使用独立数据库 `logs/stage2-4-1/release-benchmark.sqlite3`，没有把批次写入现有 8002 的验证数据库。

- small：3 单、4 架、两站、示例障碍，同时释放，60 分钟时限。
- medium：16 单、4 架、两站、示例障碍，每隔 20 仿真秒释放一单，60 分钟时限。
- complex：12 单、4 架、两站、示例障碍，25 分钟时限，第一个订单在 20 仿真秒尝试飞行故障。
- 种子为 42、43；每场景每策略重复两次，合计 6 个场景版本、12 组比较、36 个独立历史运行、17612 帧。
- 每对重复的结果指纹完全相同，但比较及关联运行 ID 不同。所有原始结果保存在数据库及 `logs/stage2-4-1/final/results.json`，不只保存均值。
- 三个场景的全部子运行都自然完成；时间截断和空场景另外由确定性测试覆盖。

下表列第一次重复的原始结果（第二次一致）。送达/拒单/失败均为订单数；准时率分母为全部订单；时长和等待为分钟，航程为已执行水平公里。

| 场景/种子 | 策略 | 送达/拒单/失败 | 全单准时率 | 平均送达 min | P95 min | 执行航程 km | 平均等待 min | 结束 min | 故障数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| small/42 | shortest | 3/0/0 | 100.00% | 15.38 | 19.91 | 28.90 | 4.84 | 22.27 | 0 |
| small/42 | nearest | 3/0/0 | 100.00% | 8.87 | 11.73 | 34.48 | 0.00 | 20.05 | 0 |
| small/42 | distance_eta | 3/0/0 | 100.00% | 15.38 | 19.91 | 28.90 | 4.84 | 22.27 | 0 |
| medium/42 | shortest | 16/0/0 | 100.00% | 27.82 | 51.45 | 167.81 | 17.55 | 57.28 | 0 |
| medium/42 | nearest | 16/0/0 | 100.00% | 29.34 | 52.43 | 182.22 | 19.46 | 61.65 | 0 |
| medium/42 | distance_eta | 16/0/0 | 100.00% | 27.82 | 51.45 | 167.81 | 17.55 | 57.28 | 0 |
| complex/42 | shortest | 6/4/2 | 50.00% | 16.47 | 23.63 | 59.84 | 6.34 | 25.83 | 1 |
| complex/42 | nearest | 5/5/2 | 41.67% | 14.69 | 23.24 | 59.46 | 3.99 | 29.26 | 1 |
| complex/42 | distance_eta | 6/4/2 | 50.00% | 16.47 | 23.63 | 59.84 | 6.34 | 25.83 | 1 |
| small/43 | shortest | 3/0/0 | 100.00% | 6.06 | 6.84 | 22.22 | 0.00 | 12.28 | 0 |
| small/43 | nearest | 3/0/0 | 100.00% | 6.06 | 6.84 | 22.22 | 0.00 | 12.28 | 0 |
| small/43 | distance_eta | 3/0/0 | 100.00% | 6.06 | 6.84 | 22.22 | 0.00 | 12.28 | 0 |
| medium/43 | shortest | 16/0/0 | 100.00% | 24.37 | 47.92 | 150.19 | 15.36 | 58.05 | 0 |
| medium/43 | nearest | 16/0/0 | 100.00% | 24.19 | 50.25 | 164.28 | 15.71 | 62.08 | 0 |
| medium/43 | distance_eta | 16/0/0 | 100.00% | 24.37 | 47.92 | 150.19 | 15.36 | 58.05 | 0 |
| complex/43 | shortest | 7/3/2 | 58.33% | 17.12 | 24.60 | 61.54 | 7.93 | 31.45 | 1 |
| complex/43 | nearest | 7/3/2 | 58.33% | 14.44 | 23.19 | 63.20 | 6.33 | 31.45 | 1 |
| complex/43 | distance_eta | 7/3/2 | 58.33% | 17.12 | 24.60 | 61.54 | 7.93 | 31.45 | 1 |

这些数据没有证明某策略在所有场景最优。42 小场景中 shortest 航程较低，但 nearest 平均送达更快；42 复杂场景中 nearest 航程较低同时少送达一单，不能直接解释为更优。默认 5% 容差在本次六个固定场景中没有使 distance_eta 选择出与 shortest 不同的最终方案；保留真实相同结果，没有修改策略或特选有利样本。

## 8. 自动化与环境验收

| 检查 | 实际结果 |
| --- | --- |
| 前端 build（包含 TypeScript） | 通过 |
| 前端 lint | 退出 0；保留 ScenarioWorkbench.tsx:77、145 两条现有 set-state-in-effect 警告，本轮未改前端 |
| 前端 test | 80/80 通过 |
| 后端完整 unittest | 252/252 通过，其中本轮新增 22 项；原 230 项均通过，无新增运行警告 |
| 三策略重复矩阵 | 36 次原始运行，12 组比较，全部相应重复一致 |
| 关闭后重新打开数据库 | 12 份完整比较与保存结果完全相同，36 份关联历史一致 |
| 历史 JSON | 核对 36 份导出的算法、订单白名单、完整事件、实际计数和最终帧时刻 |
| 历史 ZIP/CSV | 核对 6 个复杂场景包，CSV 可解析、运行 ID/失败数匹配，包内 JSON 与独立 JSON 相同 |
| 导出及查询只读 | 核验期间 SQLite total_changes 增量为 0 |
| 5175→8002 | 新路由可读，当前源码与两端 /api/build 指纹一致；未往其数据库创建验收批次 |
| 原历史保护 | 重载前后逐条哈希核对：原 23 条运行记录及 588 帧内容保持一致 |
| 8001 | 仍为原 PID 28160；未停止、覆盖或接管 |

新增测试覆盖：相同输入重复、实际初始配置公平、深拷贝隔离、独立 ID 关联、两次比较不覆盖、正常/混合失败/起飞前不可达、未满足阶段跳过、迟到成功、零订单、全拒单、未释放订单、精确时间上限、分母/空值/单位、手算均值/P95/等待/返站、步长与故障边界、距离容差、旧 READY 历史不重写、重启和中断、API 幂等/错误、实时状态与历史导出隔离。

迟到指标用现有运行内核的公开 change_zone 造成真实绕行后迟到来验证，未伪造订单状态。批次协议本轮只包含静态障碍和故障计划，不宣称支持动态空域变化计划。

可信后端重载后 PID 38700，前端 PID 54416；新源码指纹为：

`b0a6783aa3f90bbdf314df7191be39de3b996209fd5db19760333b3058f1a317`

核验文件位于：

- `logs/stage2-4-1/trusted-environment.json`：代理、源码和原记录哈希核验结果。
- `logs/stage2-4-1/old-history-baseline.json`、`pre-restart-backup.sqlite3`：重载前逐条基线及 SQLite 一致备份。
- `logs/stage2-4-1/frontend-{build,lint,tests}.log`、`backend-tests-final.log`：实际命令输出。
- `logs/stage2-4-1/final/results.json`、`metrics.csv`：全部原始比较和带单位字段的指标。
- `logs/stage2-4-1/final/verification.json`：36 个 JSON、6 个 ZIP、数据库重读一致性与零写入结果。

本轮未修改 UI，也未重新进行 Cesium 浏览器三维交互验收；不能用本轮引擎和前端单元测试代替上一阶段的三维功能验收。新 API 通过临时隔离数据库的真实 ASGI 请求测试；可信在线环境仅作只读来源及路由核验，以保护已有数据。

## 9. 复现命令

在 E:\mozi PowerShell 中运行；环境变量仅对当前命令进程提供 Python 模块搜索路径，不改 .env 或现有服务配置：

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
backend/.venv/Scripts/python.exe -m experiments.run_benchmark `
  --db logs/stage2-4-1/release-benchmark.sqlite3 `
  --output logs/stage2-4-1/final --seeds 42 43 --repetitions 2
backend/.venv/Scripts/python.exe logs/stage2-4-1/verify_results.py
backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
```

相同数据库、相同固定请求 ID 重跑会读取原始结果，符合幂等语义；要实际重新计算，应指定新的独立 --db/--output 路径。不要将实验数据库指向正在使用的数据库；进程租约也会拒绝同时占用。

重读已保存协议后再跑的 Python 入口：

```python
from backend.delivery_benchmark import BenchmarkScenario, create_comparison

saved = store.workbench_get('comparison', comparison_id)
protocol = BenchmarkScenario.model_validate(saved['document'])
new_report = create_comparison(store, '新的重复请求ID', protocol)
```

## 10. 偏差、边界与剩余风险

- 两个种子、六个合成场景是功能和复现验收，不是统计充分的真实业务研究；场景间共享示例生成规则，不能作为真实全国配送结论。
- 准时派单约束使静态正常实验通常不迟到，已单独通过运行中绕行案例验证迟到统计；本轮没有人为制造有利于某策略的迟到数据。
- 同一订单目标故障在不同策略中可能作用于不同飞机，或因飞行阶段不符而不触发；故障计划相同不意味着故障后果相同。
- 固定高度层、独立往返、矩形绕障、距离耗电均为原有仿真假设；实际执行航程是模型中的水平距离，不是实机航程或三维避碰证明。
- 初始位置仍来自所属站点；动态空域事件计划、非零仿真起点、真实能耗和真实订单数据未扩展。
- 达时限或空场景的旧历史列表仍会将兼容 stop 原因显示为“手动结束”；准确来源在比较报告 termination_source / completion_status 中。本轮按要求没有改历史 UI。
- 单进程同步比较有明确步数、数据规模和并发上限，但不提供后台作业调度/取消接口；较大场景需要客户端适当提高超时。进程中断保留部分结果，不静默恢复重算。
- 旧导出继续保持原 schema/白名单；完整比较分析请使用比较详情、批次 results.json 和新 metrics.csv，而不是把旧单运行导出当成整组三策略报告。
- 本轮没有发现阻塞实验引擎的未解决问题；前端两条原有 lint 警告继续保留，未顺带重构。
