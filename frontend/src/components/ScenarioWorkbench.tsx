import { useEffect, useRef, useState } from 'react'
import { Crosshair } from 'lucide-react'
import { WorkspaceNavigation, type WorkspacePage } from './WorkspaceNavigation'
import { ScenarioMap } from './ScenarioMap'
import { ScenarioInspector } from './ScenarioInspector'
import { requestJson } from '../services/api'
import { isDeliverySnapshot } from '../services/deliveryRuntime'
import { chargingSlots, downloadFile, experimentCsv, experimentStates, geometryError, minutes, percent, playbackState, normalizeReplayTime, shouldStopReplay,
  scenarioSignature, strategyNames, type DispatchStrategy, type SavedScenario, type ScenarioDocument, type ScenarioExperiment, type ScenarioTarget } from '../services/scenarioWorkbench'
import './DeliverySimulation.css'
import './ScenarioWorkbench.css'

type Page = WorkspacePage
interface SafetyWarning {
  order_id: string
  point: string
  obstacle_id: string
  message: string
}

const cacheKey = 'mozi-scenario-draft-v1'
function cachedDraft(): { document: ScenarioDocument | null; saved: SavedScenario | null } {
  try {
    const value = JSON.parse(localStorage.getItem(cacheKey) ?? 'null')
    if (value?.document?.format === 'delivery-scenario-v1' && value.document.center
      && ['stations', 'drones', 'orders', 'obstacles'].every(key => Array.isArray(value.document[key]))) return value
  } catch { /* A missing or invalid browser draft falls back to the server example. */ }
  return { document: null, saved: null }
}
const date = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })

