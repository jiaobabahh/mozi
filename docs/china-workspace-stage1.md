# 中国区域三维工作台：第一阶段交付记录

日期：2026-10-24。范围为前端地图稳定性与界面，不修改后端、调度算法、环境文件或密钥。

## 检查确认

- `main.tsx` 挂载 `App.tsx`，默认展示 `ChinaDeliveryEntry`。城市卡片与投影标记选择城市，再进入 `DeliverySimulation`。
- 指挥总览使用 `CesiumViewer`；算法实验的拖拽编辑和回放使用 `ScenarioWorkbench → ScenarioMap`。
- 遥测由 `telemetryStore` 连接 WebSocket；React 面板订阅节流后的数据，Cesium 保留直接更新位置的通道。
- 实时配送沿用后端统一时钟、运行状态轮询和计划版本；前端修改只增加显示信息与相机操作。
- 实际环境字段是 `VITE_TIANDITU_TOKEN`。代码没有读取 `VITE_TIANDITU_KEY`。只检查字段名，不记录密钥值。
- 保留城市选择、模型/设备实体、任务航线、绕障图形、配送动画、策略选择、运行控制、编辑器和回放入口。

## 本轮变更

- 新增 `mapWorkspace.ts`：共用中国区域相机视角、宽松浏览边界、缩放范围和 WebGL 初始化失败保护。
- 中国视角以大陆及沿海城市为中心。浏览边界是宽松矩形，跟随实体和编辑拖动期间不强制纠正相机；不会裁切地球，也不代表法定国界或飞行许可范围。
- 底图统一使用现有天地图配置；无配置时使用 OpenStreetMap。连续瓦片错误或首次加载长时间未完成时回退，最终保留 Cesium 随包提供的 Natural Earth 基础图。
- 加载状态、备用图和本地基础图均有明确提示；本地资源也失败时说明原因。卸载时清理相机、瓦片监听和计时器。
- 中国入口延续深蓝与青色设计。业务地图只调整影像明暗与饱和度，不改无人机材质与航线坐标。
- 配送页改为有独立空间的地图与单侧栏，窄屏上下排列；新增实际机队数、待送达、已送达、未派出概览，以及最新事件入口和机队详情。
- 空场景说明如何创建运行；缺少 WebGL 时保留城市选择与配送控制，并提示开启硬件加速。

## 修改文件

前端：

- `frontend/src/services/mapWorkspace.ts`（新增）
- `frontend/src/services/basemap.ts`
- `frontend/src/components/ChinaDeliveryEntry.tsx`
- `frontend/src/components/ChinaDeliveryEntry.css`
- `frontend/src/components/CesiumViewer.tsx`
- `frontend/src/components/ScenarioMap.tsx`
- `frontend/src/components/DeliverySimulation.tsx`
- `frontend/src/components/DeliverySimulation.css`
- `frontend/src/components/LiveDeliveryControls.tsx`
- `frontend/src/App.tsx`
- `frontend/src/App.css`

测试：`frontend/tests/basemap.test.mjs`、新增 `frontend/tests/mapWorkspace.test.mjs`。

## 执行命令及结果

```powershell
npm --prefix frontend run build
npm --prefix frontend run lint
npm --prefix frontend test
```

- 构建与 TypeScript：通过。
- 前端测试：52 项通过（修改前为 46 项）。新增相机边界、跟随避让、全局复位、瓦片进度、超时回退、本地资源失败与监听清理验证。
- Lint：退出码 0。保留 `ScenarioWorkbench.tsx` 第 77、145 行的两条既有 `react(set-state-in-effect)` 警告。

后端原始 discovery 命令存在历史模块路径问题：`test_simulator` 直接导入 `simulator`。添加本次进程的搜索路径后，153 项全部通过：

```powershell
$previousPythonPath = $env:PYTHONPATH
try {
  $env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
  backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -q
} finally {
  $env:PYTHONPATH = $previousPythonPath
}
```

## 实际运行验证

- 中国入口默认使用 3D 模式（`SceneMode = 3`）。选城市后点击全国视角，实测镜头回到约东经 104°、北纬 34.53°。
- 首页和配送页在 390、760、1280、1920px 下均无文档横向溢出，地图和侧栏矩形不重叠。
- 指挥页可以定位机队、点击任务显示飞行器详情，并返回中国全局。
- 主动阻断天地图和 OpenStreetMap 瓦片：首页、配送页、实验编辑页保留本地地图并显示降级提示。
- 正常底图路径补充验证：访问 `http://127.0.0.1:5173/` 后，确认底图模式为 `tianditu`、116 个天地图资源请求完成、加载提示隐藏，并截图确认显示。首次 `localhost` 浏览器会话出现了备用图回退，未据此判断密钥失效。
- 在独立测试浏览器禁用 WebGL：首页显示不可用原因，仍可选择城市、进入配送页和切换派单策略。
- 现有 5173/8001 组合中创建 12 单运行：启动后位置变化，暂停时钟稳定，继续推进，结束后为 STOPPED。此测试记录已结束。
- 因现有 8001 的后端运行快照与 E 盘源码指纹不同，另开 5175/8002 和独立 SQLite 验证 E 盘同源集成，未重启或替换现有服务。
- 隔离验收确认源码指纹一致；通过界面选择 nearest 策略、创建 3 单，检查到 4 个无人机实体、3 条航线；READY → RUNNING → PAUSED → RUNNING → STOPPED 全流程通过。暂停时间相等，继续后推进。测试运行已结束，临时服务在验收后关闭。

截图、构建输出及运行证据保存在 `logs/stage1-stabilization/`；其中 `isolated-runtime-proof.json` 为同源运行验证结果。临时 Vite 配置仅用于隔离验收，没有改动正式代理或环境文件。

## 未解决及未验证

- `localhost` 首次测试与 `127.0.0.1` 后续测试的底图请求表现不同，尚未定位网络、缓存或服务端响应差异的具体原因。天地图成功路径与备用/本地回退路径均已验证。
- 8001 现有运行快照与 E 盘源码不同。本轮保留它，未迁移另一副本的数据库或接管已有实例；5173 正式代理仍指向原有 8001。
- 后端默认测试 discovery 的模块路径问题、两条原有 lint 警告未在本轮修改。
- 未进行长时间压力测试、完整浏览器矩阵、真机或真实地形/建筑验证；模型仍是现有合成仿真。
