import { useEffect, useLayoutEffect, useRef } from 'react'
import * as Cesium from 'cesium'
import { configureMap } from '../services/basemap'
import { createMapViewer } from '../services/mapWorkspace'
import { installDeliveryMapLabels } from '../services/deliveryMapLabels'
import { deliveryLocalPoint } from '../services/deliveryRuntime'
import { deliveryPosition } from '../services/deliveryPlayback'
import { geometryError, moveTarget, resizeObstacle, targetPosition,
  type LocalPoint, type ScenarioDocument, type ScenarioTarget, type StrategyResult } from '../services/scenarioWorkbench'

interface Props {
  document: ScenarioDocument; selected: ScenarioTarget | null; editing: boolean
  placing: ScenarioTarget | null; replay?: { result: StrategyResult; time: number; orderId: string | null }
  onChange: (doc: ScenarioDocument) => void; onSelect: (target: ScenarioTarget) => void
  onPlaced: () => void; onError: (message: string) => void
}
const color = (value: string) => Cesium.Color.fromCssColorString(value)
const pointId = (kind: string, id: string) => `editor:${kind}:${id}`
function position(doc: ScenarioDocument, point: LocalPoint, altitude = 0) {
  const phi = doc.center.lat * Math.PI / 180, e2 = 6.69437999014e-3, denominator = 1 - e2 * Math.sin(phi) ** 2
  const north = 6378137 * (1 - e2) / denominator ** 1.5 * Math.PI / 180
  const east = 6378137 / Math.sqrt(denominator) * Math.cos(phi) * Math.PI / 180
  return Cesium.Cartesian3.fromDegrees(doc.center.lon + point[0] / east, doc.center.lat + point[1] / north, altitude)
}
const corners = (item: ScenarioDocument['obstacles'][number]): LocalPoint[] => [
  [item.x - item.half_x, item.y - item.half_y], [item.x + item.half_x, item.y - item.half_y],
  [item.x + item.half_x, item.y + item.half_y], [item.x - item.half_x, item.y + item.half_y]]

