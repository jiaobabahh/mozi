import * as Cesium from 'cesium'
import { selectMapLabels, type LabelRect, type MapLabelCandidate } from './mapLabelLayout'

/** Reuse the existing six-pixel collision filter without updating React. */
export function installDeliveryMapLabels(viewer: Cesium.Viewer) {
  const measure = document.createElement('canvas').getContext('2d')
  const visibility = new WeakMap<Cesium.LabelGraphics, Cesium.ConstantProperty>()
  let last = -Infinity
  const update = () => {
    const now = performance.now()
    if (now - last < 120) return
    last = now
    const canvas = viewer.scene.canvas.getBoundingClientRect(), time = viewer.clock.currentTime
    const labels: MapLabelCandidate[] = []
    const blockers: LabelRect[] = []
    for (const element of document.querySelectorAll('.delivery-map-tools, .delivery-map-pick, .delivery-map-key, .delivery-map .cesium-widget-credits')) {
      const r = element.getBoundingClientRect()
      if (r.width && r.height) blockers.push({ left: r.left - canvas.left, right: r.right - canvas.left, top: r.top - canvas.top, bottom: r.bottom - canvas.top })
    }
    const entities = viewer.entities.values.filter(entity => entity.label)
    for (const entity of entities) {
      const label = entity.label!
      let show = visibility.get(label)
      if (!show) { show = new Cesium.ConstantProperty(false); visibility.set(label, show); label.show = show }
      if (!entity.properties?.labelEligible?.getValue(time)) continue
      const position = entity.position?.getValue(time)
      if (!position) continue
      const point = Cesium.SceneTransforms.worldToWindowCoordinates(viewer.scene, position)
      if (!point) continue
      const value = String(label.text?.getValue(time) ?? '')
      if (measure) measure.font = String(label.font?.getValue(time) ?? '12px sans-serif')
      const lines = value.split('\n')
      const width = Math.max(...lines.map(line => measure?.measureText(line).width ?? line.length * 13)) + 16
      const height = 24 + (lines.length - 1) * 18
      const offset = label.pixelOffset?.getValue(time) ?? Cesium.Cartesian2.ZERO
      labels.push({ id: entity.id, priority: entity.properties?.labelPriority?.getValue(time) ?? 20,
        rect: { left: point.x + offset.x - width / 2, right: point.x + offset.x + width / 2,
          top: point.y + offset.y - height, bottom: point.y + offset.y + 2 } })
    }
    const visible = selectMapLabels(labels, { left: 4, top: 4, right: canvas.width - 4, bottom: canvas.height - 4 }, blockers, 6)
    for (const entity of entities) visibility.get(entity.label!)?.setValue(visible.has(entity.id))
  }
  return viewer.scene.preRender.addEventListener(update)
}
