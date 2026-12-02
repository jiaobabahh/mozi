# 3.0.5.2：三维冲突可视化与历史回放集成

日期：2026-10-28。本轮接入已验证的离线结果，不重新实现检测算法，不执行实时避让，不改配送策略、状态机、故障恢复、轨迹、采样或原始历史事件。

## 1. 架构审计与最小实现

已阅读 3.0.5.1 报告、`trajectory_conflicts.py`、只读输入适配器、输出 JSON/CSV、历史 API、`historyReplay.ts`、`HistoryReplay.tsx` 以及地图初始化和实体更新代码。

已有回放通过独立 ReplayClock 推进存档仿真秒，按断点索引读位置，事件每页100条，Cesium 航线初始化一次、无人机实体复用。离线输出有 input/config fingerprint、analysis_version、原始 ENU/WGS84 位置证据和 unknown 记录，无需重写检测器或数据库。

采用服务器固定目录白名单查询 + 历史回放内分页面板 + 独立证据标记层。历史与分析并行加载，检测不进入动画循环。风险列表每页25条，15,077条 unknown 也只呈现当前页；排序在响应加载时进行。时间轴附近最多显示前25个事件快捷标记，全部事件可通过面板分页访问，未删除数据。

## 2. 修改文件

| 文件 | 原因 |
|---|---|
| backend/conflict_analysis_api.py | 独立 GET 查询、白名单文件读取、输入与配置校验 |
| backend/conflict_catalog.json | 服务器拥有的固定结果路径与文件 SHA-256，不接受客户端路径 |
| backend/main.py | 注册只读路由 |
| backend/tests/test_conflict_analysis_api.py | 新增9项只读、匹配、损坏、越界及HTTP测试 |
| frontend/src/services/conflictAnalysis.ts | 类型、请求、证据坐标检查、排序、分页 |
| frontend/src/components/ConflictPanel.tsx | 已分析/未分析/失败/unknown 区分、配置、指标、证据和分页 |
| frontend/src/components/HistoryReplay.tsx | 并行加载、事件跳转、独立 Cesium 图层、选择高亮和清理 |
| frontend/src/components/HistoryReplay.css | 深色面板、证据提示和窄屏换行 |
| frontend/tests/conflictAnalysis.test.mjs | 新增4项数据边界及分页测试 |
| 本文档 | 交付记录 |

## 3. API、来源和只读防护

`GET /api/delivery/history/{run_id}/conflicts`：

- `status=not_analyzed`：没有登记的分析；前端显示“尚未分析，不能推断风险为零”。
- `status=analyzed`：返回 run_id、synthetic 和原始 result；没有自动启动任何计算或实验。
- 登记结果损坏、缺失、校验不匹配返回409，前端明确显示分析失败，不展示零风险。
- GET 响应 `Cache-Control: no-store`，浏览器请求同样禁用缓存，重复打开重新验证源档案。

run_id 只接受1–64位字母/数字/下划线/横线。目录由服务端 catalog 固定，resolve 后必须位于项目根目录，限制32MiB，验证文件字节 SHA-256。不接收文件名、数据库路径或任意文件读取参数。部署时须保留这些分析文件；新增结果需要服务器维护白名单及可信哈希，没有提供写入接口。

验证 schema_version、analysis_version、配置类型/指纹、analysis_id；真实结果同时验证源 run_id、坐标语义、城市原点、时间范围、帧/事件/订单摘要、算法/协议版本、最后序号，并对只读载入的原始轨迹和断点重新计算输入指纹。这里只计算指纹，**不执行冲突检测或调度**。

输入适配器使用 SQLite `mode=ro`、query_only 和一致性事务。拒绝未收尾或明确不完整档案。`saved_at` 只作元信息，不对齐轨迹；三处保存元信息不一致时拒绝分析。既有 saved_at 收尾根因和修复继续独立保留，本轮不修改持久化。

真实来源：`logs/stage3-0-5-1-20261027-01/pruned/{conflicts,source}.json`；run ID `5926580e52e04d8ab95127dc653a6022`；输入指纹 `c35127787906357abee921b928863f0d89a4f4990d6d26ec5d22e0370616eef7`。原始场景20机/120单，1,291帧、10,261事件、121任务尝试。

