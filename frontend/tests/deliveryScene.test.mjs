import assert from 'node:assert/strict'
import { test } from 'node:test'
import { Cartesian3, EntityCollection, JulianDate } from 'cesium'
import { createDeliveryScene } from '../src/services/deliveryScene.ts'

const now = JulianDate.now()
const pickup = { lon: 114, lat: 22, alt: 0 }
const dropoff = { lon: 114.1, lat: 22.1, alt: 100 }
const job = {
  id: 'A', drone_id: 'D', pickup, dropoff, start: 0, return_at: 20,
  timeline: [{ ...pickup, time: 0 }, { ...dropoff, time: 10 }, { ...pickup, time: 20 }],
}
const plan = {
  center: pickup, drones: [{ id: 'D', home: pickup }], stations: [{ id: 'S', ...pickup }],
  obstacles: [], optimized: { jobs: [job] }, baseline: { jobs: [] },
}

function setup() {
  const entities = new EntityCollection()
  const cities = [], fleet = []
  const scene = createDeliveryScene({ entities, camera: {
    flyTo(options) { cities.push(options) },
    flyToBoundingSphere(sphere) { fleet.push(sphere) },
  } })
  return { scene, cities, fleet, entities, get: id => entities.getById(id) }
}

test('地图标签在防重叠计算前隐藏，重复帧保留站点、取送点和航线', () => {
  const { scene, get, entities } = setup()
  scene.render(plan, plan.optimized, 0, 'A', null)
  const before = [...entities.values]
  assert.equal(before.length, 5)
  for (const entity of before) {
    if (entity.label) assert.equal(entity.label.show.getValue(now), false)
  }
  assert.equal(get('drone:D').properties.getValue(now).labelPriority, 90)
  scene.render(plan, plan.optimized, 5, 'A', null)
  for (const entity of before) assert.equal(get(entity.id), entity)
  scene.render(plan, plan.optimized, 6, null, null)
  assert.equal(get('取货点'), undefined)
  assert.equal(get('送达点'), undefined)
  assert.equal(get('drone:D').properties.getValue(now).labelPriority, 40)
})

test('快照在途任务从上报位置开始，到站后仍在送达点，不回取货点', () => {
  const { scene, get } = setup()
  const leg = { ...job, depart_at: 0, dispatch_snapshot: true, return_at: 10, timeline: job.timeline.slice(0, 2) }
  const snapshot = { dispatch_snapshot: true, drones: [{ id: 'D', position: dropoff }] }
  scene.render(plan, { jobs: [leg] }, 10, 'A', snapshot)
  assert.equal(get('取货点').label.text.getValue(now), '推演起点')
  assert.deepEqual(get('drone:D').position.getValue(now), Cartesian3.fromDegrees(dropoff.lon, dropoff.lat, dropoff.alt))
})

test('切换拼单子订单只切换交付点，不增加航线或残留标记', () => {
  const { scene, get, entities } = setup()
  const first = { ...dropoff, lon: 114.05 }
  const strategy = { jobs: [{ ...job, manifest: [{ id: 'A', dropoff: first }, { id: 'B', dropoff }] }] }
  scene.render(plan, strategy, 21, 'A', null)
  const flight = get('job:A')
  assert.equal(get('送达点').label.text.getValue(now), '第 1 站 · A')
  assert.equal(get('同趟站点').label.text.getValue(now), '第 2 站 · B')
  scene.render(plan, strategy, 21, 'B', null)
  assert.equal(get('送达点').label.text.getValue(now), '第 2 站 · B')
  assert.equal(get('同趟站点').label.text.getValue(now), '第 1 站 · A')
  assert.equal(get('job:A'), flight)
  assert.equal(flight.show, true)
  assert.equal(entities.values.filter(entity => entity.polyline).length, 1)
  scene.render(plan, strategy, 21, null, null)
  assert.equal(get('同趟站点'), undefined)
  assert.equal(flight.show, false)
})

test('优先用服务器坐标定位机队，航线受阻时保留充电状态并隐藏路径', () => {
  const { scene, get, fleet } = setup()
  const position = { lon: 114.2, lat: 22.2, alt: 50 }
  scene.render(plan, plan.optimized, 5, 'A', {
    blocked: true, drones: [{ id: 'D', position }],
    stations: [{ id: 'S', charging_count: 1, charging_slots: 2, waiting_count: 3, available_slots: 1 }],
  })
  scene.focusFleet()
  assert.equal(get('job:A').show, false)
  assert.equal(get('station:S').label.text.getValue(now), 'S\n充电 1/2 · 排队 3')
  assert.deepEqual(get('drone:D').position.getValue(now), Cartesian3.fromDegrees(114.2, 22.2, 50))
  assert.deepEqual(fleet[0].center, get('drone:D').position.getValue(now))
})

test('回放使用插值位置，切换策略保留视角，清空计划移除旧标记', () => {
  const { scene, cities, fleet, entities, get } = setup()
  scene.render(plan, plan.optimized, 5, 'A', null)
  scene.focusFleet()
  assert.ok(Cartesian3.distance(fleet[0].center, Cartesian3.fromDegrees(114.05, 22.05, 50)) < 0.001)
  scene.render(plan, plan.baseline, 5, 'A', null)
  assert.equal(get('job:A'), undefined)
  assert.equal(get('取货点'), undefined)
  assert.equal(cities.length, 1)
  scene.render({ ...plan, center: dropoff }, plan.optimized, 5, 'A', null)
  assert.equal(cities.length, 2)
  scene.render(null, undefined, 0, null, null)
  scene.focusFleet()
  assert.equal(fleet.length, 1)
  assert.equal(entities.values.length, 0)
})

test('已取消任务不能遮挡同一设备的替代任务，也不会重新显示航线', () => {
  const { scene, get } = setup()
  const jobs = [{ ...job, id: 'B' }, { ...job, cancelled_at: 2 }]
  scene.render(plan, { jobs }, 5, 'B', null)
  assert.equal(get('job:A').show, false)
  assert.equal(get('job:B').show, true)
  assert.equal(get('drone:D').properties.getValue(now).labelPriority, 90)
})
