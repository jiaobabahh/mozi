# SkyMind 答辩讲稿

建议 8–10 分钟。工作题目、院校与作者信息请按任务书填写。

## 1. 城市低空配送 任务调度与仿真实验

本课题实现了可编辑、可保存、可回放的配送实验工具，并在冻结输入上比较三种逐单派单规则。研究范围是合成场景和确定性仿真；全国城市仅作为独立局部场景中心，不涉及跨省航线。题目暂用工作名称，作者、学校和最终题目需按任务书补齐。

来源：docs/graduation-research-plan.md

## 2. 研究问题与评价目标

本课题把问题限定为：同一批订单、相同资源和约束下，改变候选飞机的选择规则，会怎样影响完整往返航程、排队等待和可服务订单数量。总航程较短可能只是服务更少，因此不能只看一个数字。所有结论同时报告送达数，时间指标按各自服务集合统计，并补充共同服务分析。

来源：docs/graduation-experiment-matrix.md；docs/graduation-policy-results.md

## 3. 模型范围与仿真假设

路线为所属站点、取货点、送货点、原站点的独立往返，不途中拼单。矩形障碍有30米缓冲，可见性图用Dijkstra寻找图上最短路。电耗和服务停留均为仿真假设，没有用真实飞行记录校准；固定高度层也不证明多机时空安全。

来源：docs/graduation-model-and-algorithms.md；algorithms/city_delivery.py

## 4. 三种派单规则

每单先按相同约束得到可行候选，再改变排序。A选择完整往返距离最短，B选择站点到取货点直线距离最近，但实际执行同样绕障。C在距离不超过当前最短可行候选的1加epsilon倍范围内选择预计送达最早，epsilon为零时回退A。5%是单次选择阈值，不能解释为全局航程只增加5%。未做全面新颖性检索，不宣称首创。

来源：backend/delivery_policy.py；docs/graduation-model-and-algorithms.md

## 5. 场景、运行与实验共用一个引擎

前端地图编辑草稿，保存后形成带指纹的不可变版本。实时运行与离线评估共享DeliveryRun；实验比较不重新抽样订单。草稿修改后旧结果会标为旧输入，导出受到限制。数据库保存版本、实验与运行检查点；暂停后时钟停止，重启不补跑停机时长。

来源：backend/delivery_scenarios.py；backend/delivery_evaluation.py；backend/delivery_runtime.py；docs/delivery-scenario-workbench.md

## 6. 可重复使用的实验工作流

实际演示中已用鼠标移动站点和拉伸矩形障碍，保存后运行三策略比较，再回放所选订单。Esc取消拖动后位置不变，相机控制恢复。图为本项目实际页面，不是效果设计稿。演示场景为六单，与正式30单M0实验分开解释。

来源：docs/graduation-evidence/20261019-final/edited-scene.png；docs/delivery-scenario-workbench.md

## 7. 冻结输入与实验设计

主实验11种配置、每种20个固定种子、三策略合计660次。敏感性另计算60次，5%阈值复用主实验。动态实验在相同空间输入上冻结释放时刻，三种到达间隔共180次，其中0秒组与静态M0重复，不能算成新增独立样本。每个批次均保留源码和输入并独立重算。

来源：docs/graduation-experiment-matrix.md；docs/graduation-policy-results.md；docs/graduation-dynamic-results.md

## 8. M0 均值显示距离与时间的取舍

这是20个固定种子的均值，M0为30单同时到达、4架飞机、4个障碍和30分钟相对时限。C的均值航程较低，但送达数也略少。A相对B航程较短而等待更长。时间均值只包含各自送达订单，服务集合不同，因此下一页还需要看成对差值的不确定性。

来源：experiments/graduation_results/three-strategy-20261018-01/summary.csv；docs/graduation-policy-results.md

## 9. 关键成对区间跨过 0

本页比较同一种子下C减A的差值，使用种子为重抽样单位的bootstrap区间。负航程和负等待表示C均值更小，但三个区间都跨过零，不能宣称稳定优势。阈值敏感性结果也并非单调改善，所提出的是可以检验的调度规则与实验工具，而非已证明全面更优的算法。

来源：experiments/graduation_results/three-strategy-20261018-01/paired_summary.csv；docs/graduation-policy-results.md

## 10. 动态到达：按同一间隔比较策略

图中每个柱是20个种子的平均送达数。0、60、120秒分别意味着订单到达跨度为0、29和58分钟，跨组时系统得到更多执行时间，不能把送达数上升归因于算法。应比较每一间隔内A、B、C的成对差异；关键区间仍没有显示稳定优势。调度只接收已释放订单，不提前偷看未来订单。

来源：docs/graduation-dynamic-results.md；experiments/graduation_results/dynamic-i0-20261018-01/summary.csv；experiments/graduation_results/dynamic-i60-20261018-01/summary.csv；experiments/graduation_results/dynamic-i120-20261018-01/summary.csv

## 11. 边界场景与保存隔离

独立边界套件实际运行了21次三策略评估，并用独立SQLite检查保存与恢复。低电量案例允许先充电，不能误报为一律拒单。零距离案例仍有取送各30秒停留。同分时使用稳定编号。保存隔离验证原版本和运行不因草稿修改而变化；这些检查不等同真实飞行故障安全验证。

来源：docs/graduation-failure-cases.md；experiments/graduation_results/failure-cases-20261018-02/verification.json

## 12. 结论、限制与后续工作

本课题已具备实验工具、共享仿真引擎和可复核研究结果。观察到距离、等待和服务数量的取舍，未证明C普遍优于基线。局限包括合成订单、理想化电耗、二维静态障碍、固定高度层、没有共享充电位和飞行动力学。下一步先加可研究的资源约束，再使用有来源的数据校准；PX4仅在任务书需要时作为后续软件仿真，不作为当前完成依据。

来源：docs/graduation-thesis-draft.md；docs/graduation-progress.md
