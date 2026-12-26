import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { BarChart3, CheckCircle2, Database, RefreshCw, ShieldCheck } from 'lucide-react'
import { WorkspaceNavigation, type WorkspacePage } from './WorkspaceNavigation'
import {
  algorithms, algorithmLabels, benchmarkSources, comparisonIssues, completionLabel, filterComparisons,
  loadComparisons, metricText, metricValue, repeatAnalysis, scenarioLabel, scenarioName, strategyObservation,
  type BenchmarkComparison, type BenchmarkResult, type BenchmarkSource,
} from '../services/algorithmBenchmark'
import { onPlatform } from '../services/platformTransport'
import './AlgorithmDashboard.css'

const displayStrategy = (method: keyof typeof algorithmLabels) =>
  onPlatform() ? { shortest: '最短航程', nearest: '就近分配', distance_eta: '里程与时效' }[method] : method

type Unit = 'count' | 'minutes' | 'km' | 'percent'
interface Series { key: string; label: string; color: string }
const orderSeries = [
  { key: 'delivered_count', label: '成功送达', color: '#64cddd' },
  { key: 'rejected_count', label: '拒单', color: '#d5b375' },
  { key: 'failed_count', label: '失败', color: '#df8790' },
]
const sourceError = (e: unknown) => {
  const message = e instanceof Error ? e.message : String(e)
  return message.includes('8001') ? '无法读取实验档案，请检查当前前端的 API 代理与后端服务，然后重试。' : message
}
const shortId = (id: string) => id.slice(0, 12)
const date = (v: string) => new Date(v).toLocaleString('zh-CN', { hour12: false })

function MetricChart({ title, description, results, series, unit, unitLabel }: {
  title: string; description: string; results: BenchmarkResult[]; series: Series[]; unit: Unit; unitLabel: string
}) {
  const divisor = unit === 'minutes' ? 60 : unit === 'km' ? 1000 : unit === 'percent' ? .01 : 1
  const values = results.flatMap(r => series.map(s => metricValue(r, s.key))).filter((v): v is number => v !== null)
  const rawMax = values.length ? Math.max(...values) / divisor : 0
  const power = rawMax > 0 ? 10 ** Math.floor(Math.log10(rawMax)) : 1
  const max = unit === 'percent' ? 100 : Math.max(1, Math.ceil(rawMax / power) * power)
  return <figure className="benchmark-chart">
    <figcaption><h2>{title}</h2><span>{unitLabel}</span></figcaption>
    <p>{description}</p>
    <div className="benchmark-legend">{series.map(s => <span key={s.key}><i style={{ background: s.color }} />{s.label}</span>)}</div>
    <div className="benchmark-axis"><span>0</span>{unit !== 'count' && <span>{(max / 2).toLocaleString('zh-CN', { maximumFractionDigits: 2 })}</span>}<span>{max.toLocaleString('zh-CN')}</span></div>
    {algorithms.map(a => {
      const result = results.find(r => r.algorithm === a)
      if (!result) return null
      return <div className="benchmark-chart-row" key={a}>
        <span className="benchmark-algorithm" title={algorithmLabels[a]}>{displayStrategy(a)}</span>
        <div className="benchmark-lanes">{series.map(s => {
          const value = metricValue(result, s.key)
          const width = value === null ? 0 : value / divisor / max * 100
          return <div className="benchmark-lane" key={s.key}>
            <svg role="img" aria-label={`${a} ${s.label}：${metricText(value, unit)} ${unit === 'percent' ? '' : unitLabel}`} viewBox="0 0 100 10" preserveAspectRatio="none">
              <title>{`${s.label}：${metricText(value, unit)} ${unit === 'percent' ? '' : unitLabel}`}</title>
              <rect width="100" height="10" rx="1" fill="#1d3342" />
              {value !== null && <rect width={width} height="10" rx="1" fill={s.color} />}
            </svg>
            <span>{metricText(value, unit)}</span>
          </div>
        })}</div>
      </div>
    })}
  </figure>
}

