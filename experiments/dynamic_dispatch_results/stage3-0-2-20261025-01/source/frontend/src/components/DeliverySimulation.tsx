import { useCallback, useEffect, useRef, useState } from 'react'
import * as Cesium from 'cesium'
import { Crosshair, Pause, Play, RefreshCw, Compass, LocateFixed } from 'lucide-react'
import { requestJson } from '../services/api'
import { deliveryPosition, deliveryState, type DeliveryPlan, type DeliveryPoint } from '../services/deliveryPlayback'
import { configureMap } from '../services/basemap'
import { chinaCameraView, createMapViewer, returnToChina } from '../services/mapWorkspace'
import type { DeliveryCity } from '../services/deliveryCities'
import { LiveDeliveryControls } from './LiveDeliveryControls'
import { WorkspaceNavigation, type WorkspacePage } from './WorkspaceNavigation'
import { DeliveryExperiment } from './DeliveryExperiment'
import { installDeliveryMapLabels } from '../services/deliveryMapLabels'
import { deliveryLocalPoint, type DeliveryRunSnapshot, type DeliveryMapPick, type DeliveryPickKind } from '../services/deliveryRuntime'
import './DeliverySimulation.css'

interface City { id: string; name: string; lon: number; lat: number }
const minutes = (seconds: number | null) => seconds === null ? '—' : `${(seconds / 60).toFixed(1)} 分钟`
const cartesian = (point: DeliveryPoint) => Cesium.Cartesian3.fromDegrees(point.lon, point.lat, point.alt)
const colors = ['#67d9f4', '#f9be65', '#a99bff', '#5ee7b0']

