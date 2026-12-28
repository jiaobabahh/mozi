import * as Cesium from 'cesium'
import { deliveryPosition, jobHasOrder, type DeliveryJob, type DeliveryPlan, type DeliveryPoint, type DeliveryStrategy } from './deliveryPlayback.ts'
import type { DeliveryRunSnapshot } from './deliveryRuntime.ts'

const colors = ['#67d9f4', '#f9be65', '#a99bff', '#5ee7b0'].map(value => Cesium.Color.fromCssColorString(value))
const cartesian = (point: DeliveryPoint) => Cesium.Cartesian3.fromDegrees(point.lon, point.lat, point.alt)
const down = { heading: 0, pitch: -Math.PI / 2, roll: 0 }
const alwaysVisible = Number.POSITIVE_INFINITY

function label(text: string | Cesium.ConstantProperty, offset: number, size = 13) {
  return {
    // Layout runs at a lower rate than the simulation. Never flash an unplaced label.
    show: false, text, font: `${size}px Microsoft YaHei`, verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
    pixelOffset: new Cesium.Cartesian2(0, -offset), showBackground: true,
    backgroundColor: Cesium.Color.fromCssColorString('#0b1622'), disableDepthTestDistance: alwaysVisible,
  }
}

function addStations(entities: Cesium.EntityCollection, plan: DeliveryPlan) {
  const available = Cesium.Color.fromCssColorString('#5ddbb0')
  const full = Cesium.Color.fromCssColorString('#fb7185')
  const waiting = Cesium.Color.fromCssColorString('#ffb454')
  const stations = new Map(plan.stations.map(station => {
    const text = new Cesium.ConstantProperty(station.id)
    const outlineColor = new Cesium.ConstantProperty(available)
    entities.add({
      id: `station:${station.id}`, position: cartesian(station), properties: { labelEligible: true, labelPriority: 30 },
      point: { pixelSize: 14, color: Cesium.Color.WHITE, outlineWidth: 3, outlineColor, disableDepthTestDistance: alwaysVisible },
      label: label(text, 25),
    })
    return [station.id, { text, outlineColor }]
  }))
  return (frame: DeliveryRunSnapshot | null) => {
    for (const station of frame?.stations ?? []) {
      const marker = stations.get(station.id)
      if (!marker) continue
      const charge = station.charging_slots ? `充电 ${station.charging_count}/${station.charging_slots}` : '无可用充电位'
      marker.text.setValue(`${station.id}\n${charge} · 排队 ${station.waiting_count}`)
      marker.outlineColor.setValue(station.waiting_count > 0 ? waiting : station.available_slots === 0 ? full : available)
    }
  }
}

