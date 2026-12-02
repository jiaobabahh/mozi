# 毕设演示启动与恢复

2026-10-19。本说明对应 Windows PowerShell 5.1 及以上、本地单 worker 的纯仿真演示。启动脚本默认关闭其新启动后端的 PX4 桥接，不连接真机。

## 首次安装

需要本机 Python 3.12、Node.js 22.18 及以上，以及 npm。当前机器实际用 Node 24.16；使用其他环境时先运行检查，不将本机验证当作跨环境认证。

```powershell
Set-Location E:\mozi
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
Set-Location frontend
npm ci
Set-Location ..
```

已有虚拟环境时复用即可；不必重复创建。研究绘图另用 `experiments/requirements-research.txt`，不影响基本演示。默认底图依赖网络；没有天地图密钥仍可使用现有底图，但不能承诺底图内部地名全部中文或离线可见。

## 启动、检查与停止

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/Start-SkyMind.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/Start-SkyMind.ps1 -CheckOnly
```

成功输出后端 `http://127.0.0.1:8001`、前端 `http://127.0.0.1:5174` 和源码指纹。`-CheckOnly` 只输出状态，不启动或结束进程；判断结果时读取 `backend`、`frontend` 字段，不只看进程退出码。需要自动打开浏览器可加 `-OpenBrowser`。

前端 5174 被其他应用占用时可用 `-FrontendPort 5186`。后端固定 8001，与 Vite 代理保持一致；不自行切换后端端口。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/Stop-SkyMind.ps1
```

停止脚本只操作 `logs/skymind-launch.json` 记录的自建进程树，核对 PID、可执行文件、启动时间和端口归属。已有服务被复用时不会凭端口号将其纳入管理。Windows 虚拟环境 Python 可能有启动器与工作进程，脚本校验其父子关系。

启动日志位于 `logs/backend-*.err.log`、`logs/frontend-*.err.log` 等文件。不能将旧的端口响应或前端构建通过当作当前后端已运行的证据。

## 常见问题

| 状态 | 含义与处理 |
|---|---|
| `stale_source` | 8001 上的后端导入时源码与磁盘不同；先查看原服务，再明确停止并重启。若由本脚本创建，使用上述停止命令。 |
| `unrecognized` | 端口被未识别服务占用，或旧服务没有源码接口；脚本报错且不杀进程。检查原终端和进程后再处理。 |
| `unhealthy` | 服务存在但健康检查失败；查看相应 stderr 日志。 |
| 后端 ready、前端失败 | 检查 Node、`frontend/node_modules` 和前端端口；不通过随意结束所有 node/python 进程修复。 |
| 测试找不到 `simulator` | 按 README 设置包含根目录与 backend 的 `PYTHONPATH`；原有部分测试仍使用顶层导入。 |

`GET /api/build` 是服务启动导入时冻结的 Python 源文件摘要，包含 `backend/`、`algorithms/` 直接 Python 文件与后端依赖声明。不会每次请求重新读取磁盘，也不包含 `.env`、数据库或密钥。它用于本地排除旧进程，不是软件签名、前端完整性证明或全环境一致性证明。

## 演示前两分钟

1. 运行检查命令，确认后端和前端均为 ready。
2. 打开“算法实验”，使用两站点、四架飞机、六单示例，勾选第三策略。
3. 移动站点或矩形角点，保存并比较，指明这是六单演示，不能替代正式 M0 的 30 单研究结果。
4. 展示逐单候选、拒单原因或等待，进入回放，分别说明受理、送达与返站。
5. 下载 CSV/JSON；打开历史确认同一场景版本与输入指纹。

备用视频为 `docs/graduation-defense/skymind-demo.mp4`，85.4 秒、1280×800、无配音，包含真实页面数值编辑、保存比较和回放；不声称覆盖现场所有拖拽或实时加单操作。

## 数据保留

默认数据库 `data/delivery.sqlite3`。只运行单后端 worker，不对同一数据库启多个写入进程。实时运行通过正常保存保留检查点；后端重启后原 RUNNING 实例恢复为暂停，不补跑停机时间。后台实验的未完成任务按“已中断”处理。删除数据库会丢失历史，不是启动故障的默认修复方法。

## 答辩材料再生成

答辩 PPT 使用 Codex 本机捆绑的 Artifact Tool 2.8.99 创建，正文、表格和图表可编辑；不要求基本系统用户安装它。源文件为 `experiments/build_graduation_defense.mjs`，可用 `MOZI_ARTIFACT_RUNTIME`、`MOZI_PRESENTATION_SKILL` 指定已有运行时和技能目录。它拒绝覆盖已有最终 PPT，重新生成时先将旧成品移入自己明确指定的备份文件夹。

`scripts/Export-GraduationDeck.ps1` 需要本机 Microsoft PowerPoint，导出 12 页预览与 PDF，并在临时副本修改图表标题和大小、保存重开。它不参与配送服务启动。其他机器的 Office 字体和兼容性尚未验证。
