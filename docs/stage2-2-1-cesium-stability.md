# 阶段 2.2.1：Cesium 三维渲染稳定性

日期：2026-10-24。结论：已修复本次图像解码故障，现有三维工作台通过下列分项浏览器验收。按最新要求重新完成的十项验收见第 8 节，本轮未重复修改已正常工作的产品代码。全部配送和应急动作仍是软件仿真。

## 1. 环境核验

修改前、验收后均检查真实进程、Vite 代理与后端来源：

| 项目 | 实际环境 |
| --- | --- |
| 前端 | `http://127.0.0.1:5175/`，PID 54416 |
| 前端启动 | 从 `E:\mozi` 执行 `node frontend/node_modules/vite/bin/vite.js --config logs/stage2-1/vite-verification.config.mts` |
| Vite root / 代理 | `E:/mozi/frontend`；`/api`、`/ws/telemetry` → `127.0.0.1:8002` |
| 后端 | 8002，PID 45632，`logs/stage2-2/run_isolated_backend.py` |
| 独立数据库 | 原 `E:\mozi\logs\stage2-2\verification.sqlite3`，未替换、迁移或清空；验收只新增测试运行 |
| 8001 | 前后监听 PID 均为 28160；未操作、覆盖或接管，也未用于验收 |

本地 `python -m backend.build_info`、8002 `/api/build` 与 5175 代理 `/api/build` 的源码指纹一致：

```text
63b913ff3d68f8653b1e4aeeac7739997b61a0abc3c1fc18bc7f19188d2dd873
```

未修改环境变量文件、天地图密钥或后端。Vite 自动重载配置后继续使用同一 5175 进程。

## 2. 根因与修复前证据

实际阅读了 `CesiumViewer.tsx`、`ScenarioMap.tsx`、`basemap.ts`、`mapWorkspace.ts`，以及 `DeliverySimulation.tsx`、`ChinaDeliveryEntry.tsx`、标签布局、Vite 配置与所安装的 Cesium/插件源码。

根因是 **vite-plugin-cesium 的静态资源路径依赖启动工作目录**。其默认 `cesiumBuildRootPath=node_modules/cesium/Build` 由静态文件中间件相对 `process.cwd()` 解析。可信服务器从仓库根目录启动，依赖实际安装在 `frontend/node_modules`，中间件找不到资源后继续交给 Vite SPA 回退，返回首页 HTML。

在真实浏览器复现：

```text
An error occurred while rendering. Rendering has stopped.
InvalidStateError: The source image could not be decoded.
```

资源响应并非正常图片或 JSON：

| 5175 资源路径 | 修复前响应 | 修复后响应 |
| --- | --- | --- |
| `/cesium/Assets/Images/ion-credit.png` | 200，text/html，728 字节，`<!doctype html>` | 200，image/png，6028 字节，138×28 解码成功 |
| `/cesium/Assets/Textures/NaturalEarthII/0/0/0.jpg` | 同上 | 200，image/jpeg，12067 字节，256×256 解码成功 |
| `/cesium/Assets/Textures/SkyBox/tycho2t3_80_px.jpg` | 同上 | 200，image/jpeg，122746 字节，1024×1024 解码成功 |
| `/cesium/Assets/approximateTerrainHeights.json` | 同上 | 200，application/json，299471 字节 |
| `/cesium/Widgets/widgets.css` | 同上 | 200，text/css，30710 字节 |

天空盒的直接故障链路也已核对：默认 SkyBox 经 `loadCubeMap` 请求六张纹理；`CubeMapPanorama` 将图像异步加载错误保留，并在下一帧 update 抛出；`CesiumWidget` 随后停止默认渲染循环。这解释了阻断天地图后仍然报错的现象。地图库自身的天空盒纹理、基础图、CSS、JSON 和 Worker 都受资源目录错误影响。