## 4. 零事件、未知区间和三维证据

真实档案显示：已分析，版本 historical-proximity-v1，H≤100m 且 V≤30m，接近事件0，unknown记录15,077、设备对时间3.66%。保留“无法据此证明所有轨迹安全”的提示，不使用“全部安全”结论。unknown按原始范围、设备对和原因分页显示，没有地图推测位置；极小浮点区间显示原因，原始完整数值仍在文件中。

有可靠位置证据时，点击事件暂停回放并跳转最小距离时刻，选中设备在事件区间内放大高亮。EN​​U位置使用结果配置原点，经 Cesium eastNorthUpToFixedFrame 转为 ECEF；没有把局部米坐标当经纬度。标记只在最小距离证据时刻显示，其他时间不把该证据伪装成当前位置。原始真实航线和回放前后轨迹仍保留。

两个证据点和连接线使用固定独立 ID，不反复创建真实无人机。切换选择、退出演示或退出回放时删除证据对象；清理时恢复选择前相机视角。缺少有限坐标或原始 bracket 时不绘制证据。原始位置、时间和任务字段可在面板展开复核。

合成模式读取 `synthetic-positive.json`，单独 ID `synthetic-test`，必须含合成标识，不读取或写入真实运行。它是**静态检测证据演示层**，不是新建合成配送运行，也不伪造真实档案轨迹。面板和地图均显示“合成测试，不属于该历史实验”。A/B在4.5–5.5秒接近，最小距离时刻5秒，H/V/3D均0；两个独立对象同处 ECEF `(6378237,0,0)`，分别以外圈与内点表达重合。两个ID与坐标已经读取 Cesium 实体核验，没有为了分开图标移动真实坐标。

## 5. 隔离环境与浏览器验收

起始检查5177/8004均未监听。没有操作8001、8002或重启8003、8004。使用获任务授权的新隔离环境：**5178 → 8005**。通过 SQLite backup 只读复制旧 browser.sqlite3 到 `logs/stage3-0-5-2-20261028-01/browser.sqlite3`。临时 Vite 配置在该日志目录，不改原代理或环境文件。服务进程只设置临时 MOZI_DELIVERY_DB。首次前端启动遇到本机Node路径及临时配置相对路径错误，修正后正常启动；不是策略拒绝，没有绕过审批。

本轮后端曾仅对自己启动的8005重启一次以加载禁止缓存响应头，未操作任何既有服务。当前端口和PID记录在 pids.json，保留新隔离环境供复查。

前端代理、8005与当前源码的后端/算法指纹一致：`278079e8d64ec39bb580c7555e4559899e056d92618df0e70e540797059d7680`。完整文件指纹和捕获时间见 builds.json；新增前端文件由当前Vite读取并经构建验证，不能把后端摘要称为全部前端文件哈希。

浏览器：Headless Chrome156，Windows，桌面1254×620；窄屏390×844。实际使用 agent-browser 操作现有入口、历史详情和回放，不仅检查单元测试。

| 检查 | 结果与证据 |
|---|---|
| 真实零事件与3.66% unknown | 通过，zero-accepted.png、browser-load.json |
| 实际三维机队 | 通过，Cesium D01–D20 共20个唯一实体；cesium-proof.json |
| 合成事件定位 | 通过，时间5.0秒，两个同坐标证据点与线共3个对象；synthetic-final.png、cesium-proof.json |
| 时间轴定位 | 通过，100/500/1000秒实际输出一致；interactions.json |
| 暂停冻结、播放恢复 | 通过，恢复后推进到1000.4秒，暂停500ms后仍为1000.4秒 |
| 1×/2×/4×、单步、历史事件定位 | 通过，controls.json；原时钟全套自动化回归也通过 |
| 重复演示清理 | 通过，三轮对象数均3→0；entity-cleanup.json |
| 重复进入回放 | 多次重新加载后均一个回放canvas；load-repeat/final-load/accepted-load.json；未作长期泄漏结论 |
| 窄屏 | 390px下文档和对话框scrollWidth均390，没有横向溢出；narrow.png/json |
| 浏览器运行错误 | browser-errors.txt未记录页面异常。工具期间的选择器/脚本语法错误已修正，不属于产品运行错误 |

