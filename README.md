# MOZI 低空配送履约与仿真平台

MOZI 把配送运行中心、调度工作台和 SkyMind 三维仿真放在同一个本机入口。调度员可以从订单出发，比较不同机队与策略的效果，运行三维仿真，再带着结果回到原单。顾客、商家、配送方和站员继续使用原有履约流程。

阅读[系统架构](docs/architecture.md)了解模块分工、订单状态和存档机制。[业务术语](GLOSSARY.md)解释到站、交接、核验和仿真运行的区别。

第五阶段的[城市环境与规模验证](docs/stage5-urban-validation.md)记录了真实建筑样本下的持续投单试验。可在本地浏览器打开[交互报告](experiments/urban_results/phase5-01/index.html)，切换机队、负载、城市约束和冲突检查方式。离线测试范围与在线容量分开记录。

## 启动统一平台

已安装依赖的 Windows 项目可以双击[启动MOZI.cmd](启动MOZI.cmd)。也可在仓库根目录运行下面的命令，然后打开[配送运行中心](http://127.0.0.1:18081/)。

同一侧栏可以直接进入[调度总览](http://127.0.0.1:18081/dispatch)、[实时配送](http://127.0.0.1:18081/sky#delivery)和[指挥总览](http://127.0.0.1:18081/sky#overview)。点顶栏的「快速跳转」或按 Ctrl + K 搜索页面。展开地图后按 Esc 收起。详见[导航、地图和快捷键](docs/mozi-platform.md#导航地图和快捷键)。

```powershell
backend\.venv\Scripts\python.exe scripts\start-mozi.py
```

首次安装需要 Python 3.11、Node.js 22.12 或更高版本及 npm。按需创建虚拟环境并安装依赖。

```powershell
py -3.11 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt -r backend\fulfillment\requirements.txt
npm.cmd ci --prefix frontend
```

1. 运行中心显示履约库的积压、执行中订单、可用设备、站点占用和未结异常。没有可用订单时，默认展示三笔深圳示例，示例不会写入业务队列。
2. 在[调度工作台](http://127.0.0.1:18081/dispatch#tasks)选择「三维推演」，或在运行中心勾选 1 到 8 笔订单。「当前调度」核算剩余单程，接货前可试选替代设备。「连续调度」根据当前设备、通道及站位推演多趟配送、返航、按需充电和后续派单。「虚拟试算」可另设机队与速度。无业务订单时点「多轮示例」可以用一架飞机跑三趟。
3. 点击「在 SkyMind 中打开」保存一个待启动实例，再点「启动配送」。可暂停、加速、切换地图和查看历史。点「返回原单」可核对订单状态和推演摘要。多笔订单可选定其中一笔返回。
4. 在「近期联动推演」复用参数重新计算。订单已变更时按最新状态复核，旧实验保留原样。观察员和协作工作台保留[独立身份入口](http://127.0.0.1:18081/?roles)。

联合入口使用本机试用身份，仅监听 `127.0.0.1`，不要将其代理到公网。它沿用履约库，在 `data/platform-simulation.sqlite3` 单独保存仿真，关闭 PX4。虚拟机队、合成航线与时限结果仅用于比较。推演不下发飞控指令，不占用业务设备或站位。运行中按 Ctrl+C 可停止服务，数据库和实验记录会保留。若已有独立履约服务占用 18081，请先停止它，或为隔离环境指定其他数据库与 `--port 18082`。

试试动态插单。在「多轮示例」进入 SkyMind，启动后等第一笔普通单排队，点「暂停运行」，选「加急」并点「追加仿真单」。继续运行后，观察首趟返站、充电、第二趟优先派出加急单和最终返站。具体操作与限制见[联动推演指南](docs/mozi-platform.md#连续调度与动态插单)。

在运行中心点「协同示例」，可用两架设备把三笔订单合成两趟。点排班中的合送或错峰色块可以查看航线和交付顺序。在 SkyMind 暂停运行，展开「故障演练」，观察取货前的自动改派和取货后的人工复核。业务订单也可开启「双单合送与错峰」，由调度员主动同步新的待派单。详见[协同调度](docs/mozi-platform.md#协同调度)。

在运行中心点「城市航网」，可用 3 架飞机和 6 笔轻重不同的订单对比同一轮的两种派单结果。进入 SkyMind 启动配送，选择一条在飞航段并点「封闭航段」，查看哪些飞机需要绕行、返站时间改变多少。点「恢复航段」可重新评估路线。详见[城市航网与途中改线](docs/mozi-platform.md#城市航网与途中改线)。

## 三端配送联调

[客户微信小程序](wechat-client)、协作工作台和调度工作台共用[履约服务](backend/fulfillment)。统一平台已提供本机小程序接口，无需重复启动履约服务。按[三端联调说明](docs/fulfillment-phase1.md)构建小程序，也可以只运行履约服务。运行 `backend\.venv\Scripts\python.exe scripts/check-fulfillment.py` 可在临时数据库验证下单、取消、配送、坐标上报、站点核验与售后答复。加 `--https` 可使用临时证书验证 HTTPS，微信登录使用模拟响应。真机接入和账号管理见同一份说明。

## 启动 SkyMind 仿真

### 独立预览

安装依赖后，在 Windows 项目根目录运行下面的命令，再打开[本机预览](http://127.0.0.1:5175/)。当 8001 上已有其他版本的服务时，这个入口可以直接验证当前源码。

```powershell
backend\.venv\Scripts\python.exe scripts\preview-skymind.py
```

每次启动都会用项目已安装的 Vite 构建临时页面，页面、API 和实时连接共用一个本机端口。可用 `--port 5185` 指定其他端口。预览关闭 PX4 桥接，实验写入独立的 `data/skymind-preview.sqlite3`。按 Ctrl+C 停止，临时页面会清理，预览实验会保留。

### 开发环境

需要前端热更新或使用原有实验库时，在项目根目录启动开发服务。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/Start-SkyMind.ps1
```

打开脚本输出地址，默认 http://127.0.0.1:5174/ 。首次安装、端口占用和源码不一致的处理见[启动说明](docs/graduation-startup.md)。脚本不会结束不属于它管理的服务。

## 使用与毕设材料

- [交付材料索引](docs/graduation-delivery-index.md)：论文内容稿、答辩材料、演示视频和证据。
- [配送方案实验室](docs/delivery-scenario-workbench.md)：地图建场景、保存、比较、回放与导出。
- [最终验证记录](docs/graduation-final-verification.md)：代码确认、实际运行与未验证项。
- [研究方案](docs/graduation-research-plan.md)、[模型与算法](docs/graduation-model-and-algorithms.md)、[批量复现](docs/graduation-batch-guide.md)。

前端 React / TypeScript / Cesium，后端 FastAPI / SQLite，算法 Python。实时配送与实验比较共用运行引擎。默认比较完整往返距离优先、就近取货；可选第三策略“距离容差内早送达”。

## 回归检查

安装后端和两个客户端的依赖后，在项目根目录运行以下命令。脚本按组运行 Python 测试，再检查工作台、小程序、HTTP 联调以及 SkyMind 前端的测试、静态检查和生产构建。任何一项失败都会返回非零退出码。

```powershell
backend\.venv\Scripts\python.exe scripts\check-mozi.py
```

加 `--https` 可补测临时证书下的 HTTPS 链路。若 OpenSSL 不在搜索路径中，追加 `--openssl "完整路径\openssl.exe"`。联调用临时数据库和模拟微信响应。真机登录、实际航线和真实配送效果仍需单独验收。

### 浏览器验收

本机安装 Chrome 后，首次运行用下面的第一条命令安装独立的 Playwright 依赖。第二条命令会在回归检查与生产构建通过后，启动临时服务验证两个工作台和 SkyMind。使用其他 Chromium 可执行文件时，先把完整路径写入环境变量 `MOZI_BROWSER_PATH`。

```powershell
npm.cmd ci --prefix scripts/browser
backend\.venv\Scripts\python.exe scripts\check-mozi.py --https --browser
```

只检查统一平台可用 `--platform-only`，脚本会自行构建页面。已有新构建的 `frontend/dist` 时，也可以重跑全部浏览器流程。截图输出目录必须是新路径，省略 `--screenshots` 就不会写入截图。

```powershell
backend\.venv\Scripts\python.exe scripts\check-browser.py --platform-only
backend\.venv\Scripts\python.exe scripts\check-browser.py --screenshots outputs\browser-check-01
```

浏览器检查会在本机随机端口使用临时数据库，关闭 PX4 桥接并拦截页面发出的外部 HTTP 请求。顾客通过本机 API 下单，商家、配送员、观察员、调度员和站员分别用独立浏览器会话操作。仿真部分验证实时连接、派单、场景导入导出、切换实验和历史回放。测试结束后临时服务和数据库自动清理。