还做了独立因果实验：在另一个专用浏览器会话中，只把天空盒 `tycho2t3_80_px.jpg` 替换为 HTML 响应，其他本地地图仍返回 image/jpeg，便再次出现同样的 InvalidStateError。随后移除拦截并关闭该会话。证据在 `skybox-causality.json`。

修复后的天地图 vec/cva 实际请求均返回 200、image/png，可解码为 256×256。WMTS 使用 `_w`、`TILEMATRIXSET=w` 和 Cesium WebMercator 索引；实际街道位置与机队坐标一致。本次故障未发现来自天地图数据、无人机外部模型或不正确的 WMTS 坐标配置。

所有含 `tk` 的证据 URL 均将值替换为 `[REDACTED]`，未记录密钥正文。

## 3. 最小修改

| 文件 | 原因与改动 |
| --- | --- |
| `frontend/vite.config.ts` | 以 `fileURLToPath(new URL(..., import.meta.url))` 为插件提供绝对 `cesiumBuildRootPath` 和 `cesiumBuildPath`；与启动目录无关，开发服务与构建资源复制均指向真实安装位置 |
| `frontend/tests/cesiumAssets.test.mjs` | 新增回归测试：切到仓库根目录，通过真实静态中间件 HTTP 请求 PNG/JPEG、天空盒、本地图、CSS、JSON、Worker，检查状态、MIME 和文件签名 |
| `docs/stage2-2-1-cesium-stability.md` | 本记录 |

`logs/stage2-2-1/` 是验收证据及浏览器只读观测脚本，不属于产品代码。

不需要改写 Viewer、配送算法、故障注入、订单状态机、布局或底图协议。没有关闭天空盒、隐藏错误面板、关闭渲染错误报告或用全局异常捕获掩盖故障。现有中国区域视角与复位函数保持原样。

## 4. 底图与生命周期检查

原机制保留：天地图优先 → OpenStreetMap → 本地 Natural Earth。未配置密钥时沿用原 OSM 起点。本轮没有调整图层顺序或密钥配置。

`basemap.ts` 已将瓦片错误的 `retry` 设为 false，累计三次失败切换在线来源；在线尝试有 20 秒超时，最终保留本地基础图。回退不重新初始化 Viewer。清理函数移除进度/错误/相机监听，清除定时器并释放图层，异步回退检查 disposed。

检查各页面的 effect 清理，原代码已清理初始相机、标签布局、地图配置和 Viewer。场景编辑器还会恢复拖动中的相机控制，清理 Pointer/键盘/blur 监听和动画帧。未发现需要额外修复的重复初始化路径，因此没有做生命周期重构。

浏览器经过中国入口、配送、总览、编辑器及多次返回，观测到的旧 Viewer 全部已销毁，仅当前 Viewer 存活；当前画布始终为 1。两次进入同一编辑器的监听数量一致：preRender 1、postRender 3、moveEnd 1、实体 collectionChanged 10（含 Cesium 自身和本次诊断监听）。不能据此证明所有长期内存场景，但未出现本次路径中的持续累积。

## 5. 分项浏览器验收

使用 agent-browser 独立会话操作真实 5175 页面；对 Cesium Viewer 引用和实体只读观测，未注入替代地图或伪造订单结果。截图与实际帧数/位置分开记录。

