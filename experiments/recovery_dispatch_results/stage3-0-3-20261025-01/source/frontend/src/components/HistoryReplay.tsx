import { memo, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import * as Cesium from 'cesium'
import { configureMap } from '../services/basemap'
import { createMapViewer } from '../services/mapWorkspace'
import { installDeliveryMapLabels } from '../services/deliveryMapLabels'
import { deliveryRunStateLabel, faultStatusLabel } from '../services/deliveryRuntime'
import { historyAlgorithmLabel } from '../services/deliveryHistory'
import { buildReplayTrails, loadReplay, readReplay, ReplayClock, type ReplayArchive, type ReplayView, type HistoryEvent } from '../services/historyReplay'
import './HistoryReplay.css'
import { OrderRecovery } from './OrderRecovery'

const seconds = (time: number) => `${time.toFixed(1)} 秒`
const palette = ['#65cde0', '#e5b66e', '#a99bff', '#68d6b2']
const point = (position: { lon: number; lat: number; alt: number }) => Cesium.Cartesian3.fromDegrees(position.lon, position.lat, position.alt)

function updateHistoryMap(map: Cesium.Viewer, epoch: Cesium.JulianDate, view: ReplayView) {
  map.clock.currentTime = Cesium.JulianDate.addSeconds(epoch, view.time, new Cesium.JulianDate())
  for (const entity of map.entities.values) if (entity.id.startsWith('history-drone:')) entity.show = false
  for (const drone of view.drones) {
    const entity = map.entities.getById(`history-drone:${drone.id}`)
    if (!entity) continue
    entity.show = true
    entity.position = new Cesium.ConstantPositionProperty(point(drone.position))
    if (entity.label) entity.label.text = new Cesium.ConstantProperty(`${drone.id}\n${drone.phase} · ${drone.position.alt.toFixed(1)} 米`)
    if (entity.point) entity.point.outlineColor = new Cesium.ConstantProperty(drone.faulted ? Cesium.Color.fromCssColorString('#fa8f91') : Cesium.Color.WHITE)
  }
  map.scene.requestRender()
}

function HistoryReplayMap({ archive, view }: { archive: ReplayArchive; view: ReplayView }) {
  const container = useRef<HTMLDivElement>(null)
  const viewer = useRef<Cesium.Viewer | null>(null)
  const epoch = useMemo(() => Cesium.JulianDate.fromIso8601(archive.detail.started_at ?? archive.detail.created_at), [archive])
  useEffect(() => {
    if (!container.current) return
    const map = createMapViewer(container.current, { baseLayer: false, animation: false, timeline: false,
      baseLayerPicker: false, geocoder: false, homeButton: false, sceneModePicker: false,
      navigationHelpButton: false, fullscreenButton: false, selectionIndicator: false, infoBox: false })
    if (!map) return
    viewer.current = map
    map.clock.shouldAnimate = false
    const removeBasemap = configureMap(map, import.meta.env.VITE_TIANDITU_TOKEN)
    const removeLabels = installDeliveryMapLabels(map)
    const ids = [...new Set(archive.frames.flatMap(frame => frame.drones.map(drone => drone.id)))]
    const tint = (id: string) => Cesium.Color.fromCssColorString(palette[ids.indexOf(id) % palette.length])
    const trails = buildReplayTrails(archive)
    trails.forEach((segment, index) => map.entities.add({ id: `history-route:${index}`, polyline: {
      positions: segment.points.map(point), width: 2, material: tint(segment.droneId).withAlpha(.6) } }))
    ids.forEach(id => map.entities.add({ id: `history-drone:${id}`, show: false,
      properties: { labelEligible: true, labelPriority: 80 },
      point: { pixelSize: 13, color: tint(id), outlineWidth: 2, outlineColor: Cesium.Color.WHITE, disableDepthTestDistance: Number.POSITIVE_INFINITY },
      label: { text: id, font: '12px Microsoft YaHei', pixelOffset: new Cesium.Cartesian2(0, -25),
        verticalOrigin: Cesium.VerticalOrigin.BOTTOM, showBackground: true, backgroundColor: Cesium.Color.fromCssColorString('#0b1622'),
        disableDepthTestDistance: Number.POSITIVE_INFINITY } }))
    const positions = [...archive.frames[0].drones.map(drone => point(drone.position)), ...trails.flatMap(segment => segment.points.map(point))]
    const fit = () => {
      if (positions.length) {
        const bounds = Cesium.BoundingSphere.fromPoints(positions)
        map.camera.viewBoundingSphere(bounds, new Cesium.HeadingPitchRange(0, -Math.PI / 3, Math.max(5000, bounds.radius * 3)))
        map.camera.lookAtTransform(Cesium.Matrix4.IDENTITY)
      }
    }
    const removeInitial = map.scene.postRender.addEventListener(() => { fit(); removeInitial() })
    const credits = map.container.querySelector('.cesium-credit-expand-link')
    if (credits) { credits.textContent = '地图数据来源'; credits.setAttribute('aria-label', '地图数据来源') }
    return () => { removeInitial(); removeLabels(); removeBasemap(); viewer.current = null; map.destroy() }
  }, [archive])
  useEffect(() => {
    const map = viewer.current
    if (!map) return
    updateHistoryMap(map, epoch, view)
  }, [epoch, view])
  return <div className="history-replay-map" ref={container} role="region" aria-label="历史实验三维轨迹地图" />
}

const HistoryEvents = memo(function HistoryEvents({ events, currentId, start, end, seek }: {
  events: HistoryEvent[]; currentId: number; start: number; end: number; seek: (time: number) => void
}) {
  return <ol className="history-replay-events" aria-label="历史事件时间轴">{events.map(event => <li key={event.id}>
    <button type="button" className={event.id > currentId ? 'is-future' : ''} aria-current={event.id === currentId ? 'step' : undefined}
      disabled={event.time < start || event.time > end} onClick={() => seek(event.time)} aria-label={`定位事件 ${event.id}：${event.message}`}>
      <time>{seconds(event.time)}</time><span>{event.message}</span></button>
  </li>)}</ol>
})

function ReplayPlayer({ archive }: { archive: ReplayArchive }) {
  const clock = useMemo(() => new ReplayClock(archive.times), [archive])
  const playback = useSyncExternalStore(clock.subscribe, clock.getSnapshot)
  const view = useMemo(() => readReplay(archive, playback.time), [archive, playback.time])
  useEffect(() => {
    if (!playback.playing) return
    let previous = performance.now(), frame = 0
    const update = (now: number) => {
      if (now - previous >= 50) { clock.advance((now - previous) / 1000); previous = now }
      frame = requestAnimationFrame(update)
    }
    frame = requestAnimationFrame(update)
    return () => cancelAnimationFrame(frame)
  }, [clock, playback.playing])
  useEffect(() => {
    const hide = () => { if (document.hidden) clock.pause() }
    document.addEventListener('visibilitychange', hide)
    return () => document.removeEventListener('visibilitychange', hide)
  }, [clock])
  const end = playback.time === archive.end
  return <div className="history-replay-body">
    <div className="history-replay-visual">
      <div className="history-replay-map-stage"><HistoryReplayMap archive={archive} view={view} />
        <p className="history-replay-map-key">三维定位点与已存轨迹 · 全记录范围 · 断点分段显示</p></div>
      <section className="history-replay-controls" aria-label="历史回放播放器">
        <div className="history-replay-actions">
          <button type="button" onClick={playback.playing ? clock.pause : clock.play} disabled={!playback.playing && end}>{playback.playing ? '暂停回放' : '播放回放'}</button>
          <button type="button" onClick={clock.restart}>从头播放</button>
          <button type="button" onClick={() => clock.step(-1)} disabled={playback.time === archive.start}>上一采样点</button>
          <button type="button" onClick={() => clock.step(1)} disabled={end}>下一采样点</button>
          <button type="button" onClick={clock.home}>回到实验起点</button>
          <label>倍速<select aria-label="历史回放倍速" value={playback.speed} onChange={event => clock.setSpeed(Number(event.target.value))}>
            <option value={1}>1×</option><option value={2}>2×</option><option value={4}>4×</option></select></label>
        </div>
        <label className="history-replay-range">历史仿真时间
          <input type="range" aria-label="历史回放时间轴" min={archive.start} max={archive.end} step="any" value={playback.time}
            disabled={archive.start === archive.end} onChange={event => clock.seek(Number(event.target.value))} />
        </label>
        <div className="history-replay-time"><output aria-label="当前历史仿真时间">{seconds(playback.time)}</output>
          <span>{seconds(archive.start)} → {seconds(archive.end)} · {end ? '已到记录终点' : playback.playing ? '播放中' : '已暂停'}</span></div>
        {archive.detail.recording.has_earlier_gap && <p className="history-replay-notice">部分历史：仅回放 {seconds(archive.start)} 起已记录的范围，更早轨迹缺失。</p>}
        {view.gaps.length > 0 && <details className="history-replay-notice"><summary>位置保持提示 · {view.gaps.length} 架</summary>{view.gaps.map(message => <p key={message}>{message}</p>)}</details>}
      </section>
    </div>
    <aside className="history-replay-sidebar" aria-label="历史回放状态与事件">
      <h2>历史检查点</h2><p className="history-replay-muted">状态时刻 {seconds(view.checkpointTime)} · {deliveryRunStateLabel({ state: view.runState, end_reason: view.endReason })}</p>
      <p>送达 {view.metrics.delivered} · 失败 {view.metrics.failed ?? 0} · 拒单 {view.metrics.rejected}<br />迟到送达 {view.metrics.late_delivered ?? 0}</p>
      {view.dispatch && <p>滚动调度：等待 {view.dispatch.waiting_count} 单 · 待释放 {view.dispatch.future_count} 单<br />可用 {view.dispatch.available_drone_count} 架 · 忙碌 {view.dispatch.busy_drone_count} 架</p>}
      <h3>无人机</h3><div className="history-replay-fleet">{view.drones.map(drone => <article key={drone.id}>
        <strong>{drone.id}</strong><span>{drone.phase}</span><span>高度 {drone.position.alt.toFixed(1)} 米 · 电量 {drone.battery.toFixed(1)}%</span>
        <small>{drone.position.lon.toFixed(6)}, {drone.position.lat.toFixed(6)}</small><span>关联订单 {drone.order_id ?? '无'}</span>
        {drone.attempt_id && <small>{drone.faulted ? '中断尝试' : '当前尝试'}：{drone.attempt_id}</small>}
      </article>)}</div>
      <h3>订单</h3>{view.orders.length ? view.orders.map(order => <div key={order.id}><p>{order.id} · {order.state}{order.late_delivered ? ' · 迟到送达' : ''}</p>
        <OrderRecovery order={order} /></div>) : <p className="history-replay-muted">此检查点尚无订单记录。</p>}
      <h3>模拟故障</h3>{view.faults.length ? view.faults.map(fault => <p key={fault.id}><code>{fault.id}</code> · {faultStatusLabel[fault.status]}</p>) : <p className="history-replay-muted">此检查点尚无故障事件。</p>}
      <h3>事件时间轴 · {archive.events.length}</h3><p className="history-replay-muted">点击定位历史时刻，业务状态以检查点为准。</p>
      <HistoryEvents events={archive.events} currentId={view.events.at(-1)?.id ?? 0} start={archive.start} end={archive.end} seek={clock.seek} />
    </aside>
  </div>
}

export function HistoryReplay({ runId, onClose }: { runId: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const close = useRef<HTMLButtonElement>(null)
  const [archive, setArchive] = useState<ReplayArchive | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    const element = dialog.current, opener = document.activeElement as HTMLElement | null
    element?.showModal(); close.current?.focus()
    return () => { element?.close(); if (opener?.isConnected) opener.focus() }
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    void loadReplay(runId, { signal: controller.signal }).then(value => { if (!controller.signal.aborted) setArchive(value) })
      .catch(cause => { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : '历史回放加载失败') })
    return () => controller.abort()
  }, [runId])
  return createPortal(<dialog ref={dialog} className="history-replay-dialog" aria-label="三维历史实验回放" onCancel={event => { event.preventDefault(); onClose() }}>
    <header className="history-replay-header"><div><h1>SkyMind <span>三维历史回放</span></h1><code>{runId}</code>
      {archive && <p>{archive.detail.city_name} · {historyAlgorithmLabel(archive.detail.method)} · {deliveryRunStateLabel(archive.detail)} · 最终送达 {archive.detail.metrics.delivered} / 失败 {archive.detail.metrics.failed}</p>}</div>
      <button type="button" ref={close} onClick={onClose}>退出回放</button></header>
    <p className="history-replay-isolation">只读存档 · 仿真秒时间轴 · 原实时运行保持自身状态，退出后恢复工作台查询。</p>
    {error ? <p className="history-replay-error" role="alert">{error}。可退出后刷新历史记录再试。</p>
      : archive ? <ReplayPlayer key={runId} archive={archive} /> : <p className="history-replay-loading" role="status">正在加载历史轨迹与事件…</p>}
  </dialog>, document.body)
}
