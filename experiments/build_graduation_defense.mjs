// Uses the bundled Artifact Tool, without installing or modifying its dependencies.
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import crypto from 'node:crypto';
import { pathToFileURL } from 'node:url';

const root = path.resolve(import.meta.dirname, '..');
const runtime = process.env.MOZI_ARTIFACT_RUNTIME ?? path.join(os.homedir(), '.cache/codex-runtimes/codex-primary-runtime/dependencies');
process.env.RUNTIME_NODE_MODULES = path.join(runtime, 'node/node_modules');
process.env.RUNTIME_NODE = path.join(runtime, 'node/bin/node.exe');
process.env.RUNTIME_PYTHON = path.join(runtime, 'python/python.exe');
const skill = process.env.MOZI_PRESENTATION_SKILL ?? path.join(os.homedir(), '.codex/plugins/cache/openai-primary-runtime/presentations/26.1015.12040/skills/presentations');
const { Presentation, PresentationFile } = await import(pathToFileURL(path.join(runtime, 'node/node_modules/@oai/artifact-tool/dist/artifact_tool.mjs')).href);
const { finalizePresentation, applyPresentationChartFont } = await import(pathToFileURL(path.join(skill, 'container_tools/artifact_tool_utils.mjs')).href);
const staging = path.join(root, 'logs/graduation-deck');
const output = path.join(root, 'docs/graduation-defense');
const finalPath = path.join(output, 'skymind-defense.pptx');
try {
  await fs.access(finalPath);
  throw new Error(`Final deck already exists; move it to an explicit backup before creating another: ${finalPath}`);
} catch (error) {
  if (error.code !== 'ENOENT') throw error;
}
await fs.mkdir(staging, { recursive: true });
await fs.mkdir(output, { recursive: true });
const font = 'Microsoft YaHei';
const colors = { navy: '#142D40', teal: '#087F8C', muted: '#526777', pale: '#EDF3F6', ink: '#1A3242', orange: '#B65E21' };
const p = Presentation.create({ slideSize: { width: 1600, height: 900 } });
const notes = [];
const sourceFiles = new Set();
async function csv(relative) {
  sourceFiles.add(relative);
  const [header, ...rows] = (await fs.readFile(path.join(root, relative), 'utf8')).trim().split(/\r?\n/);
  const keys = header.split(',');
  return rows.map(line => Object.fromEntries(line.split(',').map((value, i) => [keys[i], value])));
}
const batch = 'experiments/graduation_results/three-strategy-20261018-01';
const summary = await csv(`${batch}/summary.csv`);
const paired = await csv(`${batch}/paired_summary.csv`);
function mean(strategy, metric) { return Number(summary.find(r => r.config_id === 'M0' && r.strategy === strategy && r.metric === metric).mean); }
function text(slide, value, x, y, w, h, size = 30, color = colors.ink, bold = false) {
  const shape = slide.shapes.add({ geometry: 'textbox', position: { left: x, top: y, width: w, height: h }, fill: 'none', line: { fill: 'none', width: 0 } });
  shape.text = value;
  shape.text.style = { typeface: font, fontSize: size, color, bold, insets: 0 };
  return shape;
}
function slide(title, note, sources = []) {
  const s = p.slides.add();
  const n = p.slides.items.length;
  s.background.fill = '#FFFFFF';
  text(s, 'SKYMIND  /  配送仿真实验', 72, 35, 1350, 38, 23, colors.teal, true);
  text(s, title, 72, 100, 1456, 100, 49, colors.navy, true);
  text(s, '合成仿真 · 不含真机控制', 72, 847, 1250, 32, 20, colors.muted);
  text(s, `${String(n).padStart(2, '0')} / 12`, 1400, 847, 150, 32, 20, colors.muted);
  s.speakerNotes.text = `${note}\n\n来源：\n${sources.join('\n')}`;
  notes.push({ title, note, sources });
  for (const src of sources) if (!src.startsWith('http')) sourceFiles.add(src);
  return s;
}
function table(s, values, { y = 235, height = 430, widths, size = 29 } = {}) {
  const t = s.tables.add({ rows: values.length, columns: values[0].length, left: 72, top: y, width: 1456, height, values, ...(widths ? { columnWidths: widths } : {}) });
  t.borders.assign({ fill: '#DCE5EA', width: 1, style: 'solid' });
  for (let r = 0; r < values.length; r++) for (let c = 0; c < values[0].length; c++) {
    const cell = t.getCell(r, c);
    cell.fill = r === 0 ? colors.navy : r % 2 ? '#F2F6F8' : '#FFFFFF';
    cell.text.style = { typeface: font, fontSize: size, color: r === 0 ? '#FFFFFF' : colors.ink, bold: r === 0, insets: 14, verticalAlignment: 'middle' };
  }
  return t;
}
function paragraphs(s, items, { y = 235, gap = 140, size = 35, width = 1400 } = {}) {
  items.forEach((value, i) => text(s, value, 72, y + i * gap, width, gap - 20, size));
}

