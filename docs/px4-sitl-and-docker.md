# PX4 SITL 接入与 Docker 部署

## 接入边界

MOZI 的 PX4 桥接是 **MAVLink 只读遥测镜像**：接收心跳、姿态、全球位置、GPS 星数和电池状态；有效心跳与位置同时到达后，UAV-001 的展示位置由 PX4 SITL 数据驱动，运动学模拟器暂停推进。心跳超时后桥接标记为过期，UAV-001 回到本地运动学仿真。

桥接不会发送解锁、起飞、航点、返航或其他飞控命令，因此这不是双向 HIL 闭环，也不能将 MOZI 的 AI、避障、TCAS 或 RTH 建议当作 PX4 的飞行指令。UAV-001 被外部遥测接管时，服务端会拒绝覆盖它的模拟派单、航路修改和冲突场景注入。

## Windows 后端开发模式

从项目根目录 `E:\mozi` 启动后端。默认不打开 MAVLink UDP 监听，避免与 QGroundControl 或其他本机应用抢占端口。需要接入 SITL 时，在启动后端的同一个 PowerShell 终端设置：

```powershell
$env:MOZI_PX4_ENABLED = "1"
$env:MOZI_MAVLINK_CONNECTION_URL = "udpin:127.0.0.1:14550"
backend\.venv\Scripts\python.exe -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8001 --reload --reload-dir backend
```

查询桥接状态：<http://127.0.0.1:8001/api/px4/status>。状态包括监听/在线/心跳过期/错误、最后心跳和是否收到有效位置；WebSocket 也会广播 `px4_status`。

MAVLink UDP 14550 常被 QGroundControl 用作 GCS 接收端口；如果该端口已被占用，状态 API 会报告监听错误。让 PX4 将遥测发往一个空闲端口，并将 `MOZI_MAVLINK_CONNECTION_URL` 改为相同端口；必要时也调整 compose 的 UDP 端口映射。

## WSL2 中运行 PX4 SITL + Gazebo

PX4/Gazebo 需要单独的 Linux 开发环境。以下步骤只供用户手动执行；本次代码变更不会安装 WSL、Ubuntu、PX4 或 Gazebo。先在 Windows PowerShell 查看 WSL 状态；确认尚未安装 Ubuntu 24.04 后再运行安装命令（可能需要重启和首次用户初始化）：

```powershell
wsl --status
wsl --install -d Ubuntu-24.04
wsl -d Ubuntu-24.04
```

进入 Ubuntu 终端后，在 Linux 主目录中克隆并安装依赖。运行完整 Gazebo 仿真时使用完整 setup 脚本，不要加 `--no-sim-tools`：

```bash
cd ~
git clone --recursive https://github.com/PX4/PX4-Autopilot.git
cd PX4-Autopilot
bash ./Tools/setup/ubuntu.sh
make px4_sitl gz_x500
```

