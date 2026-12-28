# MOZI 系统架构

MOZI 默认通过[统一平台](mozi-platform.md)连接履约和 SkyMind。两个模块保留独立入口和 SQLite 存档格式。在统一入口下，调度员可以把履约订单快照送入仿真，回到订单查看实验摘要。履约操作只通过履约服务提交，实验只在仿真库推进。

| 环境 | 使用者与入口 | 后端入口与默认端口 | 数据来源 |
| --- | --- | --- | --- |
| 统一平台 | 运行中心、调度工作台、SkyMind、协作台与本机小程序 | `scripts/start-mozi.py`，本机 18081 | 履约库与 `data/platform-simulation.sqlite3` 分开 |
| 三端履约 | 微信小程序、协作台、调度台 | `backend.fulfillment.local`，本机 18081 | `MOZI_FULFILLMENT_DB`，默认 `data/fulfillment.sqlite3` |
| SkyMind | 指挥总览、实时配送、算法实验和评估 | `backend.main:app`，API 8001，开发前端 5174 | 模拟机队驻留内存，配送实验使用 `MOZI_DELIVERY_DB`，默认 `data/delivery.sqlite3` |

另有[独立预览](../README.md#独立预览)可在 5175 同时提供新构建的页面、HTTP API 和 WebSocket。该入口固定使用 `data/skymind-preview.sqlite3`，可与开发环境同时运行。

```mermaid
flowchart TB
  subgraph orders["三端履约"]
    wx["顾客小程序"] --> api["履约 API 与身份校验"]
    partner["商家、配送方、取餐站"] --> api
    desk["调度员、运维观察员"] --> api
    api --> query["工作台查询与角色视图"]
    api --> command["订单、调度、异常、设备上报"]
    query --> rules["订单动作规则"]
    command --> rules
    query --> live[("履约库")]
    command --> live
  end
  subgraph sky["SkyMind 仿真"]
    web["React 与 Cesium"] --> flight["指挥总览 API"]
    flight --> fleet["模拟机队与航路规划"]
    web --> runs["配送运行 API"]
    runs --> registry["运行实例管理"]
    registry --> runtime["仿真时钟与派单引擎"]
    registry --> db[("实验库")]
    web --> lab["场景与策略比较"]
    lab --> runtime
    lab --> db
  end
  hub["统一运行中心"] --> bridge["身份检查与订单快照"]
  desk --> hub
  bridge -->|只读订单、站位和设备| live
  bridge -->|虚拟机队与编号任务| registry
  db -->|仿真记录与结果| hub
  hub -->|按原单定位| desk
```

## 联动推演

- [统一应用](../backend/platform_app.py)组合履约扫描器和 SkyMind 检查点的生命周期。两个 HTTP 服务共用一个来源。工作台使用 `/assets`，SkyMind 使用 `/sky-assets` 和 `/cesium`。连接模拟机队前，服务检查本机地址、页面来源和会话。独立部署的履约服务不加载本机试用路由。
- [联动接口](../backend/platform_bridge.py)在只读事务中获取订单与资源。[履约预测](../backend/fulfillment/forecast.py)复用 `Planner`、当前航段上报、通道和耗电计算。[任务匹配](../backend/platform_decisions.py)按设备逐轮更新至多 256 个任务子集，每个子集保留最优可行分配，限制站位和单机占用。预览只读，保存前复查快照并在仿真库原子登记运行与回执。
- [调度航段](../backend/delivery_dispatch.py)将经过服务端验证的时间序列交给 SkyMind 的运行时、录制和回放。业务数据不反向写回。已保存的快照保留当时的设备映射和限制，不接受动态加单、故障或改线。独立场景与虚拟试算沿用原仿真调度器。旧场景不写入空的 dispatch 字段，保留原有指纹。
- [连续调度入口](../backend/platform_continuous.py)将业务资源或分批到达的示例转换为匿名任务和机队。预览和保存均构造同一种 `DeliveryRun`。预览只在内存中推进到自然完成，省去回放采样。保存时重新核对数据，只登记尚未启动的输入与规则，不提前锁定未来派单。
- [滚动调度](../backend/delivery_rolling.py)统一处理订单到达、设备释放、时限和继续运行等事件。[连续模式](../backend/delivery_continuous.py)补充业务优先级、在途归属、剩余站位和原始位置。[往返航线](../backend/continuous_routes.py)复用履约通道和能耗模型，检查返站储备并与其他任务共用充电位。预览航点、实时设备和录像采用一致的电量插值。订单到达与返站同秒时先释放设备，再合并到达队列进行选择。
- `rolling.continuous` 随滚动检查点保存。恢复已有任务、未来到达、充电预约和事件标记后从暂停状态继续。已有单程快照和普通滚动运行的协议保持不变。临时改空域仍在独立仿真中演练。
- [协同分配](../backend/delivery_coordination.py)按当前队列匹配第二笔订单，[双单航程](../backend/coordinated_routes.py)按各段剩余载荷核算能耗。[航程与订单映射](../backend/trip_coordination.py)以一趟飞行记录一次充电、起飞、航线和返站，用 `manifest` 分别记录每单的交付时刻与截止时刻。相对运动检测只延迟未起飞的计划。故障触发时逐单核实交付与取货边界，保留已送达结果，将可改派的任务退回原队列。
- [待派单同步](../backend/platform_sync.py)由调度员显式触发。平台在只读业务事务中采集队列，释放事务后再持有运行锁。新增任务、去重摘要、来源版本和请求回执随同一次检查点提交。相同请求在最近 256 次调用内返回原回执，同一运行内订单摘要始终去重。授权历史查询按保存记录恢复来源，导出时移除本机同步台账。
- 运行使用独立任务号、站点号和虚拟机号。回执保存订单摘要、创建秒与版本，按创建时间索引定位后核验摘要。显示原单名称和业务状态时重新检查权限。顾客标识、取餐码、原始订单号及商家名称不复制到仿真库。场景中包含地理坐标，导出时需按位置数据管理。
- [运行中心](../backend/platform_web/hub.js)和 [SkyMind 模型视图](../frontend/src/components/PlatformFlightView.tsx)共用调度台的三维渲染器。预览时间轴对求解器航点插值，运行中以服务端时钟和设备位置为准。涉及禁飞区、故障和地图选点时转到 Cesium。仿真结果回到[原单摘要](../backend/platform_web/review.js)时只读取业务状态。

### 城市航网与派单

- [航网](../backend/city_airways.py)按推演共享节点、航段和封闭状态。[连续调度入口](../backend/platform_continuous.py)与运行时共用巡航高度。新版布局在平行通道间交替布置直连与经济线，关闭一类通道仍有机会绕行。追加订单只扩展端点，已有编号不变。检查点按原版本重建图，预览签名包含布局版本。
- [航程计算](../backend/city_routes.py)按取货、各次交付和返站分段，以 Dijkstra 算法在开放且符合高度、订单通道要求的图上寻路。[全局匹配](../backend/city_optimizer.py)比较多机单送和双单组合，按不同占用顺序复核充电、站位和空域冲突。[滚动派单](../backend/city_dispatch.py)只提交本轮选中方案，将同轮贪心基线和搜索受限标记写入 `GLOBAL_DISPATCH`。
- [途中改线](../backend/city_replan.py)通过 `POST /api/delivery/runs/{id}/airways` 接收航段、开闭状态、航网版本和请求编号。在同一运行锁内校验版本、保留已飞轨迹和交付记录、核算剩余航程，最后一起提交检查点。重复请求不会再执行，版本冲突或无法绕行返回 409，存储失败回滚并返回 503。事件 `AIRWAY_CHANGED`、`REROUTED` 和 `DEADLINE_RISK` 分别记录航网变更、航程差值和预计超时。
- [引擎联调测试](../backend/tests/test_city_network_runtime.py)覆盖通道限制、预览与执行一致性、改线、写入失败及重启恢复。[浏览器验收](../scripts/browser/city-airways.mjs)从运行中心进入 SkyMind，检查三维图层、封闭、恢复、送达与业务订单隔离。

## 一笔订单如何完成

顾客下单后，商家接单、备餐，调度安排设备，配送方接货并到站，站员完成交接。顾客出示取餐码，站员核验后订单完成。各环节的业务含义见[术语表](../GLOSSARY.md)。

```text
预约 reserved → 待接单 pending → 备餐 preparing → 待派单 queued
  → 已分配 assigned → 配送中 transit → 已到站 arrived → 可取餐 ready → 已取餐 collected
```

- 即时单从 `pending` 开始。预约单到时转入 `pending`。顾客可在接单前取消，商家可在待接单阶段填写原因拒单。
- 从 `assigned` 到 `ready` 都会占用取餐位。顾客的 `collect` 和 `undo_collect` 只改变领取反馈。核验取餐码，或等待 30 分钟后由调度员确认已取走并填写依据，才能释放取餐位。
- 同一账号重试相同下单请求时，服务返回原订单号。如果同一个请求编号对应的餐品、站点或预约时间不同，服务返回冲突。

### 修改履约逻辑时从哪里入手

| 职责 | 代码位置 | 关键约束 |
| --- | --- | --- |
| 入口与身份 | [app.py](../backend/fulfillment/app.py)、[contracts.py](../backend/fulfillment/contracts.py)、[access.py](../backend/fulfillment/access.py) | 解析请求，在同一连接中校验角色并执行操作。免码试用只在本机入口开放。 |
| 订单规则与执行 | [lifecycle.py](../backend/fulfillment/lifecycle.py)、[orders.py](../backend/fulfillment/orders.py)、[workflow.py](../backend/fulfillment/workflow.py) | 16 个动作共用角色、来源状态、时间条件和事件定义。服务端继续核对业务范围、订单版本、合送关系和取餐码。 |
| 调度与设备 | [dispatch_ops.py](../backend/fulfillment/dispatch_ops.py)、[dispatching.py](../backend/fulfillment/dispatching.py)、[telemetry.py](../backend/fulfillment/telemetry.py) | 提交时重新检查设备、策略和资源。当前航段的位置必须匹配设备、起始时间和上一次上报序号。 |
| 异常与售后 | [incidents.py](../backend/fulfillment/incidents.py) | 保留工单、回复与处理记录，按角色返回处理结果。 |
| 查询与展示 | [workspaces.py](../backend/fulfillment/workspaces.py)、[views.py](../backend/fulfillment/views.py) | 一次请求使用同一个判断时刻。顾客可见预计到达时间，内部设备和航线信息留在授权工作台。 |
| 数据一致性 | [store.py](../backend/fulfillment/store.py) | 读事务开启 `query_only`。写事务使用 `BEGIN IMMEDIATE`，订单、关联任务和审计事件一起提交。校验失败时，未提交的变更全部回滚。 |

### 三个客户端如何保持一致

- [小程序页面](../wechat-client/miniprogram/pages/fulfillment/index.ts)管理页面状态和重试时机。[服务层](../wechat-client/miniprogram/services/fulfillment.ts)处理会话与请求，[数据转换](../wechat-client/miniprogram/core/fulfillment.ts)负责展示内容。下单回执丢失后先用原请求编号核对。
- 两个桌面工作台共用 [workspace-sync.js](../backend/fulfillment/web/workspace-sync.js)。切换视图、快速搜索或重新加载时，过期响应不能覆盖新画面。一次写入结束后先重新读取服务端状态，超时也不会自动补发写入。
- [dispatch-navigation.js](../backend/fulfillment/web/dispatch-navigation.js)管理筛选、页码和详情返回。调度员与只读观察员通过相同界面查看资源，后端单独检查每项写操作的权限。

## SkyMind 如何执行指令与保存实验

### 指挥总览

[App.tsx](../frontend/src/App.tsx)组合页面和导航。[CommandOverview.tsx](../frontend/src/components/CommandOverview.tsx)保留指挥面板与遥测订阅，退出总览时释放地图。[liveCommands.ts](../frontend/src/services/liveCommands.ts)在进入回放时阻止新的实时指令，并丢弃先前请求迟到的界面结果。已到达服务器的操作仍可能完成。

[main.py](../backend/main.py)向 [FlightDispatch](../backend/flight_dispatch.py)传入当前模拟机队、调度器和规划器。自然语言派单使用本地规则。异步规划结束后，服务重新检查飞行器、任务归属、当前航路和外部接管状态，避免旧结果覆盖新任务。指挥总览的派单不会修改三端履约库。

### 实时配送与实验回放

1. [delivery_api.py](../backend/delivery_api.py)接收 HTTP 请求并转换错误。[delivery_inputs.py](../backend/delivery_inputs.py)校验参数、归一化请求内容，兼容第 1 至 6 版场景文件。
2. [RunRegistry](../backend/delivery_registry.py)管理实例、锁和存储。创建与导入分别使用 `create:` 和 `scene:` 前缀。请求编号和首次存档一起写入 SQLite，成功后才对外提供实例。原编号配不同内容会返回 409。
3. [DeliveryRun](../backend/delivery_runtime.py)推进仿真时钟并计算调度结果。运行中的实验先推进到当前时刻，再比较前端已知的版本号。新订单触发重排时，首个新版本响应就携带完整方案。待启动或暂停的实验若没有待保存的帧，轮询、导出、按原编号重试都会保留存档时间和历史顺序。
4. [DeliveryStore](../backend/delivery_store.py)保存状态、摘要和回放帧。提交失败时，运行恢复到操作前的状态，保留原时钟与锁。导出沿用刚保存的仿真时刻。结束操作提交成功后才释放运行名额。仍在读取的请求共用原对象，最后一个引用释放后可从 SQLite 按需重开。重复结束不会改写存档。
5. [deliverySession.ts](../frontend/src/services/deliverySession.ts)统一管理当前实例、轮询、请求编号和选中订单。[React 订阅](../frontend/src/hooks/useDeliverySession.ts)把同一帧交给地图和面板。切换实例会取消旧读取，缺少新版本航线时先保留原画面并请求完整帧。进入历史回放会暂停当前页面的实时查询，退出时再向服务器同步。回放不改变服务器上的实验状态。
6. [deliveryScene.ts](../frontend/src/services/deliveryScene.ts)在方案或策略变化时重建地图元素。普通帧更新位置和显示状态，定位机队沿用画面中的坐标。回放按时间线插值，实时配送优先采用服务器返回的位置。

一次写请求超时后，前端不会自动重发。当前会话内，用户主动重试同一创建、导入、加单、添加区域或安排故障操作时沿用原编号，收到有效回执后再换号。用户操作错误和后台同步错误单独显示，恢复轮询不会抹掉导入失败提示。关闭页面后，这些尚未确认的请求编号不跨页面保留。

每个实验库由一个后端进程持有，最多同时保留 32 个未结束的运行。服务重启时，运行中的实验从最近检查点恢复为暂停状态。停机期间不推进时钟。多个进程不能共用同一个活动实验库。

## 验证与边界

从根目录执行 [check-mozi.py](../scripts/check-mozi.py)，具体命令见[回归检查](../README.md#回归检查)。它为各 Python 测试文件启动独立进程，依次检查桌面工作台、小程序、三端联调和 SkyMind 前端。需要验证 TLS 时加 `--https`，需要验证实际页面交互时按[浏览器验收](../README.md#浏览器验收)加 `--browser`。单独交付三端试用包的步骤见[履约联调说明](fulfillment-phase1.md#回归和打包)。

对同一调度工作台请求，使用临时库、每单一条当前航段位置记录，通过 SQLite 跟踪回调统计一次请求执行的语句数。[对应测试](../backend/tests/test_fulfillment_architecture.py)还检查了顾客可见字段。

| 在途订单 | 重构前 | 复用资源快照并批量读取位置后 |
| --- | ---: | ---: |
| 1 单 | 24 | 21 |
| 16 单 | 54 | 21 |

位置查询每批最多 500 个订单编号。上表只衡量该样例中的 SQL 语句数，无法推导生产延迟或吞吐量。峰值演练和独立 SkyMind 示例使用合成输入。联动推演可选调度快照、连续调度或虚拟机队。三端联调用临时数据库和模拟微信响应，验收真实微信身份、设备上报与线下交付需要单独的现场测试。
