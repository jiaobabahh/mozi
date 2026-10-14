# MOZI 广域分布式仿真服务

## 算法对比实验数据

在项目根目录执行 `backend\.venv\Scripts\python.exe -m experiments.run_comparison`，运行三维避障、合同网派单和预测冲突检测的成对基线实验。默认每组 40 个仿真场景，生成 240 条测量记录，以及场景 JSON、结果 CSV、统计 JSON 和汇总报告。输入可复现，运行耗时来自实际测量。运行参数及比较口径见[实验说明](../experiments/README.md)，本批结果见[汇总报告](../experiments/results/report.md)。

## 仿真模型参数与校准

`GET /api/model/config` 显示当前电量模型参数及数据来源。默认耗电率为演示假设 `0.012%/秒`，仿真推进和派单估算共用这一参数；风场与障碍物也标注为演示假设。自定义参数时须同时给出来源，例如：

```powershell
$env:MOZI_BATTERY_DRAIN_PERCENT_PER_SECOND = "0.015"
$env:MOZI_BATTERY_DRAIN_SOURCE = "PX4 SITL UAV-001 2026-10-12 录制文件"
```

可从前端“导出”保存遥测录制，再运行 `backend\.venv\Scripts\python.exe -m backend.calibrate_battery 录制文件.json` 估算 PX4 电量下降速率。工具只使用标记为 `PX4_SITL` 且电量有效的样本，要求至少 60 秒、下降 2 个百分点和 10 个不同时间点。估算值仅适用于对应飞行记录；使用前应检查飞行模式、负载、风况和电池状态。

## Windows 本地启动

在项目根目录 `E:\mozi` 下执行：

```powershell
py -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
backend\.venv\Scripts\python.exe -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8001 --reload --reload-dir backend
```

默认关闭可选的 PX4 MAVLink UDP 监听。接入 PX4 SITL 时，在启动命令前于同一 PowerShell 终端设置 `$env:MOZI_PX4_ENABLED = "1"`，并按实际 UDP 目的端口设置 `$env:MOZI_MAVLINK_CONNECTION_URL = "udpin:127.0.0.1:14550"`。详见[PX4 SITL 与 Docker 指南](../docs/px4-sitl-and-docker.md)。

健康检查：<http://127.0.0.1:8001/api/health>

任务数据：<http://127.0.0.1:8001/api/missions>

空域分区：<http://127.0.0.1:8001/api/sectors>

PX4 桥接状态：<http://127.0.0.1:8001/api/px4/status>

禁飞区数据：<http://127.0.0.1:8001/api/obstacles>

三维避障重规划：`POST http://127.0.0.1:8001/api/plan-avoidance/{uav_id}`

TCAS 冲突列表：<http://127.0.0.1:8001/api/tcas/conflicts>

TCAS 演示接口：`POST /api/tcas/simulate-headon` 注入双机对头场景，`POST /api/tcas/resolve-auto` 执行 RA 协同解脱。

编队控制接口：`POST /api/formation/toggle` 切换 UAV-002 跟随 UAV-001 的双机编队。

空地协同接驳：

- `POST /api/air-ground/trigger` 启动 UAV-002 与 UGV-01 的接驳；活动流程重复触发会返回 `409`。
- `GET /api/air-ground/status` 查询无人车状态、Vertiport 坐标与当前握手阶段。
- WebSocket 每 0.2 秒除机队与冲突数据外，还广播 `ugvs` 与 `air_ground_handshake`；状态依次为 `APPROACHING`、`TRANSFERRING`、`DELIVERING`、`FINISHED`。
- 接驳期间无人机暂停原航线，先降至机坪高度，完成货箱交接后返航；无人车驶入机坪，装载后继续末端配送。

AI 意图调度与微气象风场干预：

- `POST /api/ai/natural-dispatch` 接受 `{"command":"南山高新园区急需除颤仪，调派复合翼长续航机型前往"}`，以本地中文规则提取目标区域、任务类型和机型约束，并根据距离、电量和剩余航程负载排序。
- 此阶段的“AI”是离线、确定性的规则解析，不会调用外部大模型或发送指令内容到网络服务；无法满足适航、电量或机型约束时返回 `422`，安全航路不存在或未通过禁飞区审查时返回 `409`，不会回退到不合格机体。
- `GET /api/ai/logs` 查看最多 30 条决策日志；WebSocket 帧包含 `wind_hazards` 与 `ai_latest_log`。
- `GET /api/wind-hazards` 查询演示风区；`POST /api/wind-hazards/demo-toggle` 在 8.0 与 16.5 m/s 之间切换风速。
- 无人机进入风区后按各自模拟抗风上限评估；风速超限或按剩余航程估算的电量储备不足时，暂停原任务并通过 3D A* 与禁飞区复核生成返航航路。若不存在安全返航路径，机体进入 `RTH_HOLD` 并记录明确的紧急日志，而不是沿未经检查的直线航路继续飞行。RTH 也会中止与该机冲突的空地接驳。
- 电量估算以模拟巡航速度和当前耗电倍率推算飞行时间耗电，并保留 25% 基础储备；任务派单会计算往返航程，风场风险会计入剩余任务航程与返航航程。该估算只与本项目的演示动力学相匹配，不代表真实机体性能。

合规准入与应急合同网派单：

- `GET /api/fleet/certificates` 返回演示机队的 UOM 登记号、适航证状态、机型类别与载荷能力。
- `POST /api/dispatch/tender-task` 接受 `task_id`、`task_name`、`target_lon`、`target_lat`、`target_alt` 和可选的 `payload_kg`，依次检查机体证照、电量储备、空速、载荷、竞标距离及完整航路禁飞区穿越；报价综合位置距离、电量裕度、当前任务剩余航程负载和载荷占比，再选出最低价合格机体。
- 成功响应含中标机、批文 Token 和全体候选机报价/淘汰原因；派单会更新机体航线与任务记录。

上述 UOM 编号、适航状态和 `CAAC-UTM` Token 均为本地仿真演示数据，不代表真实民航注册、适航审定或空域许可。该准入和派单逻辑未经航空主管机构认证，不可用于真实航空运行或安全决策。

遥测 WebSocket：`ws://127.0.0.1:8001/ws/telemetry`，默认每秒推送 5 帧。

每帧 WebSocket 数据包含 `fleet` 与 `conflicts` 字段；冲突等级为 `TA_ADVISORY` 或 `RA_CRITICAL`。该演示环境中的 TCAS 阈值和机动策略仅用于仿真验证，不可用于真实飞行器的安全决策。

空地接驳的车辆动力学、自动货箱转运和机坪位置均为仿真演示，不代表经认证的无人车、起降场或空地协同安全协议。

自然语言派单、风场数据、抗风阈值、返航路径与日志也都是本地演示逻辑，未经航空主管机构认证，不得用于真实飞行、安全决策或替代专业飞行员。

PX4 接入目前仅接收并镜像 SITL MAVLink 遥测，不下发控制命令；PX4 未在线或心跳过期时 UAV-001 退回运动学仿真。该桥接不构成真实飞行器 HIL 闭环。