export function AlgorithmDashboard({ onNavigate }: { onNavigate: (page: WorkspacePage) => void }) {
  const [sources, setSources] = useState<BenchmarkSource[]>([])
  const [remote, setRemote] = useState<{ source: string; records: BenchmarkComparison[]; loading: boolean; error: string | null }>({ source: '', records: [], loading: true, error: null })
  const [selection, setSelection] = useState({ scene: '', seed: '', id: '' })
  const [rate, setRate] = useState<'all' | 'accepted' | 'delivered'>('all')
  const controllerRef = useRef<AbortController | null>(null)
  const load = useCallback(async (source: string, preserveSelection = false) => {
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setRemote({ source, records: [], loading: true, error: null })
    try {
      const records = await loadComparisons(source, controller.signal)
      if (!controller.signal.aborted) {
        setRemote({ source, records, loading: false, error: null })
        if (!preserveSelection) setSelection({ scene: records[0] ? scenarioName(records[0]) : '', seed: records[0] ? String(records[0].seed) : '', id: '' })
      }
    } catch (e) {
      if (!controller.signal.aborted) setRemote({ source, records: [], loading: false, error: sourceError(e) })
    }
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    void benchmarkSources(controller.signal).then(items => {
      if (controller.signal.aborted) return
      setSources(items)
      const preferred = items.find(s => s.id === 'stage2-4-1' && s.available) ?? items.find(s => s.available)
      if (preferred) void load(preferred.id)
      else setRemote({ source: '', records: [], loading: false, error: '没有可读取的实验档案来源' })
    }).catch(e => { if (!controller.signal.aborted) setRemote({ source: '', records: [], loading: false, error: sourceError(e) }) })
    return () => { controller.abort(); controllerRef.current?.abort() }
  }, [load])
  const scenes = useMemo(() => [...new Set(remote.records.map(scenarioName))], [remote.records])
  const seeds = useMemo(() => [...new Set(filterComparisons(remote.records, selection.scene, '').map(c => c.seed))].sort((a, b) => a - b), [remote.records, selection.scene])
  const filtered = useMemo(() => filterComparisons(remote.records, selection.scene, selection.seed), [remote.records, selection.scene, selection.seed])
  const selected = filtered.find(c => c.id === selection.id) ?? filtered[0]
  const issues = useMemo(() => selected ? comparisonIssues(selected) : [], [selected])
  const repeats = useMemo(() => selected ? repeatAnalysis(remote.records, selected) : null, [remote.records, selected])
  const observation = useMemo(() => selected ? strategyObservation(selected) : null, [selected])
  const denominator = rate === 'all' ? '全部订单' : rate === 'accepted' ? '已受理订单' : '成功送达订单'
  return <main className="algorithm-dashboard">
    <header className="benchmark-header"><a href="#" onClick={e => { e.preventDefault(); onNavigate('overview') }} className="benchmark-brand">SkyMind<span>低空协同</span></a>
      <WorkspaceNavigation active="benchmark" onNavigate={onNavigate} /><span className="benchmark-readonly"><ShieldCheck size={14} />只读评估</span></header>
    <div className="benchmark-scroll">
      <div className="benchmark-content">
        <div className="benchmark-heading"><div><h1>算法评估</h1><p>用同一份场景，观察三种派单策略的真实取舍。</p></div>
          <button type="button" disabled={remote.loading || !remote.source} onClick={() => void load(remote.source, true)}><RefreshCw size={15} />刷新存档</button></div>
        <section className="benchmark-filters" aria-label="实验选择">
          <label>档案来源<select aria-label="档案来源" value={remote.source} disabled={remote.loading && !remote.source} onChange={e => void load(e.target.value)}>
            {!sources.length && <option value="">读取来源…</option>}{sources.map(s => <option key={s.id} value={s.id} disabled={!s.available}>{s.name}{!s.available ? '（不可用）' : ''}</option>)}</select></label>
          <label>实验场景<select aria-label="实验场景" disabled={remote.loading || !scenes.length} value={selection.scene} onChange={e => setSelection({ scene: e.target.value, seed: '', id: '' })}>
            {!scenes.length && <option value="">暂无场景</option>}{scenes.map(s => <option key={s} value={s}>{scenarioLabel(s)}</option>)}</select></label>
          <label>随机种子<select aria-label="随机种子" disabled={remote.loading || !seeds.length} value={selection.seed} onChange={e => setSelection(v => ({ ...v, seed: e.target.value, id: '' }))}>
            <option value="">全部已记录种子</option>{seeds.map(s => <option key={s} value={s}>{s}</option>)}</select></label>
          <label>单次比较记录<select aria-label="单次比较记录" disabled={remote.loading || !filtered.length} value={selected?.id ?? ''} onChange={e => setSelection(v => ({ ...v, id: e.target.value }))}>
            {!filtered.length && <option value="">暂无记录</option>}{filtered.map(c => <option key={c.id} value={c.id}>种子 {c.seed} · {shortId(c.id)} · {date(c.created_at)}</option>)}</select></label>
        </section>
        {remote.loading && <div className="benchmark-message" role="status"><Database size={24} /><strong>正在读取历史比较</strong><span>只查询已存档结果，不启动实验。</span></div>}
        {remote.error && <div className="benchmark-message is-warning" role="alert"><strong>实验档案读取失败</strong><span>{remote.error}</span><button type="button" onClick={() => void load(remote.source || 'workspace')}>重新读取</button></div>}
        {!remote.loading && !remote.error && !selected && <div className="benchmark-message"><BarChart3 size={28} /><strong>这个档案来源还没有比较结果</strong><span>可切换到阶段 2.4.1 固定实验档案。本页不会自动创建实验。</span></div>}
        {!remote.loading && selected && <>
          <section className="benchmark-context"><div><h2>{scenarioLabel(scenarioName(selected))}</h2><p>种子 {selected.seed} <span>比较 ID {selected.id}</span></p></div>
            <span className={`benchmark-validation ${issues.length ? 'is-warning' : ''}`}><CheckCircle2 size={15} />{issues.length ? '不可直接比较' : '可比性已核验'}</span></section>
          {issues.length > 0 && <div className="benchmark-warning" role="alert"><strong>条件不一致，已停止绘图</strong><ul>{issues.map(issue => <li key={issue}>{issue}</li>)}</ul><p>下方保留单次原始结果，不混合计算。</p></div>}
          {selected.result.some(r => r.completion_status !== 'COMPLETED') && <p className="benchmark-warning">本组包含空场景或未完成实验。仅展示已观测指标；未自然完成的结束时刻为 N/A，不能将其视作完整配送表现。</p>}
          <section className="benchmark-kpis" aria-label="当前实验概况">
            <div><span>冻结订单</span><strong>{selected.document.document.orders.length}<small> 单</small></strong></div>
            <div><span>已存策略</span><strong>{selected.result.length}<small> 种</small></strong></div>
            <div><span>相同配置重复</span><strong>{repeats?.records.length ?? 0}<small> 次</small></strong></div>
            <div><span>同组独立种子</span><strong>{repeats?.independentSeeds ?? 0}<small> 个</small></strong></div>
          </section>
          {!issues.length && <section className="benchmark-chart-grid" aria-label="算法指标图表">
            <MetricChart title="订单处理结果" description="绝对数量；失败与拒单分别记录，均不计入送达。" results={selected.result} series={orderSeries} unit="count" unitLabel="单" />
            <div className="benchmark-rate"><label>准时率分母<select aria-label="准时率分母" value={rate} onChange={e => setRate(e.target.value as typeof rate)}><option value="all">全部订单</option><option value="accepted">已受理订单</option><option value="delivered">成功送达订单</option></select></label>
              <MetricChart title="准时送达率" description={`准时送达数 ÷ ${denominator}，不是配送成功率。`} results={selected.result} series={[{ key: `on_time_rate_${rate}`, label: denominator, color: '#64cddd' }]} unit="percent" unitLabel="%" /></div>
            <MetricChart title="配送时间" description="仅成功送达订单；从订单释放到送达，包含等待。" results={selected.result} series={[{ key: 'average_delivery_seconds', label: '平均', color: '#64cddd' }, { key: 'p95_delivery_seconds', label: 'P95', color: '#9baecc' }]} unit="minutes" unitLabel="分钟" />
            <MetricChart title="已执行飞行距离" description="模型水平航程；已截断故障取消及尚未执行的航段。" results={selected.result} series={[{ key: 'executed_horizontal_distance_m', label: '已执行航程', color: '#8ba7d5' }]} unit="km" unitLabel="公里" />
            <MetricChart title="仿真自然结束时刻" description="包含返站与模拟应急过程；达到时限不视作自然完成。" results={selected.result} series={[{ key: 'simulation_end_time_seconds', label: '自然结束', color: '#80b9ab' }]} unit="minutes" unitLabel="分钟" />
            <article className="benchmark-observation"><div><CheckCircle2 size={20} /><h2>相同结果，也保留证据</h2></div><code>shortest / distance_eta</code><strong>{observation?.kind === 'same-decisions' ? '指标与决策记录一致' : observation?.kind === 'same-metrics' ? '指标相同，决策不同' : observation?.kind === 'different' ? '展示指标存在差异' : '证据尚不足'}</strong><p>{observation?.text}</p><span>距离容差：{metricText(selected.document.distance_tolerance, 'percent')}。未修改策略制造差异。</span></article>
          </section>}
          <section className="benchmark-data"><div className="benchmark-section-heading"><h2>单次原始结果</h2><span>同一场景 / 种子 {selected.seed} / 本次比较</span></div>
            <p>准时率分母为全部订单；N/A 表示缺失、零样本或未完成。窄屏可横向滚动表格。</p>
            <div className="benchmark-table-wrap" role="region" aria-label="单次原始结果表，可横向滚动" tabIndex={0}><table><caption className="benchmark-sr-only">当前比较三种策略的实际观测，时间单位为仿真分钟，距离为公里。</caption>
              <thead><tr>{['策略', '运行结果', '受理', '送达', '拒单', '失败', '迟到送达', '全单准时率', '平均 min', 'P95 min', '执行 km', '结束 min'].map(t => <th key={t} scope="col">{t}</th>)}</tr></thead>
              <tbody>{selected.result.map(r => <tr key={r.algorithm}><th scope="row" title={algorithmLabels[r.algorithm]}>{displayStrategy(r.algorithm)}</th><td><span className={`benchmark-status ${r.completion_status !== 'COMPLETED' ? 'is-warning' : ''}`}>{completionLabel(r.completion_status)}</span></td>
                {['accepted_count', 'delivered_count', 'rejected_count', 'failed_count', 'late_delivered_count'].map(k => <td key={k}>{metricText(metricValue(r, k), 'count')}</td>)}
                <td>{metricText(metricValue(r, 'on_time_rate_all'), 'percent')}</td><td>{metricText(metricValue(r, 'average_delivery_seconds'), 'minutes')}</td><td>{metricText(metricValue(r, 'p95_delivery_seconds'), 'minutes')}</td><td>{metricText(metricValue(r, 'executed_horizontal_distance_m'), 'km')}</td><td>{metricText(metricValue(r, 'simulation_end_time_seconds'), 'minutes')}</td></tr>)}</tbody>
            </table></div>
            <p className="benchmark-note">Wh 能耗尚不支持。送达时长样本只包含成功送达订单，比较拒单率不同的策略时应同时查看绝对数量。</p>
          </section>
          <section className="benchmark-data"><div className="benchmark-section-heading"><h2>确定性重复记录</h2><span>{repeats?.sameResults ? '对应结果指纹一致' : '重复结果缺失或存在差异'}</span></div>
            <p>同一配置、同一种子的重复用于检查复现性，不计为新的独立随机样本；不进行显著性推断。</p>
            {!!repeats?.excluded && <p className="benchmark-warning">同名场景和相同种子下还有 {repeats.excluded} 份协议、版本不同或未通过校验的记录，已排除，未混入本组。</p>}
            <div className="benchmark-table-wrap" role="region" aria-label="确定性重复记录表，可横向滚动" tabIndex={0}><table><thead><tr><th>策略</th><th>单次比较</th><th>关联运行</th><th>结果指纹</th><th>送达 / 拒单 / 失败</th></tr></thead>
              <tbody>{algorithms.flatMap(a => (repeats?.records ?? []).map((c, i) => {
                const r = c.result.find(r => r.algorithm === a)!
                return <tr key={`${c.id}-${a}`} className={c.id === selected.id ? 'is-selected' : ''}><th scope="row" title={algorithmLabels[a]}>{displayStrategy(a)}</th><td><button type="button" aria-label={`查看重复 ${i + 1} ${displayStrategy(a)}`} onClick={() => setSelection(v => ({ ...v, id: c.id }))}>{i + 1} · {shortId(c.id)}</button></td><td><code title={r.associated_run_id}>{shortId(r.associated_run_id)}</code></td><td><code title={r.result_fingerprint}>{shortId(r.result_fingerprint)}</code></td><td>{['delivered_count', 'rejected_count', 'failed_count'].map(k => metricText(metricValue(r, k), 'count')).join(' / ')}</td></tr>
              }))}</tbody></table></div>
          </section>
          <details className="benchmark-conditions"><summary>实验条件与可比性说明</summary><dl>
            <div><dt>场景版本 ID</dt><dd>{selected.scenario_id}</dd></div><div><dt>完整场景指纹</dt><dd>{selected.scenario_fingerprint}</dd></div>
            <div><dt>仿真协议</dt><dd>起点 {selected.document.simulation_start_seconds} 秒；步长 {selected.document.step_seconds} 秒；上限 {selected.document.max_sim_seconds} 秒</dd></div>
            <div><dt>释放 / 故障计划</dt><dd>{selected.document.release_schedule?.length ?? 'N/A'} 条订单释放，{selected.document.fault_plan?.length ?? 'N/A'} 条故障计划；条件相同不保证故障后果相同</dd></div>
            <div><dt>运行内核</dt><dd>{String(selected.runtime_version.engine)} / Python {String(selected.runtime_version.python)}</dd></div><div><dt>源码指纹</dt><dd>{String(selected.runtime_version.runtime_source_sha256)}</dd></div>
            <div><dt>比较依据</dt><dd>校验比较与子运行 ID、场景指纹、种子、协议、策略参数、实际初始状态和软件版本。图表只显示当前一份比较，不跨条件汇总。</dd></div>
            <div><dt>统计边界</dt><dd>准时率分母可切换；未完成运行不补造自然结束时刻。确定性重复不增加种子数，两个种子不足以产生显著性结论。</dd></div>
          </dl><details><summary>查看冻结协议原文</summary><pre>{JSON.stringify(selected.document, null, 2)}</pre></details>
            <details><summary>策略参数与原始警告</summary><pre>{JSON.stringify(selected.result.map(r => ({ algorithm: r.algorithm, parameters: r.policy_parameters, completion: r.completion_status, warnings: r.warnings })), null, 2)}</pre></details>
          </details>
          <footer className="benchmark-footer"><Database size={13} />来源：{sources.find(s => s.id === remote.source)?.name} · 每来源最近 100 组比较 · 仅 GET 查询</footer>
        </>}
      </div>
    </div>
  </main>
}
