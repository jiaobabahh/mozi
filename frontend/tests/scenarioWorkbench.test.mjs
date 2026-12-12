import assert from 'node:assert/strict'
import { test } from 'node:test'
import { MAX_DELIVERY_DRONES } from '../src/services/scenarioWorkbench.ts'
import { experimentCsv, geometryError, moveTarget, resizeObstacle, playbackState, scenarioSignature, normalizeReplayTime, shouldStopReplay } from '../src/services/scenarioWorkbench.ts'

const document = () => ({ format: 'delivery-scenario-v1', name: '实验', city_name: '深圳', center: { lon: 114, lat: 22 }, seed: 42,
  stations: [{ id: 'S1', name: '站点', x: -3500, y: 0 }],
  drones: [{ id: 'D1', station_id: 'S1', speed_mps: 14, capacity_kg: 3, battery_percent: 100 }],
  orders: [{ id: 'O1', pickup: [-3400, 100], dropoff: [-3200, 500], payload_kg: 1, deadline_minutes: 60 }],
  obstacles: [{ id: 'B1', x: 0, y: 0, half_x: 100, half_y: 400 }], parameters: {} })

test('moving an editor object preserves frozen inputs and changes the draft signature', () => {
  const original = document(), before = JSON.stringify(original)
  const moved = moveTarget(original, { kind: 'pickup', id: 'O1' }, [-3000, 1000])
  assert.equal(JSON.stringify(original), before)
  assert.deepEqual(moved.orders[0].pickup, [-3000, 1000])
  assert.notEqual(scenarioSignature(original), scenarioSignature(moved))
  assert.deepEqual(moveTarget(original, { kind: 'station', id: 'S1' }, [-2000, 500]).stations[0], { id: 'S1', name: '站点', x: -2000, y: 500 })
})
test('rectangle corner resizing anchors the opposite corner and validates independent extents', () => {
  const original = document(), resized = resizeObstacle(original, 'B1', 2, [500, 800])
  assert.deepEqual(resized.obstacles[0], { id: 'B1', x: 200, y: 200, half_x: 300, half_y: 600 })
  assert.equal(geometryError(resized), null)
  const tiny = resizeObstacle(original, 'B1', 2, [-99, -399])
  assert.match(geometryError(tiny), /半边长/)
  const outside = moveTarget(original, { kind: 'obstacle', id: 'B1' }, [9990, 0])
  assert.match(geometryError(outside), /边界/)
})
test('invalid numeric edits are rejected without sending them to the map', () => {
  const draft = document(); draft.stations[0].x = NaN
  assert.match(geometryError(draft), /站点/)
  draft.stations[0].x = 0; draft.center.lat = 0
  assert.match(geometryError(draft), /城市中心/)
})
test('playback distinguishes acceptance, delivery, return and return completion', () => {
  const job = { start: 10, pickup_at: 30, depart_at: 60, delivered_at: 150, return_at: 200 }
  assert.equal(playbackState(job, 0), '待执行')
  assert.equal(playbackState(job, 70), '配送中')
  assert.equal(playbackState(job, 130), '交付中')
  assert.equal(playbackState(job, 160), '已送达 · 返站中')
  assert.equal(playbackState(job, 200), '已送达 · 已返站')
})
test('CSV binds results to their scenario and preserves distinct rate denominators', () => {
  const item = { id: 'E1', scenario_id: 'S1', input_fingerprint: 'hash', result: { strategies: [{ strategy: 'shortest',
    metrics: { delivered: 1, rejected: 1, on_time_rate_all: .5, on_time_rate_accepted: 1, planned_distance_m: 2000, average_wait_seconds: 10, average_delivery_seconds: 80, p95_delivery_seconds: 80 },
    orders: [{ id: '=FORMULA', accepted: false, start_at: null, estimated_delivery_at: null, explanation: '无路,请调整', candidates: [] }] }] } }
  const csv = experimentCsv(item)
  assert.match(csv, /准时率_全部订单/); assert.match(csv, /准时率_已受理/)
  assert.match(csv, /"0.5","1"/); assert.match(csv, /"E1","S1","hash"/)
  assert.match(csv, /'=FORMULA/); assert.match(csv, /"无路,请调整"/)
})

test('three-strategy export preserves the actual tolerance and algorithm version', () => {
  const metrics = { delivered: 1, rejected: 0, on_time_rate_all: 1, on_time_rate_accepted: 1,
    planned_distance_m: 3100, average_wait_seconds: 0, average_delivery_seconds: 242, p95_delivery_seconds: 242 }
  const item = { id: 'E3', scenario_id: 'S1', input_fingerprint: 'fixed', result: {
    algorithm_version: 'delivery-scenario-runtime-v2', strategies: [
      { strategy: 'shortest', metrics, orders: [] }, { strategy: 'nearest', metrics, orders: [] },
      { strategy: 'distance_eta', distance_tolerance: .03, metrics, orders: [] }] } }
  const csv = experimentCsv(item)
  assert.match(csv, /距离容差内早送达/)
  assert.match(csv, /算法版本/)
  assert.match(csv, /"delivery-scenario-runtime-v2","0.03"/)
  assert.equal((csv.match(/"E3","S1","fixed"/g) ?? []).length, 3)
})

test('replay slider normalizes floating-point endpoint without finishing early', () => {
  const returnAt = 281.42857142857144
  const sliderValue = 281.428571428571

  const job = {
    start: 0,
    pickup_at: 20,
    depart_at: 40,
    delivered_at: 242.14,
    return_at: returnAt
  }

  // 复现第86步发现的真实问题
  assert.equal(
    playbackState(job, sliderValue),
    '已送达 · 返站中'
  )

  // 修复后的滑块值必须精确等于返站时间
  const normalized = normalizeReplayTime(
    sliderValue,
    returnAt
  )

  assert.equal(normalized, returnAt)

  assert.equal(
    playbackState(job, normalized),
    '已送达 · 已返站'
  )

  // 普通时间不能被错误地提前归一化
  assert.equal(normalizeReplayTime(255, returnAt), 255)
  assert.equal(normalizeReplayTime(280, returnAt), 280)
})

test('replay stops at the exact endpoint but not before', () => {
  const end = 281.42857142857144

  // 尚未到达终点，继续播放
  assert.equal(shouldStopReplay(true, 255, end), false)
  assert.equal(shouldStopReplay(true, 280, end), false)

  // 浮点数误差：不能提前停止
  assert.equal(
    shouldStopReplay(true, 281.428571428571, end),
    false
  )

  // 精确到达终点，应该停止
  assert.equal(shouldStopReplay(true, end, end), true)

  // 已暂停时，不需要再次停止
  assert.equal(shouldStopReplay(false, end, end), false)

  // 结合之前的终点归一化修复
  const normalized = normalizeReplayTime(
    281.428571428571,
    end
  )

  assert.equal(shouldStopReplay(true, normalized, end), true)
})

test('fleet editor geometry accepts 16 through 20 and rejects the 21st', () => {
  assert.equal(MAX_DELIVERY_DRONES, 20)
  const draft = document()
  for (const count of [16, 17, 18, 19, 20, 21]) {
    draft.drones = Array.from({ length: count }, (_, i) => ({ id: `D${i + 1}`, station_id: 'S1', speed_mps: 14, capacity_kg: 3, battery_percent: 100 }))
    if (count <= MAX_DELIVERY_DRONES) assert.equal(geometryError(draft), null)
    else assert.match(geometryError(draft), /20/)
  }
})

test('共享充电位显示和导出使用同一配置，查看旧场景不改变原始输入', () => {
  const legacy = document(), before = scenarioSignature(legacy)
  const csv = doc => experimentCsv({result:{document:doc,strategies:[]}})
  assert.match(csv(legacy), /"S1","站点","16"/)
  assert.equal(scenarioSignature(legacy), before)
  legacy.stations[0].charging_slots = 1
  assert.match(csv(legacy), /"S1","站点","1"/)
  assert.equal(geometryError(legacy),null)
  for (const bad of [0,17,1.5,null]) {
    legacy.stations[0].charging_slots = bad
    assert.match(geometryError(legacy),/充电位/)
  }
})