export function DeliverySimulation({ onClose, initialView = 'delivery', onNavigate, initialCity, onChooseCity }: { onClose: () => void; initialView?: 'delivery' | 'experiment'; onNavigate?: (page: WorkspacePage) => void; initialCity?: DeliveryCity; onChooseCity?: () => void }) {
  const [cities, setCities] = useState<City[]>([])
  const [cityId, setCityId] = useState(initialCity?.id ?? 'shenzhen')
  const initialCityRef = useRef(initialCity)
  const [lon, setLon] = useState(118.7969), [lat, setLat] = useState(32.0603)
  const [count, setCount] = useState(12), [seed, setSeed] = useState(42)
  const [comparisonPlan, setPlan] = useState<DeliveryPlan | null>(null)
  const [page, setPage] = useState<'delivery' | 'experiment'>(initialView)
  const [experimentMap, setExperimentMap] = useState(false)
  const liveMode = page === 'delivery'
  const [livePlan, setLivePlan] = useState<DeliveryPlan | null>(null)
  const [liveFrame, setLiveFrame] = useState<DeliveryRunSnapshot | null>(null)
  const [pickKind, setPickKind] = useState<DeliveryPickKind | null>(null)
  const mapPicker = useRef<((point: DeliveryMapPick) => void) | null>(null)
  const registerMapPicker = useCallback((handler: ((point: DeliveryMapPick) => void) | null) => { mapPicker.current = handler }, [])
  const liveRevision = useRef('')
  const mapCenter = useRef('')
  const plan = liveMode ? livePlan : comparisonPlan
  const [error, setError] = useState<string | null>(null), [loading, setLoading] = useState(false)
  const [method, setMethod] = useState<'optimized' | 'baseline'>('optimized')
  const [time, setTime] = useState(0), [running, setRunning] = useState(false), [speed, setSpeed] = useState(30)
  const [selected, setSelected] = useState<string | null>(null)
  const container = useRef<HTMLDivElement>(null), viewer = useRef<Cesium.Viewer | null>(null)
  const request = useRef<AbortController | null>(null)
  const strategy = plan?.[liveMode ? 'optimized' : method]
  const playing = !liveMode && running && !!strategy && time < strategy.makespan_seconds
  const receiveFrame = useCallback((frame: DeliveryRunSnapshot) => {
    if (frame.plan && liveRevision.current !== `${frame.id}:${frame.revision}`) {
      liveRevision.current = `${frame.id}:${frame.revision}`
      setLivePlan(frame.plan)
      const jobs = frame.plan.optimized.jobs
      setSelected(previous => previous && jobs.some(job => job.id === previous) ? previous : jobs[0]?.id ?? null)
    }
    setLiveFrame(frame); setTime(frame.time)
  }, [])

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
  }, [liveMode, pickKind, plan])

  useEffect(() => {
    const controller = new AbortController()
    void requestJson('/api/delivery/cities', { signal: controller.signal }).then((data) => {
      if (typeof data !== 'object' || data === null || !('cities' in data) || !Array.isArray(data.cities)) throw new Error('城市列表格式不正确')
      setCities(data.cities as City[])
    }).catch((cause) => { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : '城市加载失败') })
    return () => { controller.abort(); request.current?.abort() }
  }, [])

  useEffect(() => {
    if (!container.current) return
    const map = createMapViewer(container.current, { baseLayer: false, animation: false, timeline: false,
      baseLayerPicker: false, geocoder: false, homeButton: false, sceneModePicker: false,
      navigationHelpButton: false, fullscreenButton: false, selectionIndicator: false, infoBox: false })
    if (!map) return
    viewer.current = map
    const removeLabelLayout = installDeliveryMapLabels(map)
    const removeBasemap = configureMap(map, import.meta.env.VITE_TIANDITU_TOKEN)
    const removeInitialCamera = map.scene.postRender.addEventListener(() => {
      const city = initialCityRef.current
      map.camera.setView(city ? { destination: Cesium.Cartesian3.fromDegrees(city.lon, city.lat, 16000),
        orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 } } : chinaCameraView())
      removeInitialCamera()
    })
    const attribution = map.container.querySelector('.cesium-credit-expand-link')
    if (attribution) { attribution.textContent = '地图数据来源'; attribution.setAttribute('aria-label', '地图数据来源') }
    const title = map.container.querySelector('.cesium-credit-lightbox-title')
    if (title) title.textContent = '地图数据来源'
    map.container.querySelector('.cesium-credit-lightbox-close')?.setAttribute('aria-label', '关闭地图数据来源')
    return () => { removeInitialCamera(); removeLabelLayout(); removeBasemap(); viewer.current = null; map.destroy() }
  }, [])

  useEffect(() => {
    const map = viewer.current
    if (!map || !plan || !strategy) return
    map.entities.removeAll()
    for (const obstacle of plan.obstacles) map.entities.add({ id: `obstacle:${obstacle.id}`, polygon: {
      hierarchy: new Cesium.PolygonHierarchy(obstacle.corners.map(cartesian)), height: 0, extrudedHeight: obstacle.height_m,
      material: Cesium.Color.fromCssColorString('#f28c5a').withAlpha(.35), outline: true } })
    for (const station of plan.stations) map.entities.add({ id: `station:${station.id}`, position: cartesian(station), properties: { labelEligible: true, labelPriority: 30 },
      point: { pixelSize: 14, color: Cesium.Color.WHITE, outlineWidth: 3, outlineColor: Cesium.Color.fromCssColorString('#5ddbb0'), disableDepthTestDistance: Number.POSITIVE_INFINITY },
      label: { text: station.id, font: '13px Microsoft YaHei', verticalOrigin: Cesium.VerticalOrigin.BOTTOM, pixelOffset: new Cesium.Cartesian2(0, -25), showBackground: true, backgroundColor: Cesium.Color.fromCssColorString('#0b1622'), disableDepthTestDistance: Number.POSITIVE_INFINITY } })
    for (const drone of plan.drones) {
      const color = Cesium.Color.fromCssColorString(colors[plan.drones.indexOf(drone) % colors.length])
      map.entities.add({ id: `drone:${drone.id}`, position: cartesian(drone.home), properties: { labelEligible: false, labelPriority: 40 }, point: { pixelSize: 11, color, outlineWidth: 2, outlineColor: Cesium.Color.WHITE, disableDepthTestDistance: Number.POSITIVE_INFINITY },
        label: { text: drone.id, font: '12px Microsoft YaHei', verticalOrigin: Cesium.VerticalOrigin.BOTTOM, pixelOffset: new Cesium.Cartesian2(0, -22), showBackground: true, backgroundColor: Cesium.Color.fromCssColorString('#0b1622'), disableDepthTestDistance: Number.POSITIVE_INFINITY } })
    }
    for (const job of strategy.jobs) map.entities.add({ id: `job:${job.id}`, polyline: { positions: job.timeline.map(cartesian),
      width: 3, material: Cesium.Color.fromCssColorString(colors[Math.max(0, plan.drones.findIndex(d => d.id === job.drone_id)) % colors.length]).withAlpha(.8) } })
    const centerKey = `${plan.center.lon}:${plan.center.lat}`
    if (mapCenter.current !== centerKey) {
      mapCenter.current = centerKey
      map.camera.flyTo({ destination: Cesium.Cartesian3.fromDegrees(plan.center.lon, plan.center.lat, 16000), duration: .8,
        orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 } })
    }
  }, [plan, strategy])

  useEffect(() => {
    const map = viewer.current
    if (!map || !plan || !strategy) return
    // MOZI V2：同步实时充电站状态
    if (liveMode && liveFrame?.stations) {
      for (const station of liveFrame.stations) {
        const entity = map.entities.getById(`station:${station.id}`)
        if (!entity) continue

        const labelText = `${station.id}\n`
          + `充电 ${station.charging_count}/${station.charging_slots}`
          + ` · 排队 ${station.waiting_count}`
        if (entity.label) {
          entity.label.text = new Cesium.ConstantProperty(labelText)
        }

        const color = station.waiting_count > 0
          ? '#ffb454'
          : station.available_slots === 0 ? '#fb7185' : '#5ddbb0'
        if (entity.point) {
          entity.point.outlineColor = new Cesium.ConstantProperty(Cesium.Color.fromCssColorString(color))
        }
      }
    }
    for (const drone of plan.drones) {
      const job = strategy.jobs.find(job => job.drone_id === drone.id && job.start <= time && time < job.return_at)
      const entity = map.entities.getById(`drone:${drone.id}`)
      if (entity) {
        const serverDrone = liveMode ? liveFrame?.drones.find(item => item.id === drone.id) : null
        entity.position = new Cesium.ConstantPositionProperty(cartesian(serverDrone?.position ?? (job ? deliveryPosition(job.timeline, time) : drone.home)))
        if (entity.properties) {
          entity.properties.labelEligible = new Cesium.ConstantProperty(Boolean(job && (job.id === selected || time > job.start + 1)))
          entity.properties.labelPriority = new Cesium.ConstantProperty(job?.id === selected ? 90 : 40)
        }
      }
    }
    for (const job of strategy.jobs) {
      const entity = map.entities.getById(`job:${job.id}`)
      if (entity) entity.show = job.cancelled_at === undefined && !(liveMode && liveFrame?.blocked) && (job.id === selected || (time >= job.start && time < job.return_at))
    }
    map.entities.removeById('取货点'); map.entities.removeById('送达点')
    const job = strategy.jobs.find(job => job.id === selected)
    if (job) for (const [id, point] of [['取货点', job.pickup], ['送达点', job.dropoff]] as const) map.entities.add({ id, position: cartesian(point), properties: { labelEligible: true, labelPriority: 80 },
      point: { pixelSize: 10, color: id === '取货点' ? Cesium.Color.YELLOW : Cesium.Color.LIME, disableDepthTestDistance: Number.POSITIVE_INFINITY },
      label: { text: id, font: '13px Microsoft YaHei', verticalOrigin: Cesium.VerticalOrigin.BOTTOM, pixelOffset: new Cesium.Cartesian2(0, -20), showBackground: true, backgroundColor: Cesium.Color.fromCssColorString('#0b1622'), disableDepthTestDistance: Number.POSITIVE_INFINITY } })
  }, [plan, strategy, selected, time, liveMode, liveFrame])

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
  const cityName = plan?.city_name ?? cities.find(city => city.id === cityId)?.name ?? initialCity?.name ?? '自定义城市'
  return <main className={`delivery-simulation ${liveMode ? 'is-live' : 'is-experiment'} ${experimentMap ? 'show-experiment-map' : ''}`}>
    <header className="delivery-header">
      <div className="workspace-brand"><span className="workspace-brand-mark"><Crosshair size={22} /></span><strong>SkyMind</strong><span>低空协同</span></div>
      <WorkspaceNavigation active={page} onNavigate={next => {
        if (onNavigate) { onNavigate(next); return }
        if (next === 'overview') { onClose(); return }
        if (next === 'benchmark') { onClose(); return }
        setPage(next); setRunning(false); setTime(next === 'delivery' ? liveFrame?.time ?? 0 : 0)
        setPickKind(null); if (next === 'delivery') liveRevision.current = ''
      }} />
      <span className="workspace-badge">合成仿真</span>
    </header>
    <div className="delivery-workspace">
      <div className="delivery-context"><div><h1>{liveMode ? '实时配送运行' : '同组订单，比较配送方案'}</h1>
        <p>{liveMode ? '新订单进入后续队列，在飞任务继续执行。' : '结合可执行订单、未派出数量与航程，比较同一场景。'}</p></div>
        {!liveMode && comparisonPlan ? <button type="button" onClick={() => setExperimentMap(value => !value)}>{experimentMap ? '返回实验结果' : '查看回放航线'}</button>
          : <div className="delivery-city-switch"><span>{cityName}</span>{onChooseCity && <button type="button" onClick={onChooseCity}><Compass size={15} />切换城市</button>}</div>}</div>
      {liveMode && <dl className="delivery-overview" aria-label="仿真机队与订单概览">
        <div><dt>机队规模</dt><dd>{liveFrame ? liveFrame.drones.length : '—'}<small> 架</small></dd></div>
        <div><dt>{liveFrame?.state === 'STOPPED' ? '未送达' : '待送达'}</dt><dd>{liveFrame ? Math.max(0, liveFrame.metrics.accepted - liveFrame.metrics.delivered - (liveFrame.metrics.failed ?? 0)) + (liveFrame.dispatch?.waiting_count ?? 0) + (liveFrame.dispatch?.stopped_waiting_count ?? 0) : '—'}<small> 单</small></dd></div>
        <div><dt>已送达</dt><dd>{liveFrame ? liveFrame.metrics.delivered : '—'}<small> 单</small></dd></div>
        <div><dt>未派出</dt><dd>{liveFrame ? liveFrame.metrics.rejected : '—'}<small> 单</small></dd></div>
      </dl>}
      <div className="delivery-map-stage" hidden={!liveMode && !experimentMap}>
      <div className="delivery-map" ref={container} aria-label="中国区域多城市配送仿真地图" />
      <div className="delivery-map-tools" role="group" aria-label="配送地图视角">
        <button type="button" onClick={() => { if (viewer.current) returnToChina(viewer.current) }}><Compass size={15} />中国全局</button>
        <button type="button" onClick={() => { if (viewer.current && plan) viewer.current.camera.flyTo({ destination: Cesium.Cartesian3.fromDegrees(plan.center.lon, plan.center.lat, 16000), orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 }, duration: .6 }) }} disabled={!plan}><Compass size={15} />全城视角</button>
        <button type="button" disabled={!plan} onClick={() => {
          const map = viewer.current
          const points = liveMode ? liveFrame?.drones.map(drone => cartesian(drone.position)) ?? []
            : plan?.drones.map(drone => {
              const job = strategy?.jobs.find(item => item.drone_id === drone.id && item.start <= time && time < item.return_at)
              return cartesian(job ? deliveryPosition(job.timeline, time) : drone.home)
            }) ?? []
          if (map && points.length) map.camera.flyToBoundingSphere(Cesium.BoundingSphere.fromPoints(points), { duration: .6,
            offset: new Cesium.HeadingPitchRange(0, -Math.PI / 2, Math.max(4000, Cesium.BoundingSphere.fromPoints(points).radius * 3)) })
        }}><LocateFixed size={15} />定位机队</button>
      </div>
      {!plan && <p className="delivery-map-empty">尚未创建运行 · 在右侧配置订单并创建，机队与航线将在此显示。</p>}
      {plan && <div className="delivery-map-key">● 配送站　<span>橙色区域：模拟障碍</span>　点击订单查看航线</div>}
      {liveMode && pickKind && <div className="delivery-map-pick" role="status">请点击地图选择{pickKind === 'pickup' ? '取货点' : pickKind === 'dropoff' ? '送货点' : '禁飞区中心'}<button type="button" onClick={() => setPickKind(null)}>取消</button></div>}
      </div>
      {!liveMode && !experimentMap && <div className="delivery-experiment-stage">{comparisonPlan
        ? <DeliveryExperiment plan={comparisonPlan} />
        : <div className="experiment-empty"><h2>从同一组订单开始比较</h2><p>选择城市、订单数与随机种子，生成两个策略的安全往返方案。</p>
          <button type="button" className="delivery-primary" disabled={loading} onClick={() => void generate()}>{loading ? '正在规划…' : '生成同组实验'}</button></div>}</div>}
      <aside className="delivery-sidebar">
        <details className={`delivery-scene-setup ${liveMode ? '' : 'is-comparison'}`} open={!liveMode || !liveFrame || liveFrame.state === 'STOPPED'}>
          <summary>场景设置{liveMode && livePlan ? ` · 当前运行：${livePlan.city_name}` : ''}</summary>
        <form onSubmit={event => { event.preventDefault(); if (!liveMode) void generate() }} className="delivery-config">
          <h2>选择配送城市</h2><label>配送区域<select value={cityId} onChange={e => setCityId(e.target.value)} disabled={loading}>
            {!cities.length && <option value="shenzhen">深圳</option>}{cities.map(city => <option key={city.id} value={city.id}>{city.name}</option>)}<option value="custom">其他城市（中心坐标）</option></select></label>
          {cityId === 'custom' && <div className="delivery-fields"><label>中心经度<input type="number" step="any" min="73" max="135" required value={lon} onChange={e => setLon(Number(e.target.value))} /></label><label>中心纬度<input type="number" step="any" min="18" max="54" required value={lat} onChange={e => setLat(Number(e.target.value))} /></label></div>}
          <div className="delivery-fields"><label>订单数量<input type="number" min={liveMode ? 0 : 1} max="30" required value={count} onChange={e => setCount(Number(e.target.value))} /></label><label>随机种子<input type="number" min="0" max="2147483647" required value={seed} onChange={e => setSeed(Number(e.target.value))} /></label></div>
          {!liveMode && <button className="delivery-primary" type="submit" disabled={loading}><RefreshCw size={14} /> {loading ? '正在规划安全航线…' : '生成订单并规划'}</button>}
          {error && <p className="delivery-error" role="alert">{error}。可检查后端后重新生成。</p>}
        </form>
        </details>
        {liveMode && <LiveDeliveryControls restoreSavedRun={!initialCity} config={{ city_id: cityId, seed, order_count: count, ...(cityId === 'custom' ? { lon, lat } : {}) }} onFrame={receiveFrame} selectedId={selected} onSelect={setSelected} registerMapPicker={registerMapPicker} onRequestPoint={setPickKind} />}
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
        <details className="delivery-model"><summary>仿真范围与参数</summary><p>{liveMode && plan ? `当前运行使用创建时保存的场景：${plan.stations.length} 个站点、${plan.drones.length} 架飞机。` : '示例城市中心与随机订单均为演示数据。每城 2 个站点、4 架飞机。'}每单按“站点 → 取货 → 送货 → 返站”执行，不拼单。固定分层巡航，绕开覆盖巡航高度的模拟建筑，并保留 30 米水平间隔。</p><p>{liveMode ? '飞行速度、载重和初始电量取自创建时的机队配置。' : '速度 14 米/秒、载重上限 3 千克。'}电耗 1.5%/公里、储备电量 25%、取送各停留 30 秒，均为仿真假设。电量不足时安排站内充电。当前不含真实建筑、地形、天气或真实飞控。</p><p>航线在矩形障碍模型下选择最短可行路径；派单优化限于独立往返任务，不代表拼单或带时限任务的全局最优。</p></details>
      </aside>
    </div>
    <footer className="delivery-status-footer"><span>{liveMode ? '后端仿真时钟 · 地图与运行状态同步' : '同组输入 · 安全往返航程对比'}</span><span>合成场景，不代表真实城市效率</span></footer>
  </main>
}
