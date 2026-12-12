# SkyMind 城市低空配送仿真实验工具

用于编辑局部配送场景、保存不可变版本、比较派单策略、解释拒单与回放方案。当前是合成数据的纯仿真项目；不接管真机，不将地图动画作为真实履约证据。

## 三端配送联调

[客户微信小程序](wechat-client)、协作工作台和调度工作台共用[履约服务](backend/fulfillment)。按[三端联调说明](docs/fulfillment-phase1.md)构建小程序并单独启动本地服务，默认端口为 18081。运行 `backend\.venv\Scripts\python.exe scripts/check-fulfillment.py` 可在临时数据库验证下单、取消、配送、坐标上报、站点核验与售后答复。加 `--https` 可使用临时证书验证 HTTPS，微信登录使用模拟响应。真机接入和账号管理见同一份说明。下方 SkyMind 启动脚本及现有 Compose 负责仿真环境。

## 本机启动

已安装依赖的 Windows 环境，从项目根目录执行：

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

```powershell
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING = 'utf-8'
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -q
Set-Location frontend
npm test
npm run build
npm run lint
```

若项目不在 `E:\mozi`，把 `PYTHONPATH` 两项改为实际根目录与 backend 目录。毕设研究结果只适用于文档中明确的模型假设；没有证明第三策略普遍优于基线。
