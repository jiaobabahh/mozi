# 独立边界场景与保存隔离验证

日期：2026-10-18。本轮在[独立归档](../experiments/graduation_results/failure-cases-20261018-02/manifest.json)实际执行F1–F8，不只依据测试名称判断完成。F1–F7各比较三策略，共21次评估，每次重复计算；之后重开归档再次重算。F8另用独立SQLite验证草稿、不可变版本与运行检查点的隔离。

| 编号 | 构造输入 | 实际通过的检查 |
|---|---|---|
| F1 | 0单 | 正常完成，无任务；无分母指标缺失，不伪造0秒平均送达 |
| F2 | 99kg订单，机队载重3kg | 三策略全部拒单，逐机原因均为载重不足，航程0、无送达时间 |
| F3 | 取货点位于原矩形障碍内 | 三策略全部拒单，逐机说明保护区受阻，不继续使用穿障直线 |
| F4 | 长距离任务，时限1min | 全部拒单，原因是预计超过送达时限；没有将受理记为送达 |
| F5 | 所有飞机初始电量10%，短程任务时限60min | 可先充电受理；450s充电后才出发，仍满足时限与储备 |
| F6 | 合法边界内长往返，满电 | 计算航程约68.2km，超出当前1.5%/km和25%储备允许范围，全部明确拒单 |
| F7 | 零距离取送，两个同分候选且列表先D2后D1 | 三策略选稳定编号D1；航程0仍保留取送各30s，总交付时间60s |
| F8 | 保存原场景后移动草稿站点，另存新版本 | 原版本与原运行输入/任务不变，新指纹不同且父版本正确；只读重开数据库后仍成立，C的0.03容差恢复正确 |

[核验结果](../experiments/graduation_results/failure-cases-20261018-02/verification.json)：8类场景、21份策略评估重新计算通过，独立SQLite只读重开通过。原始输入、逐机候选、拒单原因和路线分别位于该批次 `inputs/`、`runs/`；F8保留前后JSON与独立数据库。

这些是确定性边界检查，不代表发生概率或真实故障安全性。F3验证端点受阻，不覆盖所有复杂障碍拓扑；F8验证保存/草稿隔离，不冒充飞行中的故障恢复。进程强制终止恢复另有既有后端测试，最终页面全流程仍需统一验收。

首轮CLI业务核验通过后，回归测试发现核验工具的只读SQLite连接未主动关闭，导致Windows同进程无法清理临时文件；已改用显式关闭连接并以02重跑。01保留为先前实现记录。修复不改变派单规则，测试还核对只读重开前后数据库文件哈希不变。

## 复现

```powershell
Set-Location E:\mozi
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
$env:PYTHONIOENCODING = 'utf-8'
backend\.venv\Scripts\python.exe -m experiments.graduation_failure_cases --output experiments/graduation_results/my-failure-suite
backend\.venv\Scripts\python.exe -m experiments.graduation_failure_cases --output experiments/graduation_results/my-failure-suite --verify-only
```

新运行必须使用不存在的目录；核验不会改写归档数据库，也不连接项目正在使用的 `data/delivery.sqlite3`。结果的约束核验与原因预期在实验层执行，和运行引擎分开。补充回归测试还篡改拒单原因并重算文件哈希，确认仅“文件哈希通过”不能掩盖错误原因。