function draw(map: Cesium.Viewer, props: Props) {
  const doc = props.document
  map.entities.removeAll()
  const addPoint = (target: ScenarioTarget, point: LocalPoint, title: string, tint: string) => {
    const selected = target.id === props.selected?.id && target.kind === props.selected?.kind
    map.entities.add({ id: pointId(target.kind, target.id), position: position(doc, point),
      properties: { editorTarget: target, labelEligible: true, labelPriority: selected ? 90 : 40 },
      point: { pixelSize: selected ? 15 : 10, color: color(tint), outlineWidth: 2, outlineColor: Cesium.Color.WHITE,
        disableDepthTestDistance: Number.POSITIVE_INFINITY },
      label: { text: title, font: '12px Microsoft YaHei', pixelOffset: new Cesium.Cartesian2(0, -23),
        verticalOrigin: Cesium.VerticalOrigin.BOTTOM, showBackground: true, backgroundColor: color('#0b1622'),
        disableDepthTestDistance: Number.POSITIVE_INFINITY } })
  }
  for (const station of doc.stations) addPoint({ kind: 'station', id: station.id }, [station.x, station.y], station.name, '#44c49b')
  for (const order of doc.orders) {
    if (props.replay && order.id !== (props.replay.orderId ?? doc.orders[0]?.id)) continue
    addPoint({ kind: 'pickup', id: order.id }, order.pickup, `${order.id} 取`, '#f2b863')
    addPoint({ kind: 'dropoff', id: order.id }, order.dropoff, `${order.id} 送`, '#65cde0')
  }
  for (const item of doc.obstacles) {
    const selected = props.selected?.kind === 'obstacle' && props.selected.id === item.id
    map.entities.add({ id: pointId('obstacle', item.id), properties: { editorTarget: { kind: 'obstacle', id: item.id } },
      polygon: { hierarchy: new Cesium.PolygonHierarchy(corners(item).map(p => position(doc, p))), height: 0,
        material: color(selected ? '#ef6b75' : '#ed945f').withAlpha(.4), outline: true, outlineColor: color('#efaf83') } })
    if (selected && props.editing) corners(item).forEach((point, index) => map.entities.add({
      id: pointId(`corner-${index}`, item.id), position: position(doc, point),
      properties: { editorTarget: { kind: 'obstacle', id: item.id, corner: index } },
      point: { pixelSize: 13, color: Cesium.Color.WHITE, outlineWidth: 2, outlineColor: color('#ef6b75'), disableDepthTestDistance: Number.POSITIVE_INFINITY } }))
  }
  if (props.replay) {
    const { result, time, orderId } = props.replay
    for (const job of result.plan.optimized.jobs) {
      if (job.id !== orderId && !(job.start <= time && time < job.return_at)) continue
      map.entities.add({ id: `replay-route:${job.id}`, polyline: { width: job.id === orderId ? 4 : 2,
        positions: job.timeline.map(p => Cesium.Cartesian3.fromDegrees(p.lon, p.lat, p.alt)), material: color('#65cde0') } })
    }
    const idleDroneIcon = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 20 20"><circle cx="10" cy="10" r="7" fill="#a99bff" stroke="white" stroke-width="2"/></svg>'
    )}`
    for (const drone of result.plan.drones) {
      const job = result.plan.optimized.jobs.find(j => j.drone_id === drone.id && j.start <= time && time < j.return_at)
      const point = job ? deliveryPosition(job.timeline, time) : drone.home
      map.entities.add({
        id: `replay-drone:${drone.id}`,
        position: Cesium.Cartesian3.fromDegrees(point.lon, point.lat, point.alt),
        // 正在执行配送任务：保持原来的圆点
        point: job ? {
          pixelSize: 13,
          color: color('#a99bff'),
          outlineWidth: 2,
          outlineColor: Cesium.Color.WHITE,
          disableDepthTestDistance: Number.POSITIVE_INFINITY
        } : undefined,
        // 停靠无人机：只偏移屏幕图标，不改变真实坐标
        billboard: !job ? {
          image: idleDroneIcon,
          width: 20,
          height: 20,
          pixelOffset: new Cesium.Cartesian2(22, 16),
          disableDepthTestDistance: Number.POSITIVE_INFINITY
        } : undefined
      })
    }
  }
}

function preview(map: Cesium.Viewer, doc: ScenarioDocument, target: ScenarioTarget) {
  if (target.kind !== 'obstacle') {
    const point = targetPosition(doc, target), entity = map.entities.getById(pointId(target.kind, target.id))
    if (point && entity) entity.position = new Cesium.ConstantPositionProperty(position(doc, point))
  } else {
    const item = doc.obstacles.find(entry => entry.id === target.id)
    if (!item) return
    const entity = map.entities.getById(pointId('obstacle', target.id))
    if (entity?.polygon) entity.polygon.hierarchy = new Cesium.ConstantProperty(new Cesium.PolygonHierarchy(corners(item).map(p => position(doc, p))))
    corners(item).forEach((point, index) => {
      const handle = map.entities.getById(pointId(`corner-${index}`, item.id))
      if (handle) handle.position = new Cesium.ConstantPositionProperty(position(doc, point))
    })
  }
}

export function ScenarioMap(props: Props) {
  const container = useRef<HTMLDivElement>(null), viewer = useRef<Cesium.Viewer | null>(null)
  const latest = useRef(props), dragging = useRef(false), center = useRef('')
  const cancelGesture = useRef<(() => void) | null>(null)
  useLayoutEffect(() => { latest.current = props }, [props])
  useEffect(() => {
    if (!container.current) return
    const map = createMapViewer(container.current, { baseLayer: false, useBrowserRecommendedResolution: false, animation: false, timeline: false,
      baseLayerPicker: false, geocoder: false, homeButton: false, sceneModePicker: false,
      navigationHelpButton: false, fullscreenButton: false, selectionIndicator: false, infoBox: false })
    if (!map) return
    viewer.current = map
    const removeBasemap = configureMap(map, import.meta.env.VITE_TIANDITU_TOKEN)
    map.scene.globe.baseColor = color('#0c1825')
    // Cesium applies its default camera during the first render; position the editor afterwards.
    const removeInitialCamera = map.scene.postRender.addEventListener(() => {
      const doc = latest.current.document
      if (geometryError(doc)) return
      map.camera.setView({ destination: Cesium.Cartesian3.fromDegrees(doc.center.lon, doc.center.lat, 16000),
        orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 } })
      removeInitialCamera()
    })
    const credits = map.container.querySelector('.cesium-credit-expand-link')
    if (credits) credits.textContent = '地图数据来源'
    const creditTitle = map.container.querySelector('.cesium-credit-lightbox-title')
    if (creditTitle) creditTitle.textContent = '地图数据来源'
    map.container.querySelector('.cesium-credit-lightbox-close')?.setAttribute('aria-label', '关闭地图数据来源')
    const removeLabels = installDeliveryMapLabels(map)
    const handler = new Cesium.ScreenSpaceEventHandler(map.scene.canvas)
    let gesture: { doc: ScenarioDocument; target: ScenarioTarget; start: LocalPoint; original: LocalPoint; corner?: number; camera: boolean;
      pointerId: number; moved: boolean; next: ScenarioDocument } | null = null
    let frame = 0, suppressClick = false
    const canvas = map.scene.canvas
    const pixel = (event: PointerEvent) => {
      const rect = canvas.getBoundingClientRect()
      return new Cesium.Cartesian2(event.clientX - rect.left, event.clientY - rect.top)
    }
    const ground = (pixel: Cesium.Cartesian2): LocalPoint | null => {
      if (geometryError(latest.current.document)) return null
      const ray = map.camera.getPickRay(pixel)
      const hit = (ray ? map.scene.globe.pick(ray, map.scene) : undefined) ?? map.camera.pickEllipsoid(pixel)
      if (!hit) return null
      const geo = Cesium.Cartographic.fromCartesian(hit)
      return deliveryLocalPoint(Cesium.Math.toDegrees(geo.longitude), Cesium.Math.toDegrees(geo.latitude), { ...latest.current.document.center, alt: 0 })
    }
    const picked = (pixel: Cesium.Cartesian2): (ScenarioTarget & { corner?: number }) | null => {
      const entity = map.scene.pick(pixel)?.id as Cesium.Entity | undefined
      return entity?.properties?.getValue(Cesium.JulianDate.now()).editorTarget ?? null
    }
    const finish = (cancel = false) => {
      if (!gesture) return
      const active = gesture; gesture = null; dragging.current = false
      cancelAnimationFrame(frame)
      if (canvas.hasPointerCapture(active.pointerId)) canvas.releasePointerCapture(active.pointerId)
      map.scene.screenSpaceCameraController.enableInputs = active.camera
      if (!cancel && active.moved) {
        const problem = geometryError(active.next)
        if (problem) latest.current.onError(problem)
        else latest.current.onChange(active.next)
      }
      draw(map, latest.current)
    }
    cancelGesture.current = () => finish(true)
    const startDrag = (event: PointerEvent) => {
      const current = latest.current
      if (event.button !== 0 || event.pointerType === 'touch' || !current.editing || current.placing) return
      const target = picked(pixel(event)), start = ground(pixel(event))
      if (!target || !start) return
      const original = targetPosition(current.document, target)
      if (!original) return
      // Consume the editor gesture before Cesium's camera aggregator sees it.
      event.preventDefault(); event.stopImmediatePropagation()
      canvas.setPointerCapture(event.pointerId)
      suppressClick = false
      const controller = map.scene.screenSpaceCameraController
      gesture = { doc: current.document, next: current.document, target, start, original, corner: target.corner,
        camera: controller.enableInputs, pointerId: event.pointerId, moved: false }
      dragging.current = true
      controller.enableInputs = false
      current.onSelect({ kind: target.kind, id: target.id })
    }
    const moveDrag = (event: PointerEvent) => {
      if (!gesture) return
      event.preventDefault(); event.stopImmediatePropagation()
      const point = ground(pixel(event))
      if (!point) return
      const active = gesture
      active.moved = active.moved || Math.hypot(point[0] - active.start[0], point[1] - active.start[1]) > 1
      if (!active.moved) return
      suppressClick = true
      active.next = active.corner === undefined ? moveTarget(active.doc, active.target,
        [active.original[0] + point[0] - active.start[0], active.original[1] + point[1] - active.start[1]])
        : resizeObstacle(active.doc, active.target.id, active.corner, point)
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => { if (gesture) preview(map, active.next, active.target) })
    }
    const releaseDrag = (event: PointerEvent) => {
      if (!gesture) return
      event.preventDefault(); event.stopImmediatePropagation(); finish()
    }
    handler.setInputAction((event: { position: Cesium.Cartesian2 }) => {
      const current = latest.current
      if (!current.editing) return
      if (suppressClick) { suppressClick = false; return }
      if (current.placing) {
        const point = ground(event.position)
        if (point) {
          const next = moveTarget(current.document, current.placing, point), problem = geometryError(next)
          if (problem) current.onError(problem)
          else { current.onChange(next); current.onPlaced() }
        }
      } else {
        const target = picked(event.position)
        if (target) current.onSelect({ kind: target.kind, id: target.id })
      }
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK)
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') { if (gesture) { event.preventDefault(); finish(true) }; latest.current.onPlaced() } }
    const blur = () => finish(true)
    const lost = () => finish(true)
    canvas.addEventListener('pointerdown', startDrag, true)
    window.addEventListener('pointermove', moveDrag, true); window.addEventListener('pointerup', releaseDrag, true)
    canvas.addEventListener('lostpointercapture', lost)
    window.addEventListener('keydown', escape); window.addEventListener('blur', blur)
    return () => {
      finish(true); handler.destroy(); removeLabels(); removeInitialCamera(); removeBasemap()
      canvas.removeEventListener('pointerdown', startDrag, true)
      window.removeEventListener('pointermove', moveDrag, true); window.removeEventListener('pointerup', releaseDrag, true)
      canvas.removeEventListener('lostpointercapture', lost)
      window.removeEventListener('keydown', escape); window.removeEventListener('blur', blur)
      cancelGesture.current = null; viewer.current = null; map.destroy()
    }
  }, [])
  useEffect(() => { if (!props.editing) cancelGesture.current?.() }, [props.editing])
  useEffect(() => {
    const map = viewer.current
    if (!map || dragging.current || geometryError(props.document)) return
    draw(map, props)
    const key = `${props.document.center.lon}:${props.document.center.lat}`
    if (center.current !== key) {
      center.current = key
      map.camera.setView({ destination: Cesium.Cartesian3.fromDegrees(props.document.center.lon, props.document.center.lat, 16000),
        orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 } })
    }
  }, [props])
  return <div className="wb-map" ref={container} aria-label={props.editing ? '配送场景拖拽编辑地图' : '配送方案仿真回放地图'} />
}
