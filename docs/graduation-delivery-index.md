# 纯仿真毕设材料索引

更新：2026-10-19。已形成可演示系统、可核对研究结果和答辩内容包。学校模板、作者信息、导师审阅与正式提交不在已完成验证之列；不虚构真机或算法创新证明。

## 先看这些

| 材料 | 入口 | 用途 |
|---|---|---|
| 本机运行 | [启动说明](graduation-startup.md) | 启动、排查旧进程、恢复历史 |
| 论文内容 | [六章内容初稿](graduation-thesis-draft.md) | 根据任务书审阅、扩写和排版 |
| 答辩 PPT | [可编辑 12 页](graduation-defense/skymind-defense.pptx) | 研究问题、模型、三策略、实验和限制 |
| 答辩 PDF | [静态备份](graduation-defense/skymind-defense.pdf) | 避免投影端 PPT 渲染差异 |
| 逐页讲稿 | [讲稿](graduation-defense/speaker-notes.md) | 约 8–10 分钟内容，按个人语速调整 |
| 备用演示 | [85 秒真实页面录像](graduation-defense/skymind-demo.mp4) | 数值编辑、保存比较、方案回放，无音轨 |
| 常见追问 | [答辩问题与回答边界](graduation-defense/questions.md) | 准备研究方法、拒单、复现和模型限制 |
| 实测证据 | [最终验收记录](graduation-final-verification.md) | 区分代码确认、运行验证和未验证 |

论文为 Markdown 内容稿；没有伪称已生成学校 Word 提交稿。幻灯片表格、图表使用原生对象，图中数据来自已归档 CSV。当前参数是仿真假设，未用真实城市数据校准。

## 研究结果与来源

- [模型、伪代码与复杂度](graduation-model-and-algorithms.md)。
- [主矩阵与公平比较规则](graduation-experiment-matrix.md)。
- [三策略、敏感性与共同服务分析](graduation-policy-results.md)。
- [动态到达结果与限制](graduation-dynamic-results.md)。
- [8 类边界场景](graduation-failure-cases.md)。
- [图表及原始数据入口](graduation-figures.md)。
- [原始文献选读范围](graduation-literature.md)与 [BibTeX](graduation-references.bib)。
- [可复现命令与源码快照说明](graduation-batch-guide.md)。

正式三策略主实验为 220 份冻结输入、660 次运行；敏感性额外 60 次；动态扩展 180 次，含与静态 M0 重复的 0s 控制组。不要把重复计算和独立复算次数当成新增独立样本。

最关键的结论是：观察到航程、等待和服务数量的取舍，关键成对区间跨过零，没有证据证明第三策略稳定获胜。不要将部分更好的示例写成普遍优势。

## 交付后自己需要掌握

能解释一单从下单到返站的全部时间构成；能手算三架飞机的候选排序；能说明障碍缓冲、拒单与电量规则；能重开历史、核对输入指纹并复现一个小批次。对 AI 生成后已经运行核验的部分说明核验方法，对尚不能解释的部分先学习和核对，不作个人独立实现的虚假声明。