export function ScenarioWorkbench({ onNavigate, onLegacy }: { onNavigate: (page: Page, runId?: string) => void; onLegacy: () => void }) {
  const [initial] = useState(cachedDraft)
  const [draft, setDraft] = useState(initial.document), [saved, setSaved] = useState(initial.saved)
  const [selected, setSelected] = useState<ScenarioTarget | null>(null), [placing, setPlacing] = useState<ScenarioTarget | null>(null)
  const [category, setCategory] = useState<'station' | 'drone' | 'order' | 'obstacle'>('station')
  const [view, setView] = useState<'editor' | 'results' | 'replay'>('editor')
  const [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null), [notice, setNotice] = useState('')
  const [scenarioHistory, setScenarioHistory] = useState<SavedScenario[]>([]), [experimentHistory, setExperimentHistory] = useState<ScenarioExperiment[]>([])
  const [historyTick, setHistoryTick] = useState(0), [historyError, setHistoryError] = useState<string | null>(null)
  const [experiment, setExperiment] = useState<ScenarioExperiment | null>(null)
  const [safety, setSafety] = useState<{ id: string; warnings?: SafetyWarning[]; error?: string } | null>(null)
  const safetyWarnings = safety?.id === saved?.id ? safety?.warnings ?? null : null
  const safetyError = safety?.id === saved?.id ? safety?.error : undefined
  const [method, setMethod] = useState<DispatchStrategy>('shortest'), [time, setTime] = useState(0), [playing, setPlaying] = useState(false)
  const [includeDistanceEta, setIncludeDistanceEta] = useState(true), [distanceTolerance, setDistanceTolerance] = useState(.05)
  const [speed, setSpeed] = useState(30), [orderId, setOrderId] = useState<string | null>(null)
  const [city, setCity] = useState('shenzhen'), [seed, setSeed] = useState(42), [count, setCount] = useState(6)
  const alive = useRef(true)
  const saveKey = useRef({ signature: '', id: '' }), experimentKey = useRef({ signature: '', id: '' }), liveKey = useRef({ signature: '', id: '' })
  const dirty = !!draft && (!saved || scenarioSignature(draft) !== scenarioSignature(saved.document))
  const comparisonDirty = !!experiment && (!!experiment.include_distance_eta !== includeDistanceEta ||
    includeDistanceEta && (experiment.distance_tolerance ?? .05) !== distanceTolerance)
  const stale = !!experiment && (dirty || experiment.scenario_id !== saved?.id || experiment.input_fingerprint !== saved?.input_fingerprint || comparisonDirty)
  const result = experiment?.result?.strategies.find(item => item.strategy === method)
  const maxTime = result
    ? result.plan.optimized.jobs.reduce(
        (latest, job) => Math.max(latest, job.return_at),
        result.plan.optimized.makespan_seconds
      )
    : 0
  const simulation = experiment?.status === 'PENDING' || experiment?.status === 'RUNNING'
  const experimentId = experiment?.id
  const keyFor = (target: typeof saveKey, signature: string) => {
    if (target.current.signature !== signature) target.current = { signature, id: crypto.randomUUID() }
    return target.current.id
  }
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  useEffect(() => {
    if (initial.document) return
    const controller = new AbortController()
    void requestJson('/api/delivery/scenarios/example', { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setDraft(value as ScenarioDocument)
    }).catch(cause => { if (!controller.signal.aborted) setError(String(cause instanceof Error ? cause.message : cause)) })
    return () => controller.abort()
  }, [initial.document])
  useEffect(() => {
    // 只检查已保存且未被修改的场景。
    if (!saved?.id || dirty) return

    const controller = new AbortController()
    void requestJson(
      `/api/delivery/scenarios/${encodeURIComponent(saved.id)}/safety-warnings`,
      { signal: controller.signal },
    ).then(value => {
      if (controller.signal.aborted) return
      const data = value as { safety_warnings: SafetyWarning[] }
      setSafety({ id: saved.id, warnings: data.safety_warnings })
    }).catch(error => {
      if (!controller.signal.aborted) {
        setSafety({ id: saved.id, error: error instanceof Error ? error.message : '安全预警读取失败' })
      }
    })
    return () => controller.abort()
  }, [saved?.id, dirty])
  useEffect(() => {
    if (!draft) return
    try { localStorage.setItem(cacheKey, JSON.stringify({ document: draft, saved })) }
    catch { /* Server saves remain available if browser storage is unavailable. */ }
  }, [draft, saved])
  useEffect(() => {
    const controller = new AbortController()
    void Promise.all([requestJson('/api/delivery/scenarios', { signal: controller.signal }), requestJson('/api/delivery/experiments', { signal: controller.signal })])
      .then(([scenarios, experiments]) => {
        if (controller.signal.aborted) return
        setScenarioHistory((scenarios as { scenarios: SavedScenario[] }).scenarios)
        setExperimentHistory((experiments as { experiments: ScenarioExperiment[] }).experiments); setHistoryError(null)
      }).catch(cause => { if (!controller.signal.aborted) setHistoryError(cause instanceof Error ? cause.message : '历史加载失败') })
    return () => controller.abort()
  }, [historyTick])
  useEffect(() => {
    if (!experimentId || !simulation) return
    const controller = new AbortController()
    let timer: number | undefined
    const receive = async () => {
      try {
        const next = await requestJson(`/api/delivery/experiments/${experimentId}`, { signal: controller.signal }) as ScenarioExperiment
        if (controller.signal.aborted) return
        setExperiment(next); setError(null)
        if (next.status === 'PENDING' || next.status === 'RUNNING') timer = window.setTimeout(receive, 500)
        else setHistoryTick(value => value + 1)
      } catch (cause) {
        if (!controller.signal.aborted) { setError(cause instanceof Error ? cause.message : '实验状态读取失败'); timer = window.setTimeout(receive, 1500) }
      }
    }
    void receive()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [experimentId, simulation])
  const advancing = playing && !shouldStopReplay(playing, time, maxTime)
  useEffect(() => {
    if (!advancing || view !== 'replay' || !result || stale) return
    let previous = performance.now()
    const timer = window.setInterval(() => {
      const now = performance.now(), step = (now - previous) / 1000 * speed; previous = now
      setTime(value => Math.min(maxTime, value + step))
    }, 150)
    return () => window.clearInterval(timer)
  }, [advancing, view, result, maxTime, speed, stale])
  const perform = async (action: () => Promise<void>) => {
    if (busy) return
    setBusy(true); setError(null); setNotice('')
    try { await action() }
    catch (cause) { if (alive.current) setError(cause instanceof Error ? cause.message : '操作失败，请刷新确认结果') }
    finally { if (alive.current) setBusy(false) }
  }
  const post = (path: string, body: unknown) => requestJson(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const select = (target: ScenarioTarget) => { setSelected(target); setCategory(target.kind === 'pickup' || target.kind === 'dropoff' ? 'order' : target.kind); setPlacing(null) }
  const change = (next: ScenarioDocument) => { setDraft(next); setPlaying(false); setError(null); setNotice('') }
  const save = async (): Promise<SavedScenario> => {
    if (!draft) throw new Error('请先载入场景')
    if (!dirty && saved) return saved
    const problem = geometryError(draft)
    if (problem) throw new Error(problem)
    const signature = scenarioSignature(draft)
    const item = await post('/api/delivery/scenarios', { scenario: draft, parent_id: saved?.id ?? null, request_id: keyFor(saveKey, signature) }) as SavedScenario
    if (!alive.current) throw new Error('页面已经关闭')
    setSaved(item); setDraft(item.document); setHistoryTick(value => value + 1)
    setNotice(`场景版本 ${item.id.slice(0, 8)} 已保存`)
    return item
  }
  const replace = (item: SavedScenario) => {
    setDraft(item.document); setSaved(item); setSelected(null); setPlacing(null); setPlaying(false); setCategory('station')
  }
  const openScenario = (id: string) => void perform(async () => {
    if (dirty && !window.confirm('载入保存版本会替换当前草稿，未保存的修改将丢失。继续载入？')) return
    replace(await requestJson(`/api/delivery/scenarios/${id}`) as SavedScenario); setView('editor')
  })
  const openExperiment = (id: string) => void perform(async () => {
    if (dirty && !window.confirm('打开历史实验会载入其输入版本，替换当前草稿。继续打开？')) return
    const item = await requestJson(`/api/delivery/experiments/${id}`) as ScenarioExperiment
    const scenario = await requestJson(`/api/delivery/scenarios/${item.scenario_id}`) as SavedScenario
    replace(scenario); setExperiment(item); setTime(0); setView('results'); setOrderId(scenario.document.orders[0]?.id ?? null)
    setIncludeDistanceEta(!!item.include_distance_eta); setDistanceTolerance(item.distance_tolerance ?? .05); setMethod('shortest')
  })
  const compare = () => void perform(async () => {
    const item = await save()
    const signature = JSON.stringify([item.id, includeDistanceEta, distanceTolerance])
    const next = await post('/api/delivery/experiments', { scenario_id: item.id, include_distance_eta: includeDistanceEta,
      distance_tolerance: distanceTolerance, request_id: keyFor(experimentKey, signature) }) as ScenarioExperiment
    if (!alive.current) return
    setExperiment(next); setMethod('shortest'); setTime(0); setView('results'); setPlaying(false); setOrderId(item.document.orders[0]?.id ?? null)
    // A confirmed experiment can be rerun as a new experiment; uncertain retries keep the same key.
    experimentKey.current = { signature: '', id: '' }
    setHistoryTick(value => value + 1)
  })
  return <main className="delivery-simulation scenario-workbench">
    <header className="delivery-header"><div className="workspace-brand"><span className="workspace-brand-mark"><Crosshair size={22} /></span><strong>SkyMind</strong><span>低空协同</span></div>
      <WorkspaceNavigation active="experiment" onNavigate={onNavigate} /><span className="workspace-badge">合成仿真</span></header>
    <div className="wb-toolbar"><div><h1>配送方案实验室</h1><p>地图建场景 · 同组订单比较 · 可复现实验</p></div>
      <nav className="wb-tabs" aria-label="实验工作区"><button type="button" aria-pressed={view === 'editor'} onClick={() => { setView('editor'); setPlaying(false) }}>编辑场景</button>
        <button type="button" aria-pressed={view === 'results'} disabled={!experiment} onClick={() => { setView('results'); setPlaying(false) }}>实验结果</button>
        <button type="button" aria-pressed={view === 'replay'} disabled={!experiment?.result || stale} onClick={() => setView('replay')}>回放方案</button></nav></div>
    {view === 'editor' && (
      <div className="wb-actions" style={{ margin: '8px 24px 12px' }}>
        <label>
          导入 JSON 场景
          <input
            type="file"
            accept=".json,application/json"
            disabled={busy}
            onChange={async e => {
              const file = e.currentTarget.files?.[0]
              e.currentTarget.value = ''

              if (!file) return

              if (dirty && !window.confirm(
                '导入会替换当前未保存的草稿，是否继续？'
              )) return

              if (file.size > 2_000_000) {
                setError('场景文件不能超过 2 MB')
                return
              }

              try {
                const data = JSON.parse(
                  await file.text()
                ) as Partial<ScenarioDocument>

                if (
                  data?.format !== 'delivery-scenario-v1' ||
                  !data.center ||
                  !Array.isArray(data.stations) ||
                  !Array.isArray(data.drones) ||
                  !Array.isArray(data.orders) ||
                  !Array.isArray(data.obstacles)
                ) {
                  throw new Error('不支持的场景 JSON 格式')
                }

                const document = data as ScenarioDocument
                const problem = geometryError(document)

                if (problem) throw new Error(problem)

                change(document)
                setSaved(null)
                setExperiment(null)
                setSelected(null)
                setPlacing(null)
                setView('editor')
                setNotice(
                  `已导入 ${file.name}，请检查场景后再保存`
                )
              } catch (cause) {
                setError(
                  cause instanceof Error
                    ? cause.message
                    : '场景导入失败'
                )
              }
            }}
          />
        </label>
      </div>
    )}
    {(error || notice) && <div className={`wb-message ${error ? 'is-error' : ''}`} role={error ? 'alert' : 'status'}>{error ?? notice}
      <button type="button" onClick={() => { setError(null); setNotice('') }}>关闭提示</button></div>}
    {saved && !dirty && (
      <div
        className={`wb-message${safetyWarnings?.length ? ' is-warning' : ''}`}
        role="status"
      >
        <strong>场景安全检查：</strong>
        {safetyError
          ? `读取失败：${safetyError}`
          : safetyWarnings === null
            ? '正在检查...'
            : safetyWarnings.length === 0
              ? '未发现取送点进入障碍保护区'
              : `发现 ${safetyWarnings.length} 项风险`
        }
        {safetyWarnings?.map(warning => (
          <p key={`${warning.order_id}-${warning.point}-${warning.obstacle_id}`}>
            ⚠️ {warning.message}
          </p>
        ))}
      </div>
    )}
    {placing && <div className="wb-message" role="status">点击地图设置{placing.kind === 'station' ? '站点' : placing.kind === 'obstacle' ? '障碍中心' : placing.kind === 'pickup' ? '取货点' : '送货点'}位置
      <button type="button" onClick={() => setPlacing(null)}>取消选点</button></div>}
    <div className="wb-body"><div className="wb-stage">
      {draft && <div className={view === 'results' ? 'wb-map-holder is-hidden' : 'wb-map-holder'}>
        <ScenarioMap document={view === 'replay' && experiment?.result ? experiment.result.document : draft} selected={selected}
          editing={view === 'editor' && !busy} placing={placing} onChange={change} onSelect={select} onPlaced={() => setPlacing(null)} onError={setError}
          replay={view === 'replay' && result ? { result, time, orderId } : undefined} />
        <div className="wb-map-caption">{view === 'editor' ? placing ? '点击地图设置位置；Esc 取消' : '拖动标记移动 · 选中障碍后拖动白色边角 · Esc 撤销本次拖动' : `仿真回放 · ${strategyNames[method]} · ${minutes(time)}`}</div>
      </div>}
      {!draft && <div className="wb-empty">{error ? '场景未载入，可从右侧重新载入示例。' : '正在载入示例场景…'}</div>}
      {view === 'results' && <div className="wb-results">
        <header><h2>{experiment?.name ?? '实验结果'}</h2><p>{experiment && experimentStates[experiment.status]} · 同一批订单在仿真零时刻下单</p></header>
        {stale && <p className="wb-stale" role="status">当前结果对应旧版本。请重新保存并比较，或打开历史实验载入原输入。</p>}
        {simulation && <p role="status">正在后台依次计算各组策略，离开页面后仍会继续。</p>}
        {experiment?.error && <p className="delivery-error" role="alert">{experiment.error}</p>}
        {experiment?.result && <>
          <p className="wb-provenance">场景版本 {experiment.scenario_id.slice(0, 8)} · 输入 {experiment.input_fingerprint.slice(0, 12)}<br />算法 {experiment.result.algorithm_version} · 仿真结果，不代表真实交付</p>
          {experiment.result.strategies.find(item => item.strategy === 'distance_eta') && <p>本次距离容差：{percent(experiment.distance_tolerance ?? .05)}，只限制单步候选筛选。</p>}
          <div className="wb-table"><table><caption>各组使用相同订单、机队、时限、参数与绕障规则</caption><thead><tr><th>指标</th>{experiment.result.strategies.map(item => <th key={item.strategy}>{strategyNames[item.strategy]}</th>)}</tr></thead>
            <tbody>{([
              ['仿真送达 / 全部订单', (item: typeof result) => item ? `${item.metrics.delivered} / ${item.metrics.order_count}` : '—'],
              ['未派出', (item: typeof result) => item?.metrics.rejected ?? 0],
              ['准时率（全部订单）', (item: typeof result) => percent(item?.metrics.on_time_rate_all ?? null)],
              ['准时率（已受理）', (item: typeof result) => percent(item?.metrics.on_time_rate_accepted ?? null)],
              ['完整往返航程', (item: typeof result) => `${((item?.metrics.planned_distance_m ?? 0) / 1000).toFixed(2)} 公里`],
              ['平均等待', (item: typeof result) => minutes(item?.metrics.average_wait_seconds ?? null)],
              ['平均送达', (item: typeof result) => minutes(item?.metrics.average_delivery_seconds ?? null)],
              ['P95 送达', (item: typeof result) => minutes(item?.metrics.p95_delivery_seconds ?? null)],
            ] as const).map(([title, value]) => <tr key={title}><th scope="row">{title}</th>{experiment.result!.strategies.map(item => <td key={item.strategy}>{value(item)}</td>)}</tr>)}</tbody></table></div>
          <p>航程需结合送达数量和拒单率判断。等待时间包含排队与充电；送达时间包含取送停留。</p>
          <div className="wb-actions"><button type="button" disabled={stale} onClick={() => downloadFile(`实验-${experiment.id.slice(0, 8)}.csv`, experimentCsv(experiment), 'text/csv;charset=utf-8')}>导出对比 CSV</button>
            <button type="button" disabled={stale} onClick={() => downloadFile(`实验-${experiment.id.slice(0, 8)}.json`, JSON.stringify(experiment, null, 2), 'application/json')}>导出完整 JSON</button></div>
          <h2>逐单派单与拒单原因</h2><div className="wb-table"><table><thead><tr><th>订单</th>{experiment.result.strategies.map(item => <th key={item.strategy}>{strategyNames[item.strategy]}</th>)}</tr></thead>
            <tbody>{experiment.result.document.orders.map(order => <tr key={order.id}><th scope="row">{order.id}</th>{experiment.result!.strategies.map(strategy => {
              const item = strategy.orders.find(entry => entry.id === order.id)
              return <td key={strategy.strategy}>{item && <><strong>{item.accepted ? item.drone_id : '未派出'}</strong>
                <p>等待 {minutes(item.start_at)} · 送达 {minutes(item.estimated_delivery_at)}</p><p>{item.explanation}</p>
                <details><summary>候选评估</summary>{item.candidates.map(candidate => <p key={candidate.drone_id}>{candidate.drone_id}：{candidate.reason}
                  {candidate.eligible && candidate.within_distance_limit !== undefined && <>；{candidate.within_distance_limit ? '在本次距离容差内' : '超出本次距离容差'}，往返 {((candidate.distance_m ?? 0) / 1000).toFixed(2)} 公里，预计 {minutes(candidate.delivered_at ?? null)} 送达</>}</p>)}</details>
                {item.accepted && <button type="button" disabled={stale} onClick={() => { setOrderId(order.id); setMethod(strategy.strategy); setView('replay'); setTime(0); setPlaying(false) }}>查看航线</button>}</>}</td>
            })}</tr>)}</tbody></table></div>
        </>}
      </div>}
    </div>
    <aside className="wb-sidebar">
      <section className="wb-version"><h2>{view === 'editor' ? '场景配置' : '当前输入版本'}<span>{dirty ? '未保存修改' : saved ? `已保存 ${saved.id.slice(0, 8)}` : '示例草稿'}</span></h2>
        {view !== 'editor' && experiment?.result && <div className="wb-charging">
          <p>本次实验的共享充电位</p>
          <dl>{experiment.result.document.stations.map(station => <div key={station.id}>
            <dt>{station.name}</dt><dd>{chargingSlots(station)} 个</dd>
          </div>)}</dl>
        </div>}
        {draft && <label>场景名称<input value={draft.name} maxLength={100} disabled={busy} onChange={event => change({ ...draft, name: event.target.value })} /></label>}
        <label className="wb-policy-toggle"><input type="checkbox" checked={includeDistanceEta} disabled={busy || simulation}
          onChange={event => { setIncludeDistanceEta(event.target.checked); setPlaying(false) }} />加入距离容差内早送达策略</label>
        {includeDistanceEta && <><label>允许增加的单步距离<select value={distanceTolerance} disabled={busy || simulation}
          onChange={event => { setDistanceTolerance(Number(event.target.value)); setPlaying(false) }}>
          {[0, .03, .05, .10].map(value => <option key={value} value={value}>{value * 100}%</option>)}</select></label>
          <p>在当前最短可行往返距离的容差内，优先选择预计送达更早的飞机。只约束本次派单，不保证整批航程增幅。</p></>}
        <div className="wb-actions"><button type="button" disabled={busy || !draft || !dirty} onClick={() => void perform(async () => { await save() })}>保存新版本</button>
          <button className="delivery-primary" type="button" disabled={busy || !draft || simulation} onClick={compare}>{simulation ? '实验计算中…' : '保存并比较策略'}</button></div>
        {stale && <p className="wb-stale">{dirty ? '草稿已改变，当前实验结果对应旧版本。' : comparisonDirty ? '比较策略或距离容差已改变，请重新比较。' : '当前保存版本与此实验不同，请重新比较。'}</p>}
      </section>
      {view === 'replay' && result && <section className="wb-replay"><h2>仿真方案回放</h2>
        <label>回放策略<select value={method} onChange={event => { setMethod(event.target.value as DispatchStrategy); setTime(0); setPlaying(false) }}>{experiment?.result?.strategies.map(item => <option key={item.strategy} value={item.strategy}>{strategyNames[item.strategy]}</option>)}</select></label>
        <label>查看订单<select value={orderId ?? ''} onChange={event => setOrderId(event.target.value)}>{result.orders.map(order => <option key={order.id} value={order.id}>{order.id}{order.accepted ? '' : '（未派出）'}</option>)}</select></label>
        <div className="wb-actions"><button type="button" disabled={stale || maxTime === 0} onClick={() => { if (time >= maxTime) { setTime(0); setPlaying(true) } else setPlaying(value => !value) }}>{playing && time < maxTime ? '暂停回放' : '播放回放'}</button>
          <label>回放倍速<select value={speed} onChange={event => setSpeed(Number(event.target.value))}><option value={1}>1 倍</option><option value={30}>30 倍</option><option value={120}>120 倍</option></select></label></div>
        <input type="range" aria-label="实验回放进度" min={0} max={maxTime || 1} step="any" value={time} onChange={event => {
          const next = Number(event.target.value)

          setTime(normalizeReplayTime(next, maxTime))
          setPlaying(false)
        }} />
        <p>{minutes(time)} / {minutes(maxTime)}</p>
        {result.plan.optimized.jobs.filter(job => job.id === orderId).map(job => <p className="wb-phase" key={job.id}>{job.drone_id} · {playbackState(job, time)}</p>)}
      </section>}
      {draft && view === 'editor' && <ScenarioInspector document={draft} selected={selected} disabled={busy} category={category} onCategory={setCategory}
        onChange={change} onSelect={select} onPlace={target => {
          setPlacing(target)
          if (window.matchMedia('(max-width: 760px)').matches) window.requestAnimationFrame(() => document.querySelector('.wb-stage')?.scrollIntoView({ block: 'start' }))
        }} onError={setError} />}
      <details className="wb-details"><summary>载入示例与城市中心</summary><fieldset disabled={busy}>
        <label>示例城市<select value={city} onChange={event => setCity(event.target.value)}>{[['shenzhen', '深圳'], ['beijing', '北京'], ['shanghai', '上海'], ['chengdu', '成都'], ['wuhan', '武汉'], ['xian', '西安']].map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <div className="delivery-fields"><label>随机种子<input type="number" value={seed} min={0} max={2147483647} onChange={event => setSeed(Number(event.target.value))} /></label>
          <label>初始订单数<input type="number" value={count} min={0} max={200} onChange={event => setCount(Number(event.target.value))} /></label></div>
        <button type="button" onClick={() => void perform(async () => {
          if (dirty && !window.confirm('载入示例将替换当前草稿，未保存修改将丢失。继续？')) return
          const doc = await requestJson(`/api/delivery/scenarios/example?city_id=${city}&seed=${seed}&order_count=${count}`) as ScenarioDocument
          setDraft(doc); setSaved(null); setSelected(null); setPlacing(null); setView('editor'); setNotice('示例订单已固定，可以开始编辑')
        })}>载入示例（替换草稿）</button>
        {draft && <><label>城市名称<input value={draft.city_name} onChange={event => change({ ...draft, city_name: event.target.value })} /></label>
          <div className="delivery-fields"><label>中心经度<input type="number" step="any" value={draft.center.lon} onChange={event => change({ ...draft, center: { ...draft.center, lon: Number(event.target.value) } })} /></label>
            <label>中心纬度<input type="number" step="any" value={draft.center.lat} onChange={event => change({ ...draft, center: { ...draft.center, lat: Number(event.target.value) } })} /></label></div></>}
      </fieldset></details>
      <details className="wb-details"><summary>保存的场景与实验</summary><button type="button" onClick={() => setHistoryTick(value => value + 1)}>刷新历史</button>
        {historyError && <p className="delivery-error" role="alert">{historyError}</p>}
        <h3>场景版本</h3><div className="wb-history">{scenarioHistory.map(item => <button type="button" disabled={busy} key={item.id} onClick={() => openScenario(item.id)}><strong>{item.name}</strong><span>{item.id.slice(0, 8)} · {date(item.created_at)}</span></button>)}{!scenarioHistory.length && <p>暂无保存场景</p>}</div>
        <h3>历史实验</h3><div className="wb-history">{experimentHistory.map(item => <button type="button" disabled={busy} key={item.id} onClick={() => openExperiment(item.id)}><strong>{item.name} · {experimentStates[item.status]}</strong><span>{item.id.slice(0, 8)} · {date(item.created_at)}</span></button>)}{!experimentHistory.length && <p>暂无实验</p>}</div>
      </details>
      <details className="wb-details"><summary>实时配送与示例实验</summary><p>保存当前场景后，可以创建独立实时运行；后续编辑不会改变该运行。</p>
        <button type="button" disabled={busy || !draft} onClick={() => void perform(async () => {
          const item = await save(), snapshot = await post('/api/delivery/runs', { scenario_id: item.id, request_id: keyFor(liveKey, item.id) })
          if (!isDeliverySnapshot(snapshot)) throw new Error('实时运行返回格式不正确')
          if (!alive.current) return
          sessionStorage.setItem('mozi-delivery-run', snapshot.id)
          onNavigate('delivery', snapshot.id)
        })}>用此版本创建实时运行</button><button type="button" onClick={onLegacy}>打开原示例对比</button></details>
      <details className="wb-details"><summary>参数与仿真范围</summary><p>速度、载重、初始电量可在机队中调整。其余默认值来源：仿真假设。</p>
        <p>每公里耗电 1.5%，返站储备 25%，充电 0.2%/秒，取送各停留 30 秒，障碍水平缓冲 30 米。</p>
        <p>所有订单同时下单，各自往返原站。同站机队共享充电位，占满时排队等待。未配置的站点默认有 16 个充电位。当前实验未模拟拼单、天气、真实建筑和多机时空避碰。</p></details>
    </aside></div>
    <footer className="delivery-status-footer"><span>草稿与已保存版本独立 · 修改输入后需要重新计算</span><span>本地仿真工具</span></footer>
  </main>
}
