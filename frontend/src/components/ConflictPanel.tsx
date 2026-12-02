import { memo, useState } from 'react'
import { analysisPage, geometry, type ConflictResponse, type ProximityEvent } from '../services/conflictAnalysis'
export const ConflictPanel = memo(function ConflictPanel({ analysis, error, time, select, demo, exitDemo }: {
  analysis: ConflictResponse | null; error: string | null; time: number
  select: (event: ProximityEvent) => void; demo: () => void; exitDemo: () => void
}) {
  const [page, setPage] = useState(0), [gapPage, setGapPage] = useState(0)
  const r = analysis?.result, events = analysisPage(r?.events ?? [], page), gaps = analysisPage(r?.unknown ?? [], gapPage)
  const total = r ? r.stats.known_pair_seconds + r.stats.unknown_pair_seconds : 0
  return <section className="conflict-panel" aria-label="只读空间冲突分析">
    <h3>{analysis?.synthetic ? '合成测试 · 与真实档案隔离' : '只读空间冲突分析'}</h3>
    {error ? <p role="alert">{error}</p> : !analysis ? <p>正在校验分析输入…</p> : analysis.status === 'not_analyzed' ? <p>尚未分析，不能推断风险为零。</p> : r && <>
      <p>已分析 · {r.analysis_version}<br />水平 ≤ {r.config.horizontal_m} m 且垂直 ≤ {r.config.vertical_m} m</p>
      <p>检出接近事件：{r.events.length}<br />无法判定区间记录：{r.unknown.length} · 设备对时间 {total ? (100 * r.stats.unknown_pair_seconds / total).toFixed(2) + '%' : 'N/A'}</p>
      <p>软件仿真筛查，无法据此证明所有轨迹安全。</p>
      <details><summary>输入指纹</summary><code>{r.input_fingerprint}</code></details>
      <nav aria-label="冲突事件时间轴">{events.items.map(e => <button key={e.id} type="button" aria-current={e.start <= time && time <= e.end ? 'step' : undefined} onClick={() => select(e)}>
        {e.pair.join(' / ')} · {e.start.toFixed(2)}–{e.end.toFixed(2)} 秒<br />最接近 {e.minimum.time.toFixed(2)} 秒 · H {e.minimum.horizontal_m.toFixed(2)} m / V {e.minimum.vertical_m.toFixed(2)} m / 3D {e.minimum.distance_3d_m.toFixed(2)} m
      </button>)}</nav>
      <button disabled={!events.index} onClick={() => setPage(events.index - 1)}>冲突上一页</button><span> {events.index + 1}/{events.pages} </span><button disabled={events.index + 1 === events.pages} onClick={() => setPage(events.index + 1)}>冲突下一页</button>
      {events.items.map(e => <details key={e.id}><summary>原始位置证据 · {e.pair.join('/')}{!geometry(e) ? ' · 缺少可靠位置，不绘制' : ''}</summary><pre>{JSON.stringify(e.minimum, null, 2)}</pre></details>)}
      <details><summary>无法判定区间 · 不绘制推测位置</summary>
        {gaps.items.map((g, i) => <p key={i} aria-current={g.start <= time && time <= g.end ? 'step' : undefined}>{g.pair.join('/')} · {g.start.toFixed(3)}–{g.end.toFixed(3)} 秒<br />{g.reasons.join(' / ')}</p>)}
        <button disabled={!gaps.index} onClick={() => setGapPage(gaps.index - 1)}>区间上一页</button><span> {gaps.index + 1}/{gaps.pages} </span><button disabled={gaps.index + 1 === gaps.pages} onClick={() => setGapPage(gaps.index + 1)}>区间下一页</button>
      </details>
    </>}
    {analysis?.synthetic ? <button onClick={exitDemo}>退出合成测试</button> : <button onClick={demo}>查看独立合成冲突测试</button>}
  </section>
})
