# 论文图表与重绘

日期：2026-10-18。已从通过核验的归档生成并实际查看两张图。每张提供PNG、SVG和PDF，同时保存作图数据CSV、环境版本及来源哈希；没有手工绘制或填入改善曲线。

- [静态成对差值PNG](graduation-figures/20261018-01/static-paired-effects.png)、[SVG](graduation-figures/20261018-01/static-paired-effects.svg)、[PDF](graduation-figures/20261018-01/static-paired-effects.pdf)：每配置20种子，C−A的送达数、总航程、平均等待差与95%配对bootstrap区间。
- [动态到达PNG](graduation-figures/20261018-01/dynamic-arrivals.png)、[SVG](graduation-figures/20261018-01/dynamic-arrivals.svg)、[PDF](graduation-figures/20261018-01/dynamic-arrivals.pdf)：左为每种释放间隔的服务均值，右为C−A等待差及区间。左图没有误差条，不把它写成显著性比较。
- [图表清单与来源](graduation-figures/20261018-01/figures.json)：生成脚本SHA-256、Matplotlib/Python及依赖版本、4个来源批次与分析哈希、静态核验结果和图表文件哈希。

图表英文坐标采用可移植字体，论文中附中文图题和指标解释；可用SVG/PDF插入论文或答辩。0s控制组与静态M0等价，跨间隔释放跨度不同，不将这些点当作额外独立证据。

## 重绘命令

```powershell
Set-Location E:\mozi
$env:PYTHONPATH = 'E:\mozi;E:\mozi\backend'
backend\.venv\Scripts\python.exe -m pip install -r experiments/requirements-research.txt
backend\.venv\Scripts\python.exe -m experiments.plot_graduation --static experiments/graduation_results/three-strategy-20261018-01 --dynamic experiments/graduation_results/dynamic-i0-20261018-01 experiments/graduation_results/dynamic-i60-20261018-01 experiments/graduation_results/dynamic-i120-20261018-01 --output docs/graduation-figures/my-redraw
```

输出目录不得已存在。脚本先检查来源归档完整性、约束和统计，再绘图；不会自动重跑所有仿真，不能把“重绘完成”当作独立运行验证。批次的完整重算证据保留在各自 `verification.json`。

当前已实测环境为Windows、Python3.11.9、Matplotlib3.11.2。其他环境的字体或PDF元数据可能不同，不要求图像二进制逐字一致；数值CSV、输入与分析绑定需要一致。
