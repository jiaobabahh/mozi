import assert from 'node:assert/strict'
import { test } from 'node:test'
import { dispatchDuration, faultTargets, repeatRoute, tripStatus } from '../src/services/continuousDispatch.ts'
import { isDeliverySnapshot } from '../src/services/deliveryRuntime.ts'

test('连续调度接受无剩余充电位的业务快照，拒绝损坏的轮次或时间', () => {
  const base = { id: 'C', state: 'READY', revision: 0, orders: [], drones: [], dispatch_mode: 'rolling',
    stations: [{ id: '基地', lon: 114, lat: 22, charging_slots: 0, charging_count: 0, waiting_count: 0, available_slots: 0 }] }
  const frame = { source: 'orders', rounds: 0, returned: 0, charging: 0, queued: 0, charge_seconds: 0, next_release_at: 0 }
  assert.equal(isDeliverySnapshot(base), false)
  assert.equal(isDeliverySnapshot({ ...base, continuous: frame }), true)
  assert.equal(isDeliverySnapshot({ ...base, continuous: { ...frame, source: 'sample', next_release_at: null } }), true)
  for (const invalid of [{ source: 'other' }, { rounds: 1.5 }, { returned: -1 }, { charging: '2' }, { queued: NaN },
    { next_release_at: -1 }, { charge_seconds: Infinity }]) {
    assert.equal(isDeliverySnapshot({ ...base, continuous: { ...frame, ...invalid } }), false)
  }
})

test('追加仿真单保留原始本地坐标、重量和相对时限，丢弃旧时刻、优先级和身份', () => {
  const event = { sequence: 4, order_id: '任务-01', request_id: 'opaque', pickup: [23.456, 12.789], dropoff: [320.123, -50.9],
    payload_kg: 0.56, submitted_at: 5, release_at: 12, deadline_at: 221, deadline_seconds: 235.5, priority: 2 }
  assert.deepEqual(repeatRoute(event), { pickup: event.pickup, dropoff: event.dropoff, payload_kg: 0.56, deadline_minutes: 235.5 / 60 })
  assert.equal(repeatRoute({ ...event, deadline_seconds: 20 }).deadline_minutes, 1)
})

test('协同调度区分趟次和单数，拒绝异常的里程、计数及开关', () => {
  const continuous = { source: 'sample', coordinated: true, rounds: 1, returned: 0, charging: 0, queued: 0,
    charge_seconds: 0, next_release_at: null }
  const coordination = { trips: 2, pooled_trips: 1, pooled_orders: 2, saved_m: 53.4, staggered_trips: 1,
    delay_seconds: 5, reassigned: 0, manual: 0, flown_m: 74.8, empty_m: 51, energy_pct: 125, utilization_pct: 39.4 }
  const run = { id: 'C', state: 'RUNNING', revision: 1, orders: [], drones: [], continuous, coordination }
  assert.equal(isDeliverySnapshot(run), true)
  assert.equal(isDeliverySnapshot({ ...run, continuous: { ...continuous, coordinated: 'yes' } }), false)
  for (const changes of [{ pooled_orders: 0.3 }, { delay_seconds: -3 }, { empty_m: NaN }, { energy_pct: undefined }]) {
    assert.equal(isDeliverySnapshot({ ...run, coordination: { ...coordination, ...changes } }), false)
  }
})

test('拼单中的第二单仍对应同一趟，错峰和逐站倒计时不重复计算', () => {
  const job = { id: 'A', drone_id: 'D', start: 35, delivered_at: 90, return_at: 110, separation_seconds: 5,
    charge_start: 10, charge_seconds: 20, manifest: [{ id: 'A', delivered_at: 60 }, { id: 'B', delivered_at: 90 }] }
  const drone = { id: 'D', order_id: 'B' }
  const run = { state: 'PAUSED', continuous: { coordinated: true }, drones: [drone], time: 65, plan: { optimized: { jobs: [job] } } }
  assert.deepEqual(faultTargets(run), [drone])
  assert.deepEqual(faultTargets({ ...run, time: 110 }), [])
  assert.deepEqual(faultTargets({ ...run, faults: [{ status: 'PENDING', drone_id: 'D' }] }), [])
  assert.deepEqual(faultTargets({ ...run, drones: [{ ...drone, faulted: true }] }), [])
  const phase = t => tripStatus(drone, [job], t, false)
  assert.equal(phase(25).next, '10 秒后起飞')
  assert.equal(phase(31).next, '4 秒后错峰起飞')
  assert.deepEqual(phase(50), { caption: '第 1 趟 · 拼单 2 单', next: '10 秒后送达 A' })
  assert.equal(phase(60).next, '30 秒后送达 B')
  assert.equal(phase(90).next, '20 秒后返站')
  assert.equal(tripStatus({ id: 'D', order_id: null }, [job], 110, true).caption, '完成 1 趟')
})

test('按当前关联任务显示第二趟，送达与返站分开，停机不继续倒计时', () => {
  const jobs = [
    { id: 'A', drone_id: 'D', round: 1, delivered_at: 50, return_at: 65 },
    { id: 'F', drone_id: 'other', round: 1, delivered_at: 25, return_at: 50 },
    { id: 'B', drone_id: 'D', round: 2, charge_start: 125, charge_seconds: 120, start: 245,
      delivered_at: 326, return_at: 390 },
  ]
  const current = (time, stopped = false) => tripStatus({ id: 'D', order_id: 'B' }, jobs, time, stopped)
  assert.deepEqual(current(65), { caption: '第 2 趟 · B', next: '1 分 0 秒后开始充电' })
  assert.equal(current(125).next, '2 分 0 秒后起飞')
  assert.equal(current(245).next, '1 分 21 秒后送达')
  assert.equal(current(326).next, '1 分 4 秒后返站')
  assert.equal(current(350, true).next, '已停止')
  assert.deepEqual(tripStatus({ id: 'D', order_id: null }, jobs, 390, true), { caption: '完成 2 趟', next: '' })
  assert.equal(dispatchDuration(0.01), '1 秒')
})