截图和全部原始证据：`logs/stage3-0-5-2-20261028-01/`。

## 6. 性能测量与局限

计时使用浏览器 performance.now，加载终点为回放存在且分析已完成（25ms轮询），并非严格的第一帧呈现时间。Long Tasks 使用 PerformanceObserver，仅统计窗口内主线程任务，不含完整调用栈。

| 观测 | 实测 |
|---|---|
| 中间串行加载版本复进 | 17,076.3ms；2个长任务，总222ms、最长115ms |
| 改为并行加载后一次 | 15,086.0ms；2个长任务，总188ms、最长96ms |
| 最终禁止缓存版本一次 | 19,002.5ms；2个长任务，总169ms、最长88ms |
| 三次时间轴输入→两次rAF后的显示确认 | 62.9/53.4/37.7ms，中位53.4ms；目标输出全部正确 |

时间轴数值包含等待两次rAF，不能与以前不同测量方法的18.7ms直接比较。中间版本数据保留，不将15秒较快结果选择性当作最终结果。最终一次仍约19秒，不能宣称加载性能无退化或已解决；需后续在相同机器负载、缓存状态和版本下进行配对研究。未测物理显示器FPS、GPU内存或长期浏览器泄漏。没有通过减少轨迹、事件或采样来改善数字。

## 7. 自动化及不变性

本轮最终执行：

- 后端新增9项针对性测试通过；全部 **422项通过，61.023秒**。
- 前端新增4项；全部 **115项通过**。
- `npm --prefix frontend run build` 通过（含TypeScript），`run lint`通过，只有ScenarioWorkbench.tsx:77、145原有两条警告。
- 初次新增HTTP测试误用了当前环境缺少httpx2的TestClient，出现1项错误；改为直接调用ASGI应用，不新增依赖，随后9项及422项全量重新运行通过。保留 backend-tests-first-failure.txt。

命令：

```powershell
$env:PYTHONPATH='E:\mozi;E:\mozi\backend'
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_conflict_analysis_api -v
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend run lint
```

新增测试核对正常/缺失/损坏结果、配置和版本/输入不匹配、越界路径、禁止缓存及GET只读、真实零事件与unknown、合成隔离、证据缺坐标、15,077条记录分页不丢失。原正常/故障回放、恢复及导出测试均包含在本轮全量回归；没有将上轮结果冒充本轮执行。

保护核验：158个既有SQLite文件及原环境/代理两文件（共160个）的SHA-256均未改变；另与上阶段六个环境/代理文件摘要核对一致。对隔离副本重复请求分析后数据库文件SHA仍为 `4d1dd42cc4de1f2303c8d90c107e8a76480bd55ca118ebe48b6414ad5d10edb7`。没有新建配送运行、注入故障、更新原始事件或实验。详见 protected-before.json、protection.json。

## 8. 结论与遗留风险

只读查询、零事件/unknown展示、合成证据层、时间定位、对象清理及现有回放兼容已通过本轮功能验收。性能仍保留加载15–19秒波动与长任务，**没有取得严格同条件的改动前后配对基线，因此“大规模性能不退化”尚不能做完整结论**。

本地 catalog 只登记了本次真实结果和合成夹具，其他实验正确显示尚未分析；部署须明确带上分析文件，未来可独立设计受控分析登记流程。未验证真实档案中的正冲突（该档案为0事件），正例视觉使用明确隔离的合成证据，不声称是真实历史风险。

saved_at收尾时序继续作为独立风险，没有静默修复或忽略不可靠输入。本轮没有开发自动避让、实时控制或AI Agent。下一阶段保持原定 **3.0.5.3：冲突检测质量与性能评估**，优先建立覆盖率、正例质量和严格配对性能基线；本轮没有提前实施该阶段。
