import { useCallback, useEffect, useRef, useState } from 'react'
import * as Cesium from 'cesium'
import { ArrowRight, Check, Compass, Crosshair, Globe2, MapPin, RefreshCw } from 'lucide-react'
import { requestJson } from '../services/api'
import { configureMap } from '../services/basemap'
import type { DeliveryCity } from '../services/deliveryCities'
import { chinaCameraView, createMapViewer } from '../services/mapWorkspace'
import { selectMapLabels, type LabelRect, type MapLabelCandidate } from '../services/mapLabelLayout'
import { WorkspaceNavigation, type WorkspacePage } from './WorkspaceNavigation'
import './ChinaDeliveryEntry.css'

interface Props {
  onSelectCity: (city: DeliveryCity) => void
  onNavigate: (page: WorkspacePage) => void
}

const nationalDestination = () => chinaCameraView().destination
const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches
const coordinate = (value: number, latitude = false) =>
  Math.abs(value).toFixed(4) + '° ' + (latitude ? value >= 0 ? 'N' : 'S' : value >= 0 ? 'E' : 'W')

export function ChinaDeliveryEntry({ onSelectCity, onNavigate }: Props) {
  const container = useRef<HTMLDivElement>(null)
  const viewer = useRef<Cesium.Viewer | null>(null)
  const markers = useRef(new Map<string, HTMLButtonElement>())
  const cityPoints = useRef(new Map<string, Cesium.Cartesian3>())
  const selectedRef = useRef<string | null>(null)
  const scope = useRef<'national' | 'city'>('national')
  const flight = useRef(0)
  const layoutDirty = useRef(true)
  const [cities, setCities] = useState<DeliveryCity[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [focusState, setFocusState] = useState<'idle' | 'focusing' | 'focused'>('idle')
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [retry, setRetry] = useState(0)
  const selectedCity = cities.find(city => city.id === selectedId)

  const chooseCity = useCallback((city: DeliveryCity) => {
    selectedRef.current = city.id
    scope.current = 'city'
    layoutDirty.current = true
    setSelectedId(city.id)
    const map = viewer.current
    if (!map || map.isDestroyed()) return
    const revision = ++flight.current
    map.camera.cancelFlight()
    setFocusState('focusing')
    map.camera.flyToBoundingSphere(new Cesium.BoundingSphere(Cesium.Cartesian3.fromDegrees(city.lon, city.lat), 120000), {
      offset: new Cesium.HeadingPitchRange(0, Cesium.Math.toRadians(-70), 1600000),
      duration: reducedMotion() ? 0 : 1.1,
      complete: () => { if (viewer.current === map && revision === flight.current) setFocusState('focused') },
      cancel: () => { if (viewer.current === map && revision === flight.current) setFocusState('idle') },
    })
  }, [])

  const resetView = useCallback(() => {
    const map = viewer.current
    if (!map || map.isDestroyed()) return
    ++flight.current
    scope.current = 'national'
    map.camera.cancelFlight()
    setFocusState('idle')
    map.camera.flyTo({ destination: nationalDestination(),
      orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 }, duration: reducedMotion() ? 0 : 1 })
  }, [])

  useEffect(() => {
    if (!container.current) return
    const map = createMapViewer(container.current, {
      baseLayer: false, animation: false, timeline: false, baseLayerPicker: false,
      geocoder: false, homeButton: false, sceneModePicker: false, navigationHelpButton: false,
      fullscreenButton: false, selectionIndicator: false, infoBox: false,
      sceneMode: Cesium.SceneMode.SCENE3D, skyBox: false, skyAtmosphere: false,
      contextOptions: { webgl: { alpha: true } },
      requestRenderMode: true, maximumRenderTimeChange: Number.POSITIVE_INFINITY,
    })
    if (!map) return
    viewer.current = map
    const removeBasemap = configureMap(map, import.meta.env.VITE_TIANDITU_TOKEN)
    map.scene.backgroundColor = Cesium.Color.TRANSPARENT
    map.scene.globe.showGroundAtmosphere = false
    if (map.scene.sun) map.scene.sun.show = false
    if (map.scene.moon) map.scene.moon.show = false
    map.scene.screenSpaceCameraController.minimumZoomDistance = 100000
    map.scene.screenSpaceCameraController.maximumZoomDistance = 14000000

    let cameraReady = false
    const removeInitialView = map.scene.postRender.addEventListener(() => {
      map.camera.setView({ destination: nationalDestination(),
        orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 } })
      cameraReady = true
      removeInitialView()
      map.scene.requestRender()
    })
    const attribution = map.container.querySelector('.cesium-credit-expand-link')
    if (attribution) { attribution.textContent = '地图数据来源'; attribution.setAttribute('aria-label', '地图数据来源') }
    const title = map.container.querySelector('.cesium-credit-lightbox-title')
    if (title) title.textContent = '地图数据来源'
    map.container.querySelector('.cesium-credit-lightbox-close')?.setAttribute('aria-label', '关闭地图数据来源')

    // HTML city markers use real WGS84 positions independently of the basemap.
    const occluder = new Cesium.EllipsoidalOccluder(map.scene.globe.ellipsoid)
    let lastLayout = -Infinity
    let previousSize = ''
    const removeMarkerLayout = map.scene.preRender.addEventListener(() => {
      const bounds = map.scene.canvas.getBoundingClientRect()
      const now = performance.now()
      const size = bounds.width + ':' + bounds.height
      const updateLabels = layoutDirty.current || now - lastLayout >= 120 || size !== previousSize
      const candidates: MapLabelCandidate[] = []
      occluder.cameraPosition = map.camera.positionWC
      for (const [id, point] of cityPoints.current) {
        const node = markers.current.get(id)
        if (!node) continue
        const pixel = occluder.isPointVisible(point)
          ? Cesium.SceneTransforms.worldToWindowCoordinates(map.scene, point) : undefined
        const visible = pixel && Number.isFinite(pixel.x) && Number.isFinite(pixel.y)
          && pixel.x >= 16 && pixel.x <= bounds.width - 16 && pixel.y >= 16 && pixel.y <= bounds.height - 16
        node.style.visibility = visible ? 'visible' : 'hidden'
        if (!visible || !pixel) continue
        node.style.transform = 'translate3d(' + pixel.x + 'px, ' + pixel.y + 'px, 0) translate(-50%, -50%)'
        if (updateLabels) {
          const width = node.querySelector<HTMLElement>('.china-city-marker-name')?.offsetWidth ?? 48
          candidates.push({ id, priority: id === selectedRef.current ? 90 : 40,
            rect: { left: pixel.x - width / 2, right: pixel.x + width / 2, top: pixel.y - 54, bottom: pixel.y - 22 } })
        }
      }
      if (!updateLabels) return
      const blockers: LabelRect[] = []
      const root = map.container.closest('.china-city-entry')
      for (const element of root?.querySelectorAll('.china-entry-heading, .china-map-tools, .china-entry-panel, .cesium-viewer-bottom') ?? []) {
        const rect = element.getBoundingClientRect()
        if (rect.width && rect.height) blockers.push({ left: rect.left - bounds.left, right: rect.right - bounds.left,
          top: rect.top - bounds.top, bottom: rect.bottom - bounds.top })
      }
      const visibleLabels = selectMapLabels(candidates, { left: 8, top: 8, right: bounds.width - 8, bottom: bounds.height - 8 }, blockers, 6)
      for (const [id, node] of markers.current) node.dataset.labelHidden = String(!visibleLabels.has(id))
      lastLayout = now
      previousSize = size
      layoutDirty.current = false
    })
    const removeMoveEnd = map.camera.moveEnd.addEventListener(() => {
      layoutDirty.current = true
      map.scene.requestRender()
    })
    const resize = new ResizeObserver(() => {
      if (map.isDestroyed()) return
      map.resize()
      if (cameraReady && scope.current === 'national') {
        map.camera.setView({ destination: nationalDestination(), orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 } })
      }
      layoutDirty.current = true
      map.scene.requestRender()
    })
    resize.observe(container.current)
    return () => {
      resize.disconnect(); removeInitialView(); removeMarkerLayout(); removeMoveEnd()
      removeBasemap()
      viewer.current = null
      map.destroy()
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void requestJson('/api/delivery/cities', { signal: controller.signal }).then(data => {
      const list = (data as { cities?: unknown } | null)?.cities
      if (!Array.isArray(list) || !list.length || !list.every(city => city && typeof city.id === 'string'
        && typeof city.name === 'string' && Number.isFinite(city.lon) && Number.isFinite(city.lat))) {
        throw new Error('城市列表格式不正确')
      }
      if (!controller.signal.aborted) setCities(list as DeliveryCity[])
    }).catch(cause => {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : '城市列表加载失败')
    }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [retry])

  useEffect(() => {
    cityPoints.current = new Map(cities.map(city => [city.id, Cesium.Cartesian3.fromDegrees(city.lon, city.lat)]))
    layoutDirty.current = true
    viewer.current?.scene.requestRender()
  }, [cities, selectedId])

  return <main className="china-city-entry">
    <header className="china-entry-header">
      <div className="china-entry-brand"><span className="china-entry-brand-mark"><Crosshair size={24} strokeWidth={1.5} /></span>
        <div><strong>SkyMind</strong><span>低空物流数字孪生</span></div></div>
      <WorkspaceNavigation active="delivery" onNavigate={page => { if (page !== 'delivery') onNavigate(page) }} />
      <span className="china-entry-mode"><span />合成仿真</span>
    </header>
    <section className="china-entry-stage" aria-label="配送城市选择">
      <div className="china-entry-heading"><h1>选择配送城市</h1><p>在三维地图中定位城市，开启一次配送仿真。</p></div>
      <div className="china-entry-map" role="region" aria-label="中国区域三维配送地图">
        <div className="china-entry-canvas" ref={container} />
        <div className="china-city-markers" aria-label="地图城市标记">
          {cities.map(city => <button type="button" key={city.id}
            ref={node => { if (node) markers.current.set(city.id, node); else markers.current.delete(city.id) }}
            className="china-city-marker" aria-label={'在地图中选择' + city.name} aria-pressed={selectedId === city.id}
            onClick={() => chooseCity(city)}><span className="china-city-marker-dot" /><span className="china-city-marker-name">{city.name}</span></button>)}
        </div>
        <div className="china-map-tools"><button type="button" onClick={resetView}><Compass size={17} />全国视角</button>
          <span><Globe2 size={15} />三维地图<span className="china-map-hint">拖动浏览 · 滚轮缩放</span></span></div>
      </div>
      <aside className="china-entry-panel" aria-label="城市选择面板">
        <div className="china-panel-heading"><div><span className="china-panel-symbol"><MapPin size={19} /></span><h2>配送城市</h2></div>
          <span className="china-city-count">{loading ? '加载中' : cities.length + ' 座城市'}</span></div>
        <p className="china-panel-intro">选择一座城市，预览它的配送场景。</p>
        {loading && <div className="china-panel-message" role="status"><RefreshCw size={16} />正在加载可选城市…</div>}
        {error && <div className="china-panel-error" role="alert"><p>{error}</p><button type="button"
          onClick={() => { setLoading(true); setError(null); setRetry(value => value + 1) }}><RefreshCw size={15} />重新加载</button></div>}
        <div className="china-city-grid" aria-label="可选配送城市">
          {cities.map(city => <button type="button" className="china-city-choice" key={city.id}
            aria-label={'选择' + city.name} aria-pressed={selectedId === city.id} onClick={() => chooseCity(city)}>
            <MapPin size={17} strokeWidth={1.5} /><span>{city.name}</span>{selectedId === city.id && <Check className="china-city-check" size={15} />}</button>)}
        </div>
        <div className={'china-city-preview' + (selectedCity ? ' has-selection' : '')} aria-live="polite" aria-atomic="true">
          <div className="china-preview-label"><Crosshair size={14} />{selectedCity ? '当前选择' : '等待选择'}</div>
          <strong>{selectedCity?.name ?? '先选择一座城市'}</strong>
          {selectedCity ? <><div className="china-preview-coordinates"><span>{coordinate(selectedCity.lon)}</span><span>{coordinate(selectedCity.lat, true)}</span></div>
            <p className="china-focus-status"><span />{focusState === 'focusing' ? '正在定位城市…' : focusState === 'focused' ? '城市已定位，可进入仿真' : '城市已选中，可自由浏览地图'}</p></>
            : <p>点击地图标记或上方城市卡片。</p>}
        </div>
        <button type="button" className="china-enter-button" disabled={!selectedCity || loading}
          onClick={() => { if (selectedCity) onSelectCity(selectedCity) }}><span>{selectedCity ? '进入' + selectedCity.name + '仿真' : '选择城市后进入仿真'}</span><ArrowRight size={18} /></button>
        <p className="china-panel-footnote">进入后配置订单与派单策略，城市之间独立仿真。</p>
      </aside>
    </section>
  </main>
}
