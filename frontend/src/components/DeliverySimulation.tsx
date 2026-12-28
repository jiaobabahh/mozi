import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as Cesium from 'cesium'
import { Crosshair, Pause, Play, RefreshCw, Compass, LocateFixed, Maximize, Minimize, Layers3, Package, Drone, CircleCheck, CircleAlert } from 'lucide-react'
import { focusCenter, previewCenter, showCenter } from '../services/cityPreview'
import { onPlatform } from '../services/platformTransport'
import { requestJson } from '../services/api'
import { deliveryState, type DeliveryPlan } from '../services/deliveryPlayback'
import { configureMap } from '../services/basemap'
import { chinaCameraView, createMapViewer, returnToChina } from '../services/mapWorkspace'
import { deliveryStart, type DeliveryEntry } from '../services/deliveryCities'
import { LiveDeliveryControls } from './LiveDeliveryControls'
import { PlatformFlightView } from './PlatformFlightView'
import { usePlatformRun, usePlatformTask } from '../hooks/usePlatformRun'
import { savedDeliveryRun, useDeliverySession } from '../hooks/useDeliverySession'
import { WorkspaceNavigation, type WorkspacePage } from './WorkspaceNavigation'
import { DeliveryExperiment } from './DeliveryExperiment'
import { createDeliveryScene } from '../services/deliveryScene'
import { installDeliveryMapLabels } from '../services/deliveryMapLabels'
import { deliveryLocalPoint, undeliveredOrderCount, type DeliveryMapPick, type DeliveryPickKind } from '../services/deliveryRuntime'
import './DeliverySimulation.css'

interface City { id: string; name: string; lon: number; lat: number }
const minutes = (seconds: number | null) => seconds === null ? '—' : `${(seconds / 60).toFixed(1)} 分钟`