function addPlan(entities: Cesium.EntityCollection, plan: DeliveryPlan, strategy: DeliveryStrategy) {
  const updateStations = addStations(entities, plan)
  for (const obstacle of plan.obstacles) {
    entities.add({ id: `obstacle:${obstacle.id}`, polygon: {
      hierarchy: new Cesium.PolygonHierarchy(obstacle.corners.map(cartesian)), height: 0, extrudedHeight: obstacle.height_m,
      material: Cesium.Color.fromCssColorString('#f28c5a').withAlpha(.35), outline: true,
    } })
  }
  const drones = plan.drones.map((drone, i) => {
    const color = colors[i % colors.length]
    const position = new Cesium.ConstantPositionProperty(cartesian(drone.home))
    const labelEligible = new Cesium.ConstantProperty(false)
    const labelPriority = new Cesium.ConstantProperty(40)
    entities.add({
      id: `drone:${drone.id}`, position, properties: { labelEligible, labelPriority },
      point: { pixelSize: 11, color, outlineWidth: 2, outlineColor: Cesium.Color.WHITE, disableDepthTestDistance: alwaysVisible },
      label: label(drone.id, 22, 12),
    })
    return { drone, color, position, labelEligible, labelPriority }
  })
  const paths = strategy.jobs.map(job => {
    const color = drones.find(item => item.drone.id === job.drone_id)?.color ?? colors[0]
    const entity = entities.add({ id: `job:${job.id}`, polyline: {
      positions: job.timeline.map(cartesian), width: 3, material: color.withAlpha(.8),
    } })
    return { job, entity }
  })
  let focused: DeliveryJob | undefined
  let member: string | null = null

  function select(selected: string | null) {
    const job = strategy.jobs.find(job => jobHasOrder(job, selected))
    if (job === focused && member === selected) return
    focused = job
    member = selected
    entities.removeById('取货点')
    entities.removeById('送达点')
    entities.removeById('同趟站点')
    if (!job) return
    const marker = (id: string, point: DeliveryPoint, color: Cesium.Color, text: string, priority = 80) => {
      entities.add({
        id, position: cartesian(point), properties: { labelEligible: true, labelPriority: priority },
        point: { pixelSize: 10, color, disableDepthTestDistance: alwaysVisible }, label: label(text, 20),
      })
    }
    marker('取货点', job.pickup, Cesium.Color.YELLOW, job.loaded || job.dispatch_snapshot && job.depart_at === 0 ? '推演起点' : '取货点')
    if (!job.manifest) return marker('送达点', job.dropoff, Cesium.Color.LIME, '送达点')
    const selectedPoint = job.manifest.find(stop => stop.id === selected)?.dropoff
    job.manifest.forEach((stop, index) => {
      const caption = '第 ' + (index + 1) + ' 站 · ' + stop.id
      if (stop.id === selected) marker('送达点', stop.dropoff, Cesium.Color.LIME, caption, 85)
      else if (stop.dropoff.lon !== selectedPoint?.lon || stop.dropoff.lat !== selectedPoint.lat) {
        marker('同趟站点', stop.dropoff, Cesium.Color.CYAN, caption, 70)
      }
    })
  }

  function update(time: number, selected: string | null, frame: DeliveryRunSnapshot | null) {
    updateStations(frame)
    select(selected)
    const flying = new Map<string, DeliveryJob>()
    for (const { job, entity } of paths) {
      const active = job.start <= time && time < job.return_at && job.cancelled_at === undefined
      if (active) flying.set(job.drone_id, job)
      entity.show = !frame?.blocked && job.cancelled_at === undefined && (job === focused || active)
    }
    const reported = new Map(frame?.drones.map(drone => [drone.id, drone.position]))
    return drones.map(({ drone, position, labelEligible, labelPriority }) => {
      const job = flying.get(drone.id)
      const point = reported.get(drone.id) ?? (job ? deliveryPosition(job.timeline, time) : drone.home)
      const location = cartesian(point)
      position.setValue(location)
      labelEligible.setValue(Boolean(job && (job === focused || time > job.start + 1)))
      labelPriority.setValue(job && job === focused ? 90 : 40)
      return location
    })
  }
  return { plan, strategy, update }
}

/** The delivery page owns its viewer. Only a new plan or strategy replaces its geometry. */
export function createDeliveryScene(viewer: Pick<Cesium.Viewer, 'entities' | 'camera'>) {
  let current: ReturnType<typeof addPlan> | undefined
  let locations: Cesium.Cartesian3[] = []

  function focusCity(duration = .6) {
    if (!current) return
    const { lon, lat } = current.plan.center
    viewer.camera.flyTo({ destination: Cesium.Cartesian3.fromDegrees(lon, lat, 16000), orientation: down, duration })
  }

  function focusFleet() {
    if (!locations.length) return
    const sphere = Cesium.BoundingSphere.fromPoints(locations)
    viewer.camera.flyToBoundingSphere(sphere, {
      duration: .6, offset: new Cesium.HeadingPitchRange(0, down.pitch, Math.max(4000, sphere.radius * 3)),
    })
  }

  function render(plan: DeliveryPlan | null, strategy: DeliveryStrategy | undefined, time: number,
    selected: string | null, frame: DeliveryRunSnapshot | null) {
    if (current?.plan !== plan || current?.strategy !== strategy) {
      const previous = current?.plan.center
      viewer.entities.removeAll()
      current = plan && strategy ? addPlan(viewer.entities, plan, strategy) : undefined
      if (plan && (previous?.lon !== plan.center.lon || previous.lat !== plan.center.lat)) focusCity(.8)
    }
    locations = current?.update(time, selected, frame) ?? []
  }

  return { render, focusCity, focusFleet }
}
