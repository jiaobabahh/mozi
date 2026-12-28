import assert from 'node:assert/strict'
import { test } from 'node:test'
import { deliveryLocalPoint, isDeliveryHistory, isDeliverySnapshot, deliveryRunStateLabel, shouldPollDelivery } from '../src/services/deliveryRuntime.ts'
import { canDispatchDeliveryOrder, deliveryOrderStatusLabel } from '../src/services/deliveryRuntime.ts'

test('快照标志只接受布尔值，冻结任务即使在运行也不可加单', () => {
  const base = { id: 'one', state: 'RUNNING', blocked: false, revision: 1, orders: [], drones: [] }
  assert.equal(isDeliverySnapshot({ ...base, dispatch_snapshot: 'false' }), false)
  assert.equal(isDeliverySnapshot({ ...base, dispatch_snapshot: true }), true)
  assert.equal(canDispatchDeliveryOrder({ ...base, dispatch_snapshot: true }), false)
  assert.equal(canDispatchDeliveryOrder(base), true)
})

test('fault snapshots accept legacy absence and validate deterministic fault identities and targets', () => {
  const base = { id: 'one', state: 'RUNNING', revision: 1, orders: [], drones: [] }
  const fault = { id: 'fault-1', kind: 'DRONE_FAILURE', at: 10, order_id: 'order-1', drone_id: null, status: 'PENDING' }
  assert.equal(isDeliverySnapshot(base), true)
  for (const status of ['PENDING', 'TRIGGERED', 'SKIPPED']) {
    assert.equal(isDeliverySnapshot({ ...base, faults: [{ ...fault, status }] }), true)
  }
  assert.equal(isDeliverySnapshot({ ...base, faults: [{ ...fault, kind: 'ROUTE_UNREACHABLE', drone_id: 'drone', order_id: null }] }), true)
  for (const invalid of [{ ...fault, id: '' }, { ...fault, kind: 'UNKNOWN' }, { ...fault, at: NaN },
    { ...fault, at: -1 }, { ...fault, status: 'DONE' }, { ...fault, drone_id: 'both' }, { ...fault, order_id: null }]) {
    assert.equal(isDeliverySnapshot({ ...base, faults: [invalid] }), false)
  }
  assert.equal(isDeliverySnapshot({ ...base, faults: null }), false)
})

test('late deliveries remain delivered while overdue in-progress orders and failures are distinct', () => {
  assert.equal(deliveryOrderStatusLabel({ state: '已送达', late_delivered: true }), '已送达 · 迟到送达')
  assert.equal(deliveryOrderStatusLabel({ state: '配送中', overdue: true }), '配送中 · 已超时')
  assert.equal(deliveryOrderStatusLabel({ state: '已失败', late_delivered: true, overdue: true }), '已失败')
  assert.equal(deliveryOrderStatusLabel({ state: '已送达' }), '已送达')
})

test('city map picking uses latitude-dependent WGS84 scales and preserves east/north signs', () => {
  const south = { lon: 114, lat: 22, alt: 0 }
  const north = { lon: 116, lat: 40, alt: 0 }
  assert.deepEqual(deliveryLocalPoint(114, 22, south), [0, 0])
  const a = deliveryLocalPoint(114.01, 22.01, south)
  const b = deliveryLocalPoint(116.01, 40.01, north)
  assert.ok(a[0] > b[0])
  assert.ok(a[1] > 1100 && a[1] < 1120)
  assert.ok(deliveryLocalPoint(113.99, 21.99, south).every(value => value < 0))
})

test('delivery history rejects invalid responses before enabling run selection', () => {
  const entry = { id: 'run-1', city_name: '深圳', state: 'PAUSED', time: 12,
    order_count: 2, delivered: 0, saved_at: '2026-10-17T00:00:00Z' }
  assert.equal(isDeliveryHistory({ runs: [entry] }), true)
  assert.equal(isDeliveryHistory({ runs: [] }), true)
  for (const value of [null, [], { runs: {} }, { runs: [null] }, { runs: [{ ...entry, state: 'FLYING' }] },
    { runs: [{ ...entry, id: 123 }] }, { runs: [{ ...entry, saved_at: null }] }]) {
    assert.equal(isDeliveryHistory(value), false)
  }
})

test('terminal labels distinguish natural completion, manual stop and legacy history', () => {
  assert.equal(deliveryRunStateLabel({ state: 'STOPPED', end_reason: 'COMPLETED' }), '自然结束')
  assert.equal(deliveryRunStateLabel({ state: 'STOPPED', end_reason: 'MANUAL' }), '手动结束')
  assert.equal(deliveryRunStateLabel({ state: 'STOPPED' }), '已结束')
  assert.equal(deliveryRunStateLabel({ state: 'PAUSED', end_reason: null }), '已暂停')
})

test('polling continues for pending and paused runs but stops for every terminal reason', () => {
  assert.equal(shouldPollDelivery(null), true)
  for (const state of ['READY', 'RUNNING', 'PAUSED']) assert.equal(shouldPollDelivery({ state }), true)
  for (const end_reason of [undefined, null, 'MANUAL', 'COMPLETED']) {
    assert.equal(shouldPollDelivery({ state: 'STOPPED', end_reason }), false)
  }
})

test('snapshot and history validators accept old records and validate optional end reasons', () => {
  const snapshot = { id: 'one', state: 'STOPPED', revision: 1, orders: [], drones: [] }
  const history = { id: 'one', city_name: '深圳', state: 'STOPPED', time: 20, order_count: 1,
    delivered: 0, saved_at: '2026-10-24T00:00:00Z' }
  for (const end of [{}, { end_reason: null }, { end_reason: 'MANUAL' }, { end_reason: 'COMPLETED' }]) {
    assert.equal(isDeliverySnapshot({ ...snapshot, ...end }), true)
    assert.equal(isDeliveryHistory({ runs: [{ ...history, ...end }] }), true)
  }
  for (const end_reason of [42, 'SUCCEEDED', {}]) {
    assert.equal(isDeliverySnapshot({ ...snapshot, end_reason }), false)
    assert.equal(isDeliveryHistory({ runs: [{ ...history, end_reason }] }), false)
  }
})

test('进入指定实验运行、主动选择城市和恢复上次会话互相独立', async () => {
  const { deliveryStart } = await import('../src/services/deliveryCities.ts')
  const city = { id: 'beijing', name: '北京', lon: 116.4, lat: 39.9 }
  assert.deepEqual(deliveryStart({ kind: 'city', city }, 'old'), { city, runId: null })
  assert.deepEqual(deliveryStart({ kind: 'run', id: 'new-shenzhen' }, 'old'), { runId: 'new-shenzhen' })
  assert.deepEqual(deliveryStart({ kind: 'resume' }, 'latest'), { runId: 'latest' })
})
