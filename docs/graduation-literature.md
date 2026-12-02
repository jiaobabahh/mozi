# 相关工作与引用核对

核对日期：2026-10-18。本文是一组选读笔记，使用作者、研究机构、出版商和 arXiv 原始来源；不是穷尽检索，也没有据此证明本项目策略具有学术新颖性。[BibTeX](graduation-references.bib) 保留了实际查阅范围。

## 已核对的来源

| 编号与 BibTeX 键 | 书目信息与原始入口 | 本次实际查阅范围 |
|---|---|---|
| R1 `dijkstra1959note` | E. W. Dijkstra. A note on two problems in connexion with graphs. Numerische Mathematik, 1:269–271, 1959. [出版商与 DOI](https://link.springer.com/article/10.1007/BF01386390)；[作者所属机构记录](https://research.tue.nl/en/publications/a-note-on-two-problems-in-connexion-with-graphs/) | 核对作者、题目、年份、页码和 DOI；出版商全文受限，没有声称精读原文 |
| R2 `murray2015flying` | C. C. Murray, A. G. Chu. The flying sidekick traveling salesman problem: Optimization of drone-assisted parcel delivery. Transportation Research Part C, 54:86–109, 2015. DOI 10.1016/j.trc.2015.03.005。[作者说明页](https://www.chasemurray.com/research/180-2/)；[出版摘要](https://www.sciencedirect.com/science/article/pii/S0968090X15000844) | 摘要及作者对 FSTSP/PDSTSP 的说明；作者链接的 PDF 本次读取失败，不补写未读公式或实验细节 |
| R3 `dorling2016routing` | K. Dorling, J. Heinrichs, G. G. Messier, S. Magierowski. Vehicle Routing Problems for Drone Delivery. arXiv:1608.02305v1, 2016。[记录](https://arxiv.org/abs/1608.02305)；[原文](https://arxiv.org/pdf/1608.02305) | 核对摘要、问题定义及能耗模型与验证相关段落（PDF 物理第1、3、11页）；按本次读到的 2016 预印本引用，不混写最终期刊页码 |
| R4 `pillac2011dynamic` | V. Pillac, M. Gendreau, C. Guéret, A. L. Medaglia. A Review of Dynamic Vehicle Routing Problems. CIRRELT-2011-62, October 2011。[机构原文](https://www.cirrelt.ca/documentstravail/cirrelt-2011-62.pdf) | 封面、信息质量/演化分类及动态问题定义（PDF 物理第1–4页）；该文另有后续期刊版，本次正文依据此报告 |

## 与当前项目的关系

R1 是图最短路径的基础出处。本项目在非负距离权重的可见性图上使用 Dijkstra，应明确属于已有算法复用；这里给出的实现复杂度来自代码分析，不冒充原文结论。[出版记录](https://link.springer.com/article/10.1007/BF01386390)

R2 讨论货车与无人机的配送分工、路径和调度，包括货车发射/回收无人机。本项目配送实验采用固定站点独立往返，没有复现该协同模型，因此不能声称优于其方法或直接套用其收益。[作者说明](https://www.chasemurray.com/research/180-2/)

R3 将多趟配送与能耗约束一起建模，并讨论载荷及电池重量。它提示本项目按距离固定耗电的局限；项目没有复现其能耗标定、混合整数模型或模拟退火算法，不把默认参数称为来自该论文的实测值。[原文与摘要](https://arxiv.org/abs/1608.02305)

R4 按信息随时间变化及其不确定性区分路由问题。本项目属于按释放时刻在线接收订单的确定性仿真，未利用未来订单概率预测；“动态”不能仅指网页动画。本项目还限制为返站后排队，不等同完整动态车辆路径求解。[原报告](https://www.cirrelt.ca/documentstravail/cirrelt-2011-62.pdf)

## 可以怎样定位贡献

工程贡献可以围绕统一运行引擎、可编辑冻结输入、版本/指纹、派单解释和可复现成对实验展开。策略 C 可表述为“在现有可行性检查中加入距离容差筛选和 ETA 排序的启发式扩展”，报告其改善与退化。

不能据这四篇来源声称：首次提出距离与时间联合派单、已解决全局最优、多机安全或真实城市配送。当前没有实现对这些论文的同模型复现，相关工作表是模型定位，不是算法胜负表。正式论文若要论证新颖性，仍需扩大检索、核对后续工作并与导师确认预期。

## 引用使用约定

- 只转述已核对内容，正文每个外部结论紧邻来源；项目数值另链接原始实验，不由文献背书。
- 保留预印本/机构报告的版本，不将读到的旧版本冒充最终发表版。
- 不复制原论文图表；当前结果图应由项目冻结数据生成。
- 学校引用格式尚未提供，BibTeX 为可复用元数据，不声称已符合学校排版要求。