{
  const s = slide('城市低空配送\n任务调度与仿真实验', '本课题实现了可编辑、可保存、可回放的配送实验工具，并在冻结输入上比较三种逐单派单规则。研究范围是合成场景和确定性仿真；全国城市仅作为独立局部场景中心，不涉及跨省航线。题目暂用工作名称，作者、学校和最终题目需按任务书补齐。', ['docs/graduation-research-plan.md']);
  s.shapes.items[1].text.style = { typeface: font, fontSize: 70, bold: true, color: colors.navy, insets: 0 };
  s.shapes.items[1].position = { left: 72, top: 200, width: 1456, height: 240 };
  text(s, '距离、等待与服务数量的取舍', 72, 500, 1400, 80, 42, colors.teal);
  text(s, 'SkyMind  /  毕业设计答辩内容稿', 72, 635, 1400, 60, 30, colors.muted);
}
{
  const s = slide('研究问题与评价目标', '本课题把问题限定为：同一批订单、相同资源和约束下，改变候选飞机的选择规则，会怎样影响完整往返航程、排队等待和可服务订单数量。总航程较短可能只是服务更少，因此不能只看一个数字。所有结论同时报告送达数，时间指标按各自服务集合统计，并补充共同服务分析。', ['docs/graduation-experiment-matrix.md', 'docs/graduation-policy-results.md']);
  paragraphs(s, ['01  距离优先，会不会让订单等待更久？', '02  允许少量单步距离增幅，能否更早送达？', '03  订单分批到达后，这些差异是否稳定？']);
  text(s, '共同观察：送达数 · 拒单原因 · 往返航程 · 等待与送达时间', 72, 720, 1456, 65, 30, colors.teal, true);
}
{
  const s = slide('模型范围与仿真假设', '路线为所属站点、取货点、送货点、原站点的独立往返，不途中拼单。矩形障碍有30米缓冲，可见性图用Dijkstra寻找图上最短路。电耗和服务停留均为仿真假设，没有用真实飞行记录校准；固定高度层也不证明多机时空安全。', ['docs/graduation-model-and-algorithms.md', 'algorithms/city_delivery.py']);
  table(s, [['对象', '当前设定', '边界'], ['空间', '城市中心东西、南北各 ±10 km', '局部平面近似'], ['路线', '站点 → 取货 → 送货 → 返站', '矩形障碍 + 30 m 缓冲'], ['资源', '载重、电量储备、相对送达时限', '距离电耗 1.5%/km'], ['运行', '独立往返、固定巡航高度层', '无拼单、无共享充电位']], { height: 430, widths: [190, 740, 526], size: 29 });
  text(s, '地图可行路线 ≠ 真实飞行安全；参数来源标为“仿真假设”', 72, 725, 1456, 75, 30, colors.orange, true);
}
{
  const s = slide('三种派单规则', '每单先按相同约束得到可行候选，再改变排序。A选择完整往返距离最短，B选择站点到取货点直线距离最近，但实际执行同样绕障。C在距离不超过当前最短可行候选的1加epsilon倍范围内选择预计送达最早，epsilon为零时回退A。5%是单次选择阈值，不能解释为全局航程只增加5%。未做全面新颖性检索，不宣称首创。', ['backend/delivery_policy.py', 'docs/graduation-model-and-algorithms.md']);
  table(s, [['规则', '候选选择', '取舍'], ['A  完整往返距离优先', '完整往返距离最短', '可能增加队列等待'], ['B  就近取货', '站点至取货点直线距离最近', '忽略完整往返评分'], ['C  距离容差内早送达', 'L ≤ (1 + ε)Lmin，再按送达时刻', '本轮 ε = 0.05']], { height: 380, widths: [435, 635, 386], size: 28 });
  text(s, '共同条件：订单顺序、绕障、载重、电量、时限与稳定同分规则', 72, 690, 1456, 72, 30, colors.teal, true);
  text(s, 'C 是可解释启发式；没有全局最优保证', 72, 770, 1456, 55, 28, colors.orange);
}
{
  const s = slide('场景、运行与实验共用一个引擎', '前端地图编辑草稿，保存后形成带指纹的不可变版本。实时运行与离线评估共享DeliveryRun；实验比较不重新抽样订单。草稿修改后旧结果会标为旧输入，导出受到限制。数据库保存版本、实验与运行检查点；暂停后时钟停止，重启不补跑停机时长。', ['backend/delivery_scenarios.py', 'backend/delivery_evaluation.py', 'backend/delivery_runtime.py', 'docs/delivery-scenario-workbench.md']);
  table(s, [['层次', '职责', '防止的错误'], ['场景版本', '冻结输入、指纹、父版本与 SQLite 保存', '用旧结果解释新场景'], ['运行引擎', '仿真时钟、队列、电量与订单状态', '受理被当成送达'], ['评估与归档', '共享引擎、同输入比较、源码快照', '网页和离线各算一套'], ['前端工作台', '拖拽编辑、逐单解释、回放与导出', '只有动画，没有可核对结果']], { height: 430, widths: [230, 775, 451], size: 28 });
  text(s, '可追溯链：输入指纹 → 算法与参数 → 任务结果 → 汇总与复算', 72, 725, 1456, 85, 31, colors.teal, true);
}
{
  const image = 'docs/graduation-evidence/20261019-final/edited-scene.png';
  const s = slide('可重复使用的实验工作流', '实际演示中已用鼠标移动站点和拉伸矩形障碍，保存后运行三策略比较，再回放所选订单。Esc取消拖动后位置不变，相机控制恢复。图为本项目实际页面，不是效果设计稿。演示场景为六单，与正式30单M0实验分开解释。', [image, 'docs/delivery-scenario-workbench.md']);
  s.images.add({ blob: new Uint8Array(await fs.readFile(path.join(root, image))), contentType: 'image/png', alt: '实际页面：站点移动与障碍角点调整后的配送场景', fit: 'contain', position: { left: 72, top: 220, width: 1000, height: 600 } });
  text(s, '选择示例\n\n拖拽编辑\n\n保存版本\n\n比较、解释与回放', 1110, 245, 418, 520, 34, colors.navy, true);
}
{
  const s = slide('冻结输入与实验设计', '主实验11种配置、每种20个固定种子、三策略合计660次。敏感性另计算60次，5%阈值复用主实验。动态实验在相同空间输入上冻结释放时刻，三种到达间隔共180次，其中0秒组与静态M0重复，不能算成新增独立样本。每个批次均保留源码和输入并独立重算。', ['docs/graduation-experiment-matrix.md', 'docs/graduation-policy-results.md', 'docs/graduation-dynamic-results.md']);
  table(s, [['实验', '设置', '实际运行数'], ['主实验', '11 配置 × 20 种子 × 3 策略', '660'], ['阈值敏感性', 'M0；ε = 0、0.03、0.10', '额外 60'], ['动态到达', '0 / 60 / 120 s；每组 20 输入 × 3 策略', '180'], ['边界与保存', 'F1–F7 三策略；F8 独立 SQLite', '21 次评估 + 隔离检查']], { height: 430, widths: [265, 850, 341], size: 28 });
  text(s, '订单池、障碍池固定取前缀；只改变研究因素，保留逐单原始输出', 72, 725, 1456, 80, 30, colors.teal, true);
}
{
  const metrics = [['送达数 / 30 单', 'delivered', 1], ['完整往返航程 km', 'planned_distance_m', 1000], ['平均等待 min', 'average_wait_seconds', 60], ['平均送达 min', 'average_delivery_seconds', 60]];
  // Metric keys are deliberately checked against the archived CSV before export.
  const known = new Set(summary.map(r => r.metric));
  for (const m of metrics) if (!known.has(m[1])) throw new Error(`Missing source metric: ${m[1]}; available=${[...known]}`);
  const s = slide('M0 均值显示距离与时间的取舍', '这是20个固定种子的均值，M0为30单同时到达、4架飞机、4个障碍和30分钟相对时限。C的均值航程较低，但送达数也略少。A相对B航程较短而等待更长。时间均值只包含各自送达订单，服务集合不同，因此下一页还需要看成对差值的不确定性。', [`${batch}/summary.csv`, 'docs/graduation-policy-results.md']);
  table(s, [['指标', 'A 距离优先', 'B 就近取货', 'C 容差内早送达'], ...metrics.map(([label, metric, scale]) => [label, ...['shortest', 'nearest', 'distance_eta'].map(key => (mean(key, metric) / scale).toFixed(2))])], { height: 430, widths: [460, 325, 325, 346], size: 31 });
  text(s, '20 种子均值；服务集合不同，不能只凭均值宣布策略获胜', 72, 725, 1456, 75, 31, colors.orange, true);
}
{
  const metricRows = [['送达数 / 单', 'delivered', 1], ['总往返航程 / km', 'planned_distance_m', 1000], ['平均等待 / s', 'average_wait_seconds', 1]];
  const rows = metricRows.map(([label, metric, scale]) => {
    const direct = paired.find(r => r.config_id === 'M0' && r.left === 'distance_eta' && r.right === 'shortest' && r.metric === metric);
    const reverse = paired.find(r => r.config_id === 'M0' && r.right === 'distance_eta' && r.left === 'shortest' && r.metric === metric);
    if (!direct && !reverse) throw new Error(`Missing paired metric ${metric}`);
    const r = direct ?? reverse;
    const diff = Number(r.mean) * (direct ? 1 : -1) / scale;
    const low = (direct ? Number(r.ci95_low) : -Number(r.ci95_high)) / scale;
    const high = (direct ? Number(r.ci95_high) : -Number(r.ci95_low)) / scale;
    return [label, diff.toFixed(2), `[${low.toFixed(2)}, ${high.toFixed(2)}]`, '跨过 0'];
  });
  const s = slide('关键成对区间跨过 0', '本页比较同一种子下C减A的差值，使用种子为重抽样单位的bootstrap区间。负航程和负等待表示C均值更小，但三个区间都跨过零，不能宣称稳定优势。阈值敏感性结果也并非单调改善，所提出的是可以检验的调度规则与实验工具，而非已证明全面更优的算法。', [`${batch}/paired_summary.csv`, 'docs/graduation-policy-results.md']);
  table(s, [['M0：C − A', '均值差', '95% bootstrap 区间', '解释'], ...rows], { height: 380, widths: [400, 245, 555, 256], size: 31 });
  text(s, '研究结论：观察到权衡，当前证据没有证明 C 稳定优于 A', 72, 695, 1456, 100, 36, colors.orange, true);
}
{
  const groups = await Promise.all([0, 60, 120].map(i => csv(`experiments/graduation_results/dynamic-i${i}-20261018-01/summary.csv`)));
  const values = key => groups.map(rows => Number(rows.find(r => r.config_id === 'M0' && r.strategy === key && r.metric === 'delivered').mean));
  const s = slide('动态到达：按同一间隔比较策略', '图中每个柱是20个种子的平均送达数。0、60、120秒分别意味着订单到达跨度为0、29和58分钟，跨组时系统得到更多执行时间，不能把送达数上升归因于算法。应比较每一间隔内A、B、C的成对差异；关键区间仍没有显示稳定优势。调度只接收已释放订单，不提前偷看未来订单。', ['docs/graduation-dynamic-results.md', ...[0, 60, 120].map(i => `experiments/graduation_results/dynamic-i${i}-20261018-01/summary.csv`)]);
  const chart = s.charts.add('bar', { position: { left: 72, top: 220, width: 1456, height: 475 }, title: '仿真送达数：每组 20 种子均值（单 / 30 单）', titleTextStyle: { fontSize: 29, fill: colors.ink }, categories: ['0 s', '60 s', '120 s'], series: [{ name: 'A 距离优先', values: values('shortest'), fill: colors.navy }, { name: 'B 就近取货', values: values('nearest'), fill: '#A5B6C2' }, { name: 'C 容差内早送达', values: values('distance_eta'), fill: colors.teal }], barOptions: { direction: 'column', grouping: 'clustered', gapWidth: 110 }, hasLegend: true, legend: { position: 'bottom', textStyle: { fontSize: 25 } }, xAxis: { textStyle: { fontSize: 27 }, title: '订单释放间隔' }, yAxis: { min: 0, max: 30, majorUnit: 5, numberFormatCode: '0', textStyle: { fontSize: 25 }, majorGridlines: { fill: '#DCE5EA', width: 1, style: 'solid' } }, dataLabels: { showValue: true, position: 'outEnd', numberFormatCode: '0.00', textStyle: { fontSize: 22 } }, chartFill: '#FFFFFF' });
  applyPresentationChartFont(chart, { fontFamily: font });
  text(s, '到达跨度分别为 0 / 29 / 58 min；跨组增加不能归因于策略', 72, 755, 1456, 65, 29, colors.orange, true);
}
{
  const s = slide('边界场景与保存隔离', '独立边界套件实际运行了21次三策略评估，并用独立SQLite检查保存与恢复。低电量案例允许先充电，不能误报为一律拒单。零距离案例仍有取送各30秒停留。同分时使用稳定编号。保存隔离验证原版本和运行不因草稿修改而变化；这些检查不等同真实飞行故障安全验证。', ['docs/graduation-failure-cases.md', 'experiments/graduation_results/failure-cases-20261018-02/verification.json']);
  table(s, [['场景', '检查结果'], ['F1 零订单 / F2 超载', '正常空结果；载重不足明确拒单'], ['F3 障碍内端点 / F4 超时', '不可规划与超过时限分别说明原因'], ['F5 低电量 / F6 超航程', '先充电再出发；满电仍不可行则拒单'], ['F7 零距离与同分', '保留服务停留，按稳定编号分配'], ['F8 保存与恢复隔离', '原输入不变；新版本指纹不同且可重开']], { height: 485, widths: [580, 876], size: 29 });
  text(s, '完整用例、逐机候选、拒单原因和路线均保留在归档', 72, 750, 1456, 70, 29, colors.teal, true);
}
{
  const s = slide('结论、限制与后续工作', '本课题已具备实验工具、共享仿真引擎和可复核研究结果。观察到距离、等待和服务数量的取舍，未证明C普遍优于基线。局限包括合成订单、理想化电耗、二维静态障碍、固定高度层、没有共享充电位和飞行动力学。下一步先加可研究的资源约束，再使用有来源的数据校准；PX4仅在任务书需要时作为后续软件仿真，不作为当前完成依据。', ['docs/graduation-thesis-draft.md', 'docs/graduation-progress.md']);
  paragraphs(s, ['已完成：可编辑场景、版本保存、共享引擎与成对实验', '研究发现：距离、等待与服务数量存在取舍，优势不稳定', '适用边界：合成订单、理想化电耗与二维静态障碍', '下一步：共享充电位与起降排队 → 数据校准 → 飞控软件仿真'], { gap: 125, size: 32 });
}