| 验收项 | 实际结果 |
| --- | --- |
| 中国区域默认视角 | 通过；SCENE3D，天地图图层完成加载，无错误面板 |
| 返回中国全局 | 通过；配送页复位后中心约 104°E、34.53°N，高度约 6464 公里 |
| 天地图底图及中文注记 | 通过；抽查 vec/cva 的真实 200 PNG 响应和图像尺寸；多个页面、视角无持续解码错误 |
| 无人机三维显示 | 通过现有能力：总览的 4 个 Cesium 盒状几何体与定位点正常；配送页 4 个带真实高度的定位点正常 |
| 航线 | 通过；可见 polyline 有实际三维路线点，起送点及模拟障碍可见；应急失败后取消路线隐藏 |
| 开始后持续移动 | 通过；两次观测间实体世界坐标移动约 140.00 米，同时完成 94 个渲染帧 |
| 暂停冻结 | 通过；第 10.78 仿真秒暂停，间隔 800ms 的实体坐标和后端时间一致，故障仍为 PENDING |
| 继续运行 | 通过；恢复移动并于第 30 秒触发已安排故障 |
| 模拟故障三维一致 | 通过；实体高度约 106.88 米，与后端差值小于 0.1 米；恢复后又下降约 20.64 米，取消航线隐藏，机队显示模拟应急下降 |
| 故障后自然结束 | 通过；第 60 秒结束，失败 1、送达 0；位置与时间冻结，无新渲染错误 |
| 正常配送自然结束 | 通过；另一运行在第 871.744628 秒返站结束，送达 1、失败 0 |
| 单独阻断天地图 | 通过；OSM 完成加载，真实瓦片 200 image/png、256×256 |
| 阻断全部在线底图 | 通过；Natural Earth 完成加载并清楚提示缺少街道细节；离线底图下飞机移动约 342.73 米，路线显示，正常订单最终送达 |
| 单张无效瓦片 | 通过；将本地 `/0/1/0.jpg` 替换为 200 无效图像响应，解码确实拒绝；场景仍完成 116 帧、无 renderError/错误面板，观察期无新增重复请求 |
| 场景编辑器 | 通过；18 个场景实体存在，额外观察完成 72 帧，无渲染错误 |

自然结束停止的是业务位置和仿真推进；渲染循环继续，以便用户缩放、旋转地图，这不等同于无人机仍在飞行。

关于“模型”的边界：原项目总览使用 Cesium box 几何体，配送页使用三维坐标点，不是精细 glTF 机型。本轮验证并保留这些真实实现，没有把定位点声称为新增的精细无人机模型，也没有引入外部机模资源。

最后已移除所有测试网络拦截并重新加载，重新进入配送页确认：天地图模式、SCENE3D、渲染循环运行、错误面板为 0。清理 Console 后未出现新的控制台错误。

## 6. 回归检查

| 命令 | 实际结果 |
| --- | --- |
| `npm --prefix frontend run build` | 通过，包含 `tsc -b`，无 TypeScript 编译错误 |
| `npm --prefix frontend run lint` | 通过，退出码 0；原 `ScenarioWorkbench.tsx:77,145` 两条 `react(set-state-in-effect)` 警告仍在，无新增警告 |
| `npm --prefix frontend test` | 58/58 通过，新增静态资源回归 1 项 |
| 后端完整 unittest | 196/196 通过，包含阶段 2.1 和 2.2 测试 |

后端运行命令：

```powershell
$previousPythonPath = $env:PYTHONPATH
try {
  $env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
  backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -q
} finally {
  $env:PYTHONPATH = $previousPythonPath
}
```

单独验证启动目录回归：

```powershell
node --test frontend/tests/cesiumAssets.test.mjs
```

构建后还核验了 dist 中图片、天空盒、自然地球、JSON、CSS、Worker 六类代表资源，均与已安装 Cesium 的构建资源逐字节一致。生产部署服务器本身未上线验收。

## 7. 证据与剩余边界

证据目录：`logs/stage2-2-1/`。

- 根因：`console-before.txt`、`resource-probes-before.json`、`skybox-causality.json`。
- 修复后资源：`resource-probes-after.json`、`tianditu-state.json`、`build-assets.json`。
- 实际场景及状态：`browser-complete-proof.json`、`final-online-proof.json`、`final-delivery-proof.json`、`environment.json`。
- 截图：`china-final.png`、`delivery-flight.png`、`aircraft-geometry.png`、`emergency-3d.png`、`terminal-3d.png`、`backup-osm.png`、`offline-natural-earth.png`、`invalid-tile-survives.png`、`editor-3d.png`。
- 自动检查：`build.txt`、`lint.txt`、`frontend-test.txt`、`backend-test.txt`。

