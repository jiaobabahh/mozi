import * as Cesium from 'cesium'
import { onPlatform } from './platformTransport'
import { labelPresentation, selectMapLabels, wrapLabelText, type MapLabelKind, type MapLabelCandidate, type LabelRect } from './mapLabelLayout'

interface LabelContext { focusUavId: string | null; focusedSectorId: string | null }
const HUD_SELECTORS = '.map-toolbar > *, .expert-mobile-tabs, .floating-panel, .expert-mobile-ground, .product-tour, .scenario-dock, .telemetry-recovery, .map-notice, .map-basemap-status, .expert-controls:popover-open, .cesium-widget-credits'
const SECTOR_NAMES: Record<string, string> = { 'SECTOR-WEST': '南山空域', 'SECTOR-CENTRAL': '福田空域', 'SECTOR-EAST': '盐田空域', 'CORRIDOR-TRUNK': '跨区走廊' }

function kindOf(entity: Cesium.Entity): MapLabelKind | null {
  if (entity.id.startsWith('UAV-')) return 'uav'
  if (entity.id.startsWith('UGV-')) return 'ugv'
  if (entity.id.startsWith('CONFLICT_LINK_')) return 'conflict'
  if (entity.id.startsWith('NO_FLY_ZONE_LABEL_')) return 'obstacle'
  if (entity.id.startsWith('WIND_HAZARD_')) return 'wind'
  if (entity.id.startsWith('AIRSPACE_BEACON_')) return 'sector'
  if (entity.id.startsWith('VERTIPORT_')) return 'site'
  if (entity.id.startsWith('MISSION_WAYPOINT_')) return 'waypoint'
  return null
}