await (await PresentationFile.exportPptx(p)).save(path.join(staging, 'candidate.pptx'));
await fs.writeFile(path.join(output, 'speaker-notes.md'), '# SkyMind 答辩讲稿\n\n建议 8–10 分钟。工作题目、院校与作者信息请按任务书填写。\n\n' + notes.map((n, i) => `## ${i + 1}. ${n.title.replaceAll('\n', ' ')}\n\n${n.note}\n\n来源：${n.sources.join('；')}\n`).join('\n'), 'utf8');
const hashes = {};
for (const relative of sourceFiles) hashes[relative] = crypto.createHash('sha256').update(await fs.readFile(path.join(root, relative))).digest('hex');
await fs.writeFile(path.join(staging, 'source-manifest.json'), JSON.stringify({ format: 'skymind-defense-sources-v1', font_policy: { basis: 'design', families: [font] }, files: hashes }, null, 2));
const result = await finalizePresentation({ workspaceDir: root, candidatePath: path.join(staging, 'candidate.pptx'), finalPath: path.join(output, 'skymind-defense.pptx'), pythonExecutable: path.join(runtime, 'python/python.exe'), integrityValidatorPath: path.join(skill, 'container_tools/inspect_presentation_package_integrity.py'), layoutValidatorPath: path.join(skill, 'container_tools/inspect_presentation_layout_geometry.py'), explicitTotalSlideCount: 12, requiredNativeTableOwnerSlides: [3, 4, 5, 7, 8, 9, 11], requiredNativeChartOwnerSlides: [10], materializeLiteralChartWorkbooks: true, fontPolicy: { basis: 'design', families: [font] }, layoutArgs: ['--expected-slide-size-emu', '15240000,8572500', '--validate-heading-fit', ...[3, 4, 5, 7, 8, 9, 11].flatMap(n => ['--require-native-table-slide', String(n)])], verifyArtifactToolImport: true, receiptPath: path.join(staging, 'validation.json') });
console.log(JSON.stringify(result));