本轮已达到**现有项目能力范围内的完整三维仿真验收标准**，不再受本次资源路径造成的解码错误阻塞。地图、既有几何体/定位点、航线和动画均分别验证。

保留的限制：在线来源仍依赖网络、密钥有效性及服务商可用性；回退后的本地低分辨率地图没有街道细节。若发布时遗漏整个 Cesium 静态资源目录，天空盒等关键资源损坏仍可能触发 Cesium 的致命加载错误，应保留新增回归并检查部署资产。本轮只验证当前 Chromium/GPU 和当前工作区，未覆盖所有浏览器、GPU、长时压力和真实地形；没有新增精细机模，也没有验证真实飞行安全或真机执行。

## 8. 按十项清单重新验收（2026-10-24）

本节是一次新的实际运行记录，没有将上轮结果直接作为本轮通过依据。使用 agent-browser 独立 Chromium 会话 `mozi-221-accept`，页面为真实 `http://127.0.0.1:5175/`，1600×1000 视口。没有控制用户已打开的浏览器标签。

### 8.1 代码与来源复核

再次阅读指定的 Vite 配置、CesiumViewer、ScenarioMap、basemap、mapWorkspace 和本交付记录。绝对 Cesium 资源路径仍有效；真实 5175 响应中的图片、天空盒、JSON 和 Worker 返回正确类型，没有再落入 HTML 页面回退。代码原有地图初始化和卸载逻辑保持正常。

5175 代理仍为 8002。前端 PID 54416、后端 PID 45632，本地源码与两个来源接口的指纹仍为本记录第 1 节的 `63b913ff…d2dd873`。8001 PID 28160 未改变，本轮没有向它发起验收或操作。独立数据库路径未替换，只通过已有运行接口创建了本轮测试实例，没有改数据库结构、配送算法或订单状态机。

### 8.2 最终验收表

结果仅使用“通过／未通过／未验证”；本次指定的十项均已实测通过。

| 序号 | 验收项 | 结果 | 本轮实际证据 |
| --- | --- | --- | --- |
| 1 | Cesium 地球与中国区域地图 | 通过 | SCENE3D、地球图层完成加载；相机中心约 104°E、34.53°N；无渲染错误面板 |
| 2 | 天地图显示，无持续解码错误 | 通过 | vec/cva 实际响应均为 200 image/png、256×256；后续配送和三维视角操作无 renderError。沿用现有矢量栅格底图及中文注记，没有更换为卫星影像 |
| 3 | 无人机三维对象显示 | 通过 | 配送页 4 个可见三维定位点；总览另外核对 4 个原有盒状几何体，实际截图可见 |
| 4 | 高度、位置与数据一致 | 通过 | 对全部无人机将 Cesium 实体位置转换为经纬高，与真实运行快照逐个比对；校验阈值 0.02 米，全部满足。该误差是软件坐标转换校验，不代表现实定位精度 |
| 5 | 配送航线正确显示 | 通过 | 可见 polyline 含 8 个顶点，与该订单后端 timeline 逐点匹配，校验阈值 0.02 米；截图同时显示取送点和模拟障碍 |
| 6 | 开始后沿航线移动 | 通过 | 三次采样累计移动约 133.75 米；每个采样位置至当前规划航线的水平偏差均小于 0.1 米，渲染帧持续增加 |
| 7 | 暂停冻结、继续恢复 | 通过 | 第 17.66 仿真秒暂停，间隔 800ms 的实体坐标和运行时间不变；继续后移动约 87.72 米，并仍在航线上 |
| 8 | 故障时模拟应急过程 | 通过 | 第 30 秒触发故障；第 35.31 秒实体与后端高度均约 98.76 米，继续后实体下降约 21.84 米至约 76.92 米；失败任务航线隐藏，机队显示模拟应急下降 |
| 9 | 自然结束后时钟、位置冻结 | 通过 | 故障运行在第 60 秒自然结束，失败 1、送达 0；再次间隔 900ms 检查 UI 时钟、API 时间和实体坐标均不变。无故障订单还在第 871.744628 秒完成送达及返站，送达 1、失败 0，同样冻结 |
| 10 | 在线失效时备用、本地底图回退 | 通过 | 独立阻断天地图后，实际 OSM XHR 返回 200 image/png、256×256；再阻断全部在线地图，本地 JPEG 解码为 256×256，场景继续渲染。本地底图下无人机还沿航线移动约 579.37 米并正常完成订单 |