参考官方 [PX4 Ubuntu 开发环境说明](https://docs.px4.io/main/en/dev_setup/dev_env_linux_ubuntu.html) 和 [Gazebo 仿真说明](https://docs.px4.io/main/en/simulation/gazebo.html)。`make px4_sitl gz_x500` 会启动 SITL 与 Gazebo；PX4 默认的 GCS UDP 目的端口可能与 QGroundControl 冲突，首次联调应确认 PX4 实际发送地址/端口，并与 MOZI 监听地址一致。

不要假定 Windows 与 WSL2 的 `127.0.0.1` 一定共享。Microsoft 的 [WSL 网络说明](https://learn.microsoft.com/windows/wsl/networking) 描述了 NAT 与 mirrored 两种网络模式；mirrored 模式的 localhost 互通依赖 Windows/WSL 版本和配置，UDP 也应实际验证。如果采用 mirrored 模式，可按 Microsoft 文档在 `%USERPROFILE%\.wslconfig` 配置 `networkingMode=mirrored` 并重启 WSL；NAT 模式下则需将 PX4 的 MAVLink UDP 目标设为 Windows 主机可达地址，并允许相应 Windows 防火墙 UDP 入站。若链路没有收到数据，先检查 `/api/px4/status`、端口占用、PX4 目的地址及防火墙，不要把“监听中”误判为“飞控在线”。

## Docker Compose

在 `E:\mozi` 项目根目录安装并启动 Docker Desktop 后执行：

```powershell
docker compose up --build
```

浏览器打开 <http://localhost>；后端健康检查为 <http://localhost:8001/api/health>。Nginx 将 `/api` 和 `/ws/telemetry` 代理到 FastAPI 容器，Cesium 静态资源由 Nginx 提供。默认 compose 配置不启用 PX4 桥接。

如要在 Docker 中接收 PX4 UDP 遥测：

```powershell
$env:MOZI_PX4_ENABLED = "1"
$env:MOZI_MAVLINK_CONNECTION_URL = "udpin:0.0.0.0:14550"
docker compose up --build
```

Compose 将宿主机 UDP 14560（默认）转发到后端容器 UDP 14550，以避开常用的 QGroundControl 14550 端口。WSL2 中的 PX4 必须把 MAVLink 数据发往 Windows/Docker 可达的宿主机地址和宿主机 UDP 14560；Docker 容器内的 `127.0.0.1` 只指向容器本身。可用以下变量调整端口：`MOZI_WEB_PORT`（默认 80）、`MOZI_API_PORT`（默认 8001）、`MOZI_MAVLINK_PORT`（默认 14560）。

停止容器使用 `Ctrl+C`，需要清理本项目容器时使用 `docker compose down`。不要对其他项目容器执行清理命令。

## 架构与验收范围

### 联调与故障场景验收

当前运行环境没有可用的 WSL Linux 发行版，因此此处的 PX4/Gazebo 联调需要在安装好 Ubuntu 与 PX4 SITL 的机器上完成。项目的自动测试已覆盖 MAVLink 心跳、定位有效性、心跳过期及飞控接管后的模拟控制保护；这些测试不能替代真实 SITL 联调。

1. 先启动本项目后端，再启动 PX4 SITL，并确认 `/api/px4/status` 返回 `ONLINE` 且 `position_valid=true`。若仅显示 `LISTENING`，核对 UDP 目标地址与端口。
2. 在前端录制一段至少 60 秒、PX4 电量下降至少 2 个百分点的飞行，导出 JSON。检查录制中的 `UAV-001.telemetry_source` 为 `PX4_SITL`，回放中位置、姿态、模式与时间线同步。
3. 中断 PX4 的 MAVLink 发送，观察 `STALE` 状态以及界面数据来源切换。恢复后确认新心跳与新定位同时到达才重新接管；不能复用过期定位。
4. 在 SITL 中分别触发低电量、数据链丢失和定位异常，保存 PX4 日志和前端录制，逐项比对平台显示与飞控自身的状态变化。MOZI 的返航建议仍是模拟决策，不会下发给 PX4。
5. 用 `backend.calibrate_battery` 分析录制数据，并把估算值、原始文件、机型、载荷与环境条件一起留档。只在确认适用范围后，以带来源标记的环境变量启用该演示参数。

多个浏览器同时观看时，后端共用一帧仿真结果，机队只推进一次；可用 `backend/tests/test_shared_telemetry.py` 和两条并发 WebSocket 连接检查。

```text
React + TypeScript + Cesium
          │ REST / WebSocket
          ▼
Nginx ── FastAPI / 本地模拟器 ── 只读 MAVLink UDP 接收器
                                      ▲
                                      │ UDP
                                PX4 SITL + Gazebo
```

前端姿态仪显示 roll/pitch/yaw、GPS 星数、电池有效性、解锁状态和飞控模式；Cesium 的 UAV-001 实体同时镜像航向、俯仰和横滚。离线/过期时显式显示运动学仿真源。Docker 镜像包含 MOZI 前后端，不包含 PX4、Gazebo 或 WSL。

阶段十的代码测试覆盖 MAVLink 字段解析、无效数据拒绝、心跳过期、任务生命周期清理、UAV-001 热插拔遥测源和仿真控制保护。实际 UDP 路由和 Gazebo 可视化仍需在用户已安装的 WSL2/Docker 环境中联调；以上演示不代表真实飞行许可、经认证的 HIL 系统或航空安全功能。

## 作品集描述参考

**MOZI 低空运行数字孪生平台**：基于 React、TypeScript、Cesium 与 FastAPI 构建城市低空态势仿真，集成离线任务意图解析、三维航路审查、空地接驳状态机与 WebSocket 遥测；提供可选的 PX4 SITL MAVLink 只读遥测镜像、UAV 姿态可视化及 Docker Compose 部署。PX4 接入目前仅用于仿真遥测展示，不具备双向飞控控制或经认证的 HIL/航空安全能力。