/** One 120ms pre-render pass owns label text/visibility, without React state. */
export function installMapLabelLayout(viewer: Cesium.Viewer, context: () => LabelContext) {
  const sources = new WeakMap<Cesium.LabelGraphics, { text: Cesium.Property | undefined }>()
  const canvas = document.createElement('canvas')
  const measure = canvas.getContext('2d')
  const widths = new Map<string, number>()
  // Existing conflict entities are rebuilt on telemetry updates. Preserve an
  // unchanged entity's last layout until the next throttled pass to avoid blinking.
  const previousLayout = new Map<string, { name: string | undefined; show: boolean; text: string }>()
  const managed = new Map<string, { entity: Cesium.Entity; label: Cesium.LabelGraphics; show: Cesium.ConstantProperty; text: Cesium.ConstantProperty; source: Cesium.Property | undefined }>()
  let lastUpdate = -Infinity

  const register = (entity: Cesium.Entity) => {
    const label = entity.label
    const kind = kindOf(entity)
    if (!label || !kind) return
    if (!sources.has(label)) sources.set(label, { text: label.text })
    const previous = previousLayout.get(entity.id)
    const reusable = previous?.name === entity.name ? previous : undefined
    const show = new Cesium.ConstantProperty(reusable?.show ?? false), text = new Cesium.ConstantProperty(reusable?.text ?? '')
    managed.set(entity.id, { entity, label, show, text, source: sources.get(label)?.text })
    label.show = show
    label.text = text
    label.showBackground = new Cesium.ConstantProperty(true)
    label.backgroundColor = new Cesium.ConstantProperty(Cesium.Color.fromCssColorString('#07121b').withAlpha(.85))
    label.backgroundPadding = new Cesium.ConstantProperty(new Cesium.Cartesian2(5, 3))
    if (onPlatform() && (kind === 'obstacle' || kind === 'sector')) {
      const ink = kind === 'obstacle' ? '#ffb6bb' : '#cdf4ff'
      label.fillColor = new Cesium.ConstantProperty(Cesium.Color.fromCssColorString(ink))
      label.font = new Cesium.ConstantProperty('13px Microsoft YaHei, sans-serif')
      label.style = new Cesium.ConstantProperty(Cesium.LabelStyle.FILL)
    }
    label.distanceDisplayCondition = new Cesium.ConstantProperty(new Cesium.DistanceDisplayCondition(0, Number.POSITIVE_INFINITY))
  }
  viewer.entities.values.forEach(register)
  const removeCollectionListener = viewer.entities.collectionChanged.addEventListener((_collection, added, removed) => {
    for (const entity of removed) managed.delete(entity.id)
    added.forEach(register)
  })

  const removeRenderListener = viewer.scene.preRender.addEventListener(() => {
    const now = performance.now()
    if (now - lastUpdate < 120) return
    lastUpdate = now
    const time = viewer.clock.currentTime
    const height = viewer.camera.positionCartographic.height
    const { focusUavId, focusedSectorId } = context()
    const focusedPosition = focusUavId ? viewer.entities.getById(focusUavId)?.position?.getValue(time) : undefined
    const canvasRect = viewer.canvas.getBoundingClientRect()
    const root = viewer.container.closest('.command-center') ?? viewer.container.parentElement
    const blockers: LabelRect[] = []
    for (const element of root?.querySelectorAll<HTMLElement>(HUD_SELECTORS) ?? []) {
      const r = element.getBoundingClientRect()
      if (r.width <= 0 || r.height <= 0 || getComputedStyle(element).visibility === 'hidden') continue
      blockers.push({ left: r.left - canvasRect.left, top: r.top - canvasRect.top, right: r.right - canvasRect.left, bottom: r.bottom - canvasRect.top })
    }
    const occluder = new Cesium.EllipsoidalOccluder(viewer.scene.globe.ellipsoid, viewer.camera.positionWC)
    const candidates: MapLabelCandidate[] = []
    for (const [id, entry] of managed) {
      const { entity, label, source } = entry
      const kind = kindOf(entity)!
      const world = entity.position?.getValue(time)
      if (!world || !entity.isShowing || !entity.isAvailable(time) || !occluder.isPointVisible(world)) continue
      const anchor = Cesium.SceneTransforms.worldToWindowCoordinates(viewer.scene, world)
      if (!anchor) continue
      const fullText = String(source?.getValue(time) ?? '')
      const critical = kind === 'conflict' && fullText.startsWith('紧急')
      const sectorId = kind === 'sector' ? id.replace('AIRSPACE_BEACON_', '') : null
      const shortText = kind === 'uav' || kind === 'ugv' ? id : kind === 'sector'
        ? SECTOR_NAMES[sectorId!] ?? fullText.split('\n')[0]
        : kind === 'conflict' ? (critical ? '紧急避让' : '交通警告')
          : fullText.split('\n')[0].replace('微气象风场', '风场')
      const related = Boolean(focusUavId && (sectorId === focusedSectorId ||
        kind === 'waypoint' || focusedPosition && ['obstacle', 'wind', 'site'].includes(kind) && Cesium.Cartesian3.distance(focusedPosition, world) < 5000))
      const presentation = labelPresentation({ kind, height, fullText, shortText, critical, focused: id === focusUavId, related })
      if (!presentation.visible || !presentation.text) continue
      const font = label.font?.getValue(time) ?? '11px sans-serif'
      const fontSize = Number.parseFloat(font) || 11
      const scale = label.scale?.getValue(time) ?? 1
      const outline = label.outlineWidth?.getValue(time) ?? 0
      if (measure) measure.font = font
      const measureLine = (line: string) => {
        const key = `${font}|${line}`
        if (!widths.has(key)) widths.set(key, measure?.measureText(line).width ?? line.length * fontSize)
        return widths.get(key)!
      }
      const text = wrapLabelText(presentation.text, Math.max(1, (Math.min(360, canvasRect.width - 8) / scale) - outline * 2 - 12), measureLine)
      entry.text.setValue(text)
      const lines = text.split('\n')
      const textWidth = Math.max(...lines.map(measureLine))
      if (widths.size > 256) widths.clear()
      const width = (textWidth + outline * 2 + 12) * scale
      const boxHeight = (lines.length * Math.ceil(fontSize * 1.4) + outline * 2 + 10) * scale
      const offset = label.pixelOffset?.getValue(time) ?? Cesium.Cartesian2.ZERO
      const x = anchor.x + offset.x, y = anchor.y + offset.y
      const horizontal = label.horizontalOrigin?.getValue(time) ?? Cesium.HorizontalOrigin.CENTER
      const vertical = label.verticalOrigin?.getValue(time) ?? Cesium.VerticalOrigin.CENTER
      const left = horizontal === Cesium.HorizontalOrigin.LEFT ? x : horizontal === Cesium.HorizontalOrigin.RIGHT ? x - width : x - width / 2
      const top = vertical === Cesium.VerticalOrigin.TOP ? y : vertical === Cesium.VerticalOrigin.BOTTOM || vertical === Cesium.VerticalOrigin.BASELINE ? y - boxHeight : y - boxHeight / 2
      candidates.push({ id, priority: presentation.priority, rect: { left, top, right: left + width, bottom: top + boxHeight } })
    }
    const selected = selectMapLabels(candidates, { left: 4, top: 4, right: canvasRect.width - 4, bottom: canvasRect.height - 4 }, blockers)
    for (const [id, entry] of managed) {
      entry.show.setValue(selected.has(id))
      previousLayout.set(id, { name: entry.entity.name, show: selected.has(id), text: entry.text.getValue() })
    }
    for (const id of previousLayout.keys()) if (!managed.has(id)) previousLayout.delete(id)
  })

  return () => { removeRenderListener(); removeCollectionListener(); managed.clear(); previousLayout.clear(); widths.clear() }
}