故障运行 ID：`a3bbaf4ce48047dc90ece9bbfab74edc`。无故障运行 ID：`763a8bb09582469ea94aa7f515c8587e`。对应输入、实体坐标、时间、指标及核验数据保存于本轮 `proof.json`。

渲染循环在自然结束后保留，以支持用户继续操作相机；停止更新的是业务仿真时间和无人机位置。没有通过停止整个渲染器来制造“动画已冻结”的假象。

备用底图采样曾出现“找不到资源计时条目”：调查发现 Performance Resource Timing 缓冲区已经达到 250 条上限，实际 Network 中已有大量成功的 OSM XHR。扩大诊断缓冲区并重新进入地图后，采集到 104 条 OSM 资源记录及正常图像响应，才将第 10 项记为通过。该问题属于验收采样器，不是产品故障；没有为此修改地图代码。过程保留在 `backup-investigation.json`、`osm-network-summary.json`。

所有测试拦截已清理。最终重新加载页面后确认天地图恢复、地球图层加载完成、渲染循环正常、错误面板为 0；没有留下强制离线配置。

### 8.3 本轮重新执行的回归检查

| 检查 | 结果 |
| --- | --- |
| `npm --prefix frontend run build` | 通过，含 TypeScript 编译 |
| `npm --prefix frontend run lint` | 退出码 0；只有原 `ScenarioWorkbench.tsx:77,145` 两条警告，无新增警告 |
| `npm --prefix frontend test` | 58/58 通过 |
| 后端完整 unittest，命令同第 6 节 | 196/196 通过，运行耗时约 10.63 秒 |

本轮没有修改任何产品源码或现有测试。修改文件为本交付文档；新增验收辅助脚本、日志和截图在 `logs/stage2-2-1/reacceptance-20261024/`。

### 8.4 浏览器证据与未验证范围

- 全部十项结果、位置匹配、航线采样、故障及正常终态：`proof.json`。
- 来源、进程与代理：`environment.json`；恢复在线后的场景和资源：`final-online.json`、`final-console.txt`。
- 截图：`china.png`、`ready-route.png`、`moving-route.png`、`emergency.png`、`terminal.png`、`overview-geometry.png`、`backup-osm.png`、`local-fallback.png`、`local-flight.png`。
- 实际 OSM 响应摘要：`osm-network-summary.json`；自动检查：`build.txt`、`lint.txt`、`frontend-test.txt`、`backend-test.txt`。

已检查本轮文本证据中的天地图 tk 参数，均已脱敏。已查看移动航线和倾斜三维应急截图，结合实体数据与 renderError 监听验收，没有用二维底图截图替代对象、航线和动画检查。

最终状态：**本轮指定的十项完整三维仿真验收通过，可以将阶段 2.2.1 在当前可信环境内标记为完成；没有开始阶段 2.3。**

未验证范围仍包括其他浏览器/GPU、长期压力与生产部署；本地兜底没有街道细节，在线数据仍依赖网络和服务商。既有几何体和定位点的验收不代表新增精细机模，也不代表真实飞行安全能力。