export function DeliverySimulation({ onClose, initialView = 'delivery', onNavigate, entry = { kind: 'resume' }, onChooseCity }: { onClose: () => void; initialView?: 'delivery' | 'experiment'; onNavigate?: (page: WorkspacePage) => void; entry?: DeliveryEntry; onChooseCity?: () => void }) {
  const [{city: initialCity, runId}] = useState(() => deliveryStart(entry, savedDeliveryRun()))
  const [cities, setCities] = useState<City[]>([])
  const [cityId, setCityId] = useState(initialCity?.id ?? 'shenzhen')
  const initialCityRef = useRef(initialCity)
  const [lon, setLon] = useState(118.7969), [lat, setLat] = useState(32.0603)
  const [count, setCount] = useState(12), [seed, setSeed] = useState(42)
  const [comparisonPlan, setPlan] = useState<DeliveryPlan | null>(null)
  const [page, setPage] = useState<'delivery' | 'experiment'>(initialView)
  const [experimentMap, setExperimentMap] = useState(false)
  const liveMode = page === 'delivery'
  const unified = onPlatform()
  const [wideMap, setWideMap] = useState(false)
  const live = useDeliverySession(runId, liveMode)
  const { snapshot: liveFrame } = live.state
  const livePlan = liveFrame?.plan ?? null
  const [requestedPoint, setPickKind] = useState<DeliveryPickKind | null>(null)
  const frozen = liveMode && !!liveFrame?.dispatch_snapshot
  const continuous = liveMode ? liveFrame?.continuous : undefined
  const pickKind = frozen || (continuous && requestedPoint === 'zone') ? null : requestedPoint
  const mapPicker = useRef<((point: DeliveryMapPick) => void) | null>(null)
  const registerMapPicker = useCallback((handler: ((point: DeliveryMapPick) => void) | null) => { mapPicker.current = handler }, [])
  const scene = useRef<ReturnType<typeof createDeliveryScene> | null>(null)
  const plan = liveMode ? livePlan : comparisonPlan
  const [error, setError] = useState<string | null>(null), [loading, setLoading] = useState(false)
  const [method, setMethod] = useState<'optimized' | 'baseline'>('optimized')
  const [playbackTime, setTime] = useState(0), [running, setRunning] = useState(false), [speed, setSpeed] = useState(30)
  const [comparisonSelection, setSelected] = useState<string | null>(null)
  const time = liveMode ? liveFrame?.time ?? 0 : playbackTime
  const selected = liveMode ? live.state.selectedId : comparisonSelection
  const container = useRef<HTMLDivElement>(null), viewer = useRef<Cesium.Viewer | null>(null)
  const statusHost = useRef<HTMLDivElement>(null)
  const request = useRef<AbortController | null>(null)
  const strategy = plan?.[liveMode ? 'optimized' : method]
  const playing = !liveMode && running && !!strategy && time < strategy.makespan_seconds
  const { link, tiles, waiting, failed, readOnly } = usePlatformRun(liveMode ? live.state.runId : null, live.state.sourceRefresh)
  const [geographicRun, setGeographicRun] = useState<string | null>(null)
  const linked = liveFrame && link?.id === liveFrame.id ? link : null
  usePlatformTask(linked, selected ?? liveFrame?.orders.at(-1)?.id ?? null, live.session.select)
  // The model view uses the same server plan for city runs and dispatch
  // previews. Keep editing and exceptional routes on the geographic view.
  const canModel = unified && liveMode && !waiting && !failed && !!liveFrame && !!plan &&
    liveFrame.id === live.state.runId && !liveFrame.blocked && !liveFrame.zones.length &&
    (continuous?.coordinated || !liveFrame.faults?.length) && !plan.optimized.jobs.some(job => job.cancelled_at != null)
  const model = canModel && geographicRun !== liveFrame?.id && !pickKind
  const needsMap = !waiting && !model
  const center = useMemo(() => unified && liveMode && !live.state.runId && !plan
    ? previewCenter(cityId, cities, initialCity, lon, lat) : null,
  [unified, liveMode, live.state.runId, plan, cityId, cities, initialCity, lon, lat])

  useEffect(() => {
    const controller = new AbortController()
    void requestJson('/api/delivery/cities', { signal: controller.signal }).then((data) => {
      if (typeof data !== 'object' || data === null || !('cities' in data) || !Array.isArray(data.cities)) throw new Error('城市列表格式不正确')
      setCities(data.cities as City[])
    }).catch((cause) => { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : '城市加载失败') })
    return () => { controller.abort(); request.current?.abort() }
  }, [])

  useEffect(() => {
    if (!needsMap || !container.current) return
    const map = createMapViewer(container.current, { baseLayer: false, animation: false, timeline: false,
      baseLayerPicker: false, geocoder: false, homeButton: false, sceneModePicker: false,
      navigationHelpButton: false, fullscreenButton: false, selectionIndicator: false, infoBox: false })
    if (!map) return
    viewer.current = map
    scene.current = createDeliveryScene(map)
    const removeLabelLayout = installDeliveryMapLabels(map)
    const removeBasemap = configureMap(map, import.meta.env.VITE_TIANDITU_TOKEN, statusHost.current)
    const removeInitialCamera = map.scene.postRender.addEventListener(() => {
      const city = initialCityRef.current
      // An already mounted preview or run owns the camera, even on a slow first frame.
      if (!map.entities.values.length) map.camera.setView(city ? { destination: Cesium.Cartesian3.fromDegrees(city.lon, city.lat, 16000),
        orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 } } : chinaCameraView())
      removeInitialCamera()
    })
    const attribution = map.container.querySelector('.cesium-credit-expand-link')
    if (attribution) { attribution.textContent = '地图数据来源'; attribution.setAttribute('aria-label', '地图数据来源') }
    const title = map.container.querySelector('.cesium-credit-lightbox-title')
    if (title) title.textContent = '地图数据来源'
    map.container.querySelector('.cesium-credit-lightbox-close')?.setAttribute('aria-label', '关闭地图数据来源')
    return () => { removeInitialCamera(); removeLabelLayout(); removeBasemap(); scene.current = null; viewer.current = null; map.destroy() }
  }, [needsMap])

  useEffect(() => {
    const map = viewer.current
    if (!map || !liveMode || !pickKind || !plan) return
    const handler = new Cesium.ScreenSpaceEventHandler(map.scene.canvas)
    handler.setInputAction((event: { position: Cesium.Cartesian2 }) => {
      const ray = map.camera.getPickRay(event.position)
      const ground = ray ? map.scene.globe.pick(ray, map.scene) : undefined
      if (!ground) return
      const geo = Cesium.Cartographic.fromCartesian(ground)
      const [x, y] = deliveryLocalPoint(Cesium.Math.toDegrees(geo.longitude), Cesium.Math.toDegrees(geo.latitude), plan.center)
      mapPicker.current?.({ kind: pickKind, x, y, sequence: Date.now() }); setPickKind(null)
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK)
    return () => handler.destroy()
  }, [liveMode, pickKind, plan, needsMap])

  useEffect(() => {
    scene.current?.render(plan, strategy, time, selected, liveMode ? liveFrame : null)
  }, [plan, strategy, selected, time, liveMode, liveFrame, needsMap])

  useEffect(() => {
    if (!center || !needsMap || !viewer.current) return
    return showCenter(viewer.current, center)
  }, [center, needsMap])

  useEffect(() => {
    if (!playing || !strategy) return
    let previous = performance.now()
    const timer = window.setInterval(() => { const now = performance.now(), delta = (now - previous) / 1000 * speed; previous = now
      setTime(value => Math.min(strategy.makespan_seconds, value + delta)) }, 200)
    return () => window.clearInterval(timer)
  }, [playing, speed, strategy])

  const generate = async () => {
    request.current?.abort()
    const controller = new AbortController(); request.current = controller
    setLoading(true); setRunning(false); setError(null)
    try {
      const result = await requestJson('/api/delivery/plan', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        signal: controller.signal, body: JSON.stringify({ city_id: cityId, seed, order_count: count, ...(cityId === 'custom' ? { lon, lat } : {}) }) })
      if (!result || typeof result !== 'object' || !('optimized' in result) || !('baseline' in result) || !('drones' in result)) throw new Error('配送规划结果格式不正确')
      const next = result as DeliveryPlan
      setPlan(next); setTime(0); setMethod('optimized'); setSelected(next.optimized.jobs[0]?.id ?? null)
    } catch (cause) { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : '规划失败') }
    finally { if (!controller.signal.aborted) setLoading(false) }
  }

  const completed = strategy?.jobs.filter(job => time >= job.delivered_at).length ?? 0
  const saved = plan ? plan.baseline.total_distance_m - plan.optimized.total_distance_m : 0
  const cityName = plan?.city_name ?? center?.name ?? cities.find(city => city.id === cityId)?.name ?? (initialCity?.id === cityId ? initialCity.name : '自定义城市')
  return <main className={`delivery-simulation ${liveMode ? 'is-live' : 'is-experiment'} ${experimentMap ? 'show-experiment-map' : ''}`}>
    <header className="delivery-header">
      <div className="workspace-brand"><span className="workspace-brand-mark"><Crosshair size={22} /></span><strong>SkyMind</strong><span>低空协同</span></div>
      <WorkspaceNavigation active={page} onNavigate={next => {
        if (onNavigate) { onNavigate(next); return }
        if (next === 'overview') { onClose(); return }
        if (next === 'benchmark') { onClose(); return }
        setPage(next); setRunning(false); setTime(0)
        setPickKind(null)
      }} />
      <span className="workspace-badge">合成仿真</span>
    </header>
    <div className="delivery-workspace">
      <div className="delivery-context"><div><h1>{continuous?.city_network ? '城市航网调度推演' : continuous?.coordinated ? '协同调度推演' : continuous ? '连续调度推演' : frozen ? linked?.source === 'route' ? '自选通道试算' : '调度快照推演' : linked ? '联动配送仿真' : liveMode ? '实时配送运行' : '同组订单，比较配送方案'}</h1>
        <p>{failed ? '原单关联暂不可用，正在重试。' : continuous
          ? (continuous.source === 'orders' ? '沿用业务资源快照' : '使用示例机队') + (continuous.city_network
            ? '，按全机队匹配订单。可在飞行中封闭或恢复航段，查看改线结果。' : continuous.coordinated
            ? '，模拟双单合送、错峰起飞和故障改派。' : '，自动返站、按需充电，空闲后继续派单。仅仿真。')
          : frozen
          ? linked?.source === 'route' ? '按选定通道和起始电量推演，仅模拟到站。'
          : '按保存的调度条件推演至送达，不下发指令。条件有变请回运行中心重算。'
          : linked
          ? !canModel ? '当前场景包含禁飞区或模拟故障，请在地理地图核对航线。'
          : linked.source === 'orders' ? '使用虚拟机队从头试算，运行结果不会修改原单。'
          : linked.source === 'route' ? '按自选取送点与重量试算，使用虚拟机队，不生成业务订单。'
          : '使用示例航线和虚拟机队，运行结果仅存入仿真库。'
          : center ? '选择城市并配置订单，创建后查看机队和航线。'
          : liveMode ? '新订单进入后续队列，在飞任务继续执行。' : '结合可执行订单、未派出数量与航程，比较同一场景。'}</p></div>
        {!liveMode && comparisonPlan ? <button type="button" onClick={() => setExperimentMap(value => !value)}>{experimentMap ? '返回实验结果' : '查看回放航线'}</button>
          : <div className="delivery-city-switch"><span>{cityName}</span>
            {onChooseCity && <button type="button" onClick={onChooseCity}><Compass size={15} />切换城市</button>}</div>}</div>
      {liveMode && <dl className="delivery-overview" aria-label="仿真机队与订单概览">
        <div><dt>{unified && <Drone aria-hidden="true" />}{frozen ? '推演设备' : '机队规模'}</dt><dd>{liveFrame ? liveFrame.drones.length : '—'}<small> 架</small></dd></div>
        <div><dt>{unified && <Package aria-hidden="true" />}{liveFrame?.state === 'STOPPED' ? '未送达' : continuous ? '待完成' : '待送达'}</dt><dd>{liveFrame ? undeliveredOrderCount(liveFrame) + (continuous ? liveFrame.dispatch?.future_count ?? 0 : 0) : '—'}<small> 单</small></dd></div>
        <div><dt>{unified && <CircleCheck aria-hidden="true" />}已送达</dt><dd>{liveFrame ? liveFrame.metrics.delivered : '—'}<small> 单</small></dd></div>
        <div><dt>{unified && <CircleAlert aria-hidden="true" />}未派出</dt><dd>{liveFrame ? liveFrame.metrics.rejected : '—'}<small> 单</small></dd></div>
      </dl>}
      <div className={`delivery-map-stage${wideMap ? ' mz-expanded' : ''}`} hidden={!liveMode && !experimentMap}>
      {unified && <div className="mz-map-head">
        <h2><Layers3 size={18} aria-hidden="true" />配送地图</h2>
        {canModel && liveFrame && <div role="group" aria-label="配送视图" className="mz-map-modes">
          <button type="button" aria-pressed={model} disabled={!!pickKind} onClick={() => setGeographicRun(null)}>三维航线</button>
          <button type="button" aria-pressed={!model} onClick={() => setGeographicRun(liveFrame.id)}>地理地图</button>
        </div>}
        <button className="mz-map-expand" type="button" aria-pressed={wideMap}
          title={wideMap ? '收起地图' : '展开地图'} aria-label={wideMap ? '收起地图' : '展开地图'}
          onClick={() => setWideMap(value => !value)}>
          {wideMap ? <Minimize size={17} /> : <Maximize size={17} />}
        </button>
      </div>}
      {model && liveFrame ? <PlatformFlightView key={liveFrame.id} snapshot={liveFrame}
        linked={linked} tiles={tiles} selected={selected} edge={live.state.selectedEdge}
        select={live.session.select} fallback={() => setGeographicRun(liveFrame.id)} />
        : waiting ? <p role="status">正在载入联动场景…</p> : <>
      <div className="delivery-map" ref={container} aria-label="中国区域多城市配送仿真地图" />
      <div className="delivery-map-tools" role="group" aria-label="配送地图视角">
        <button type="button" onClick={() => { if (viewer.current) returnToChina(viewer.current) }}><Compass size={15} />中国全局</button>
        <button type="button" disabled={!plan && !center} onClick={() => {
          if (center && viewer.current) focusCenter(viewer.current, center)
          else scene.current?.focusCity()
        }}><Compass size={15} />全城视角</button>
        <button type="button" disabled={!plan?.drones.length} onClick={() => scene.current?.focusFleet()}><LocateFixed size={15} />定位机队</button>
      </div>
      <div className="map-notices">
        {!plan && <p className="delivery-map-empty" role="status">{center
          ? <><strong>{center.name} · 场景中心</strong>　{center.lon.toFixed(4)}° E　{center.lat.toFixed(4)}° N</>
          : '尚未创建运行 · 配置订单并创建后，机队与航线将在此显示。'}</p>}
        {plan && <div className="delivery-map-key">● 配送站　{!frozen && <span>橙色区域：模拟障碍　</span>}{frozen && !plan.optimized.jobs.length ? '本次没有可执行航线' : '点击订单查看航线'}</div>}
        <div ref={statusHost} />
      </div>
      {liveMode && pickKind && <div className="delivery-map-pick" role="status">请点击地图选择{pickKind === 'pickup' ? '取货点' : pickKind === 'dropoff' ? '送货点' : '禁飞区中心'}<button type="button" onClick={() => setPickKind(null)}>取消</button></div>}
      </>}
      </div>
      {!liveMode && !experimentMap && <div className="delivery-experiment-stage">{comparisonPlan
        ? <DeliveryExperiment plan={comparisonPlan} />
        : <div className="experiment-empty"><h2>从同一组订单开始比较</h2><p>选择城市、订单数与随机种子，生成两个策略的安全往返方案。</p>
          <button type="button" className="delivery-primary" disabled={loading} onClick={() => void generate()}>{loading ? '正在规划…' : '生成同组实验'}</button></div>}</div>}
      <aside className="delivery-sidebar">
        <details className={`delivery-scene-setup ${liveMode ? '' : 'is-comparison'}`} open={!liveMode || !liveFrame || (!frozen && !continuous && liveFrame.state === 'STOPPED')}>
          <summary>{frozen || continuous ? '新建独立仿真的场景设置' : '场景设置' + (liveMode && livePlan ? ` · 当前运行：${livePlan.city_name}` : '')}</summary>
        <form onSubmit={event => { event.preventDefault(); if (!liveMode) void generate() }} className="delivery-config">
          <h2>选择配送城市</h2><label>配送区域<select value={cityId} onChange={e => setCityId(e.target.value)} disabled={loading}>
            {!cities.length && <option value="shenzhen">深圳</option>}{cities.map(city => <option key={city.id} value={city.id}>{city.name}</option>)}<option value="custom">其他城市（中心坐标）</option></select></label>
          {cityId === 'custom' && <div className="delivery-fields"><label>中心经度<input type="number" step="any" min="73" max="135" required value={lon} onChange={e => setLon(Number(e.target.value))} /></label><label>中心纬度<input type="number" step="any" min="18" max="54" required value={lat} onChange={e => setLat(Number(e.target.value))} /></label></div>}
          <div className="delivery-fields"><label>订单数量<input type="number" min={liveMode ? 0 : 1} max="30" required value={count} onChange={e => setCount(Number(e.target.value))} /></label><label>随机种子<input type="number" min="0" max="2147483647" required value={seed} onChange={e => setSeed(Number(e.target.value))} /></label></div>
          {!liveMode && <button className="delivery-primary" type="submit" disabled={loading}><RefreshCw size={14} /> {loading ? '正在规划安全航线…' : '生成订单并规划'}</button>}
          {error && <p className="delivery-error" role="alert">{error}。可检查后端后重新生成。</p>}
        </form>
        </details>
        {liveMode && <LiveDeliveryControls live={live} linked={linked} readOnly={readOnly} config={{ city_id: cityId, seed, order_count: count, ...(cityId === 'custom' ? { lon, lat } : {}) }} registerMapPicker={registerMapPicker} onRequestPoint={setPickKind} />}
        {!liveMode && !plan && <div className="delivery-empty"><strong>从一座城市开始</strong><p>生成取货点和送货点，比较安全往返总航程，再播放配送过程。</p></div>}
        {!liveMode && plan && strategy && <>
          <section className="delivery-comparison"><h2>{plan.city_name} · 同组订单对比</h2>
            <div className="delivery-score"><article><span>最短航程优先</span><strong>{(plan.optimized.total_distance_m / 1000).toFixed(2)} <small>公里</small></strong><span>平均送达 {minutes(plan.optimized.average_delivery_seconds)}</span></article>
              <article><span>就近取货派单</span><strong>{(plan.baseline.total_distance_m / 1000).toFixed(2)} <small>公里</small></strong><span>平均送达 {minutes(plan.baseline.average_delivery_seconds)}</span></article></div>
            <p>减少往返航程 {(saved / 1000).toFixed(2)} 公里 · 含返站路线</p>
            <small>距离优先可能增加等待时间；平均送达时间从统一下单时刻计起。</small>
          </section>
          <section className="delivery-playback"><label>演示方案<select value={method} onChange={e => { setMethod(e.target.value as typeof method); setTime(0); setRunning(false) }}><option value="optimized">最短航程优先</option><option value="baseline">就近取货派单（基线）</option></select></label>
            <div className="delivery-play-actions"><button type="button" onClick={() => { if (time >= strategy.makespan_seconds) { setTime(0); setRunning(true) } else setRunning(!running) }} disabled={!strategy.jobs.length}>{running && time < strategy.makespan_seconds ? <Pause size={14} /> : <Play size={14} />}{running && time < strategy.makespan_seconds ? '暂停' : time >= strategy.makespan_seconds ? '重新播放' : '开始配送'}</button>
              <select aria-label="仿真播放速度" value={speed} onChange={e => setSpeed(Number(e.target.value))}><option value={10}>10 倍速</option><option value={30}>30 倍速</option><option value={120}>120 倍速</option></select></div>
            <input type="range" aria-label="配送仿真进度" min="0" max={strategy.makespan_seconds || 1} step="any" value={time} onChange={e => { setRunning(false); setTime(Number(e.target.value)) }} />
            <div className="delivery-time"><span>{minutes(time)} / {minutes(strategy.makespan_seconds)}</span><strong>已送达 {completed} / {strategy.jobs.length}</strong></div>
          </section>
          <section className="delivery-orders"><h2>配送订单 <small>点击查看路线</small></h2>{strategy.jobs.map(job => <button type="button" key={job.id} className={selected === job.id ? 'selected' : ''} onClick={() => setSelected(job.id)}>
            <span><strong>{job.id}</strong><em>{deliveryState(job, time)}</em></span><span>{job.drone_id} · {job.payload_kg} 千克 · 往返 {(job.distance_m / 1000).toFixed(2)} 公里</span><span>预计下单后 {minutes(job.delivered_at)} 送达</span>
            {selected === job.id && <small>绕障增加 {(job.detour_m / 1000).toFixed(2)} 公里 · 返回后电量 {job.battery_after.toFixed(1)}%{job.charge_seconds > 0 ? ` · 起飞前充电 ${minutes(job.charge_seconds)}` : ''}</small>}</button>)}
            {strategy.rejected.map(order => <p className="delivery-error" key={order.id}>{order.id} 未派出：{order.reason}</p>)}
          </section>
        </>}
        {continuous ? <details className="delivery-model"><summary>连续调度规则</summary>
          {continuous.city_network && <p>每轮比较不同飞机与订单的组合。封闭航段时，从当前位置重算剩余航程。若任一受影响的飞机无法完成任务并返站，整次变更会撤销。</p>}
          {continuous.coordinated && <p>同一取货点的两单可合送，逐站核算交付时间与电量。起降、交接或航段存在冲突时，尝试错峰起飞。拼单与错峰均为仿真策略。</p>}
          <p>新单到达或设备返站时，重新核算等待队列。优先保障已接货和已分配订单，再按优先级与截止时间派单。加急不会中断已派出的任务。</p>
          <p>每趟送达后自动返回基地。下一趟电量不足时先预约充电位，满位时排队。取送、返站和充电均使用仿真时钟。</p>
          {continuous.source === 'orders' && <p>原单按创建推演时的设备状态、航线与站点资源计算。取餐位不会因预计交付而提前释放。业务变化请回运行中心重新核算。</p>}
          <p>追加订单只参加当前仿真，不占用业务运力，不下发飞控指令。</p>
        </details> : frozen ? <details className="delivery-model"><summary>推演范围与依据</summary>
          <p>按调度台保存的路线、时间和预计耗电重放。仿真从快照时刻开始，到站后结束。更改倍速只影响播放速度。</p>
          <p>地图位置和电量为推算结果，不含实时遥测、建筑和气象变化。业务调度请回工作台核对。</p>
        </details> : <details className="delivery-model"><summary>仿真范围与参数</summary><p>{liveMode && plan ? `当前运行使用创建时保存的场景：${plan.stations.length} 个站点、${plan.drones.length} 架飞机。` : '示例城市中心与随机订单均为演示数据。每城 2 个站点、4 架飞机。'}每单按“站点 → 取货 → 送货 → 返站”执行，不拼单。固定分层巡航，绕开覆盖巡航高度的模拟建筑，并保留 30 米水平间隔。</p><p>{liveMode ? '飞行速度、载重和初始电量取自创建时的机队配置。' : '速度 14 米/秒、载重上限 3 千克。'}电耗 1.5%/公里、储备电量 25%、取送各停留 30 秒，均为仿真假设。电量不足时安排站内充电。当前不含真实建筑、地形、天气或真实飞控。</p><p>航线在矩形障碍模型下选择最短可行路径；派单优化限于独立往返任务，不代表拼单或带时限任务的全局最优。</p></details>}
      </aside>
    </div>
    <footer className="delivery-status-footer"><span>{liveMode ? '后端仿真时钟 · 地图与运行状态同步' : '同组输入 · 安全往返航程对比'}</span><span>{continuous ? '连续推演 · 不修改业务订单' : frozen ? '快照推演 · 不修改业务订单' : '合成场景，不代表真实城市效率'}</span></footer>
  </main>
}
