import assert from 'node:assert/strict'
import { test } from 'node:test'
import { deliveryFleetSummary, canDispatchDeliveryOrder } from '../src/services/deliveryRuntime.ts'

test('fleet overview partitions active, returning, reserved, idle and faulted aircraft', () => {
  const drones = ['配送中', '返站中', '充电中', '待执行', '站内待命', '模拟应急下降中', '旧版本未知状态'].map((phase, i) =>
    ({ id: `D${i}`, phase, order_id: i === 4 ? null : `O${i}`, faulted: i === 5 }))
  const s = deliveryFleetSummary({ state: 'RUNNING', time: 10, drones, orders: [], pending_order_count: 2 })
  assert.deepEqual(s, { active: 2, returning: 1, reserved: 2, idle: 1, unavailable: 1, unknown: 1,
    waitingOrders: 0, executingOrders: 0, unassignedOrders: 0, pendingReleases: 2 })
})

test('assigned waiting orders differ from unassigned, delivered, failed and rejected orders', () => {
  const make = (id, changes) => ({ id, accepted: true, state: '待执行', drone_id: 'D1', start_at: 20, ...changes })
  const orders = [make('wait'), make('flight', { state: '前往取货', start_at: 0 }),
    make('delivered', { state: '已送达' }), make('failed', { outcome: 'FAILED' }),
    make('rejected', { accepted: false }), make('unassigned', { drone_id: undefined, start_at: null })]
  const s = deliveryFleetSummary({ state: 'RUNNING', time: 10, drones: [], orders })
  assert.equal(s.waitingOrders, 1)
  assert.equal(s.executingOrders, 1)
  assert.equal(s.unassignedOrders, 1)
})

test('paused snapshots preserve physical phase counts but cannot dispatch new orders', () => {
  for (const state of ['READY', 'RUNNING', 'PAUSED', 'STOPPED']) {
    assert.equal(canDispatchDeliveryOrder({ state, blocked: false }), ['READY', 'RUNNING'].includes(state))
    assert.equal(canDispatchDeliveryOrder({ state, blocked: true }), false)
  }
  const snapshot = { state: 'RUNNING', time: 15, drones: [{ id: 'D1', phase: '返站中', order_id: 'O1' }], orders: [] }
  assert.deepEqual(deliveryFleetSummary({ ...snapshot, state: 'PAUSED' }), deliveryFleetSummary(snapshot))
})

test('ready aircraft reservations and unknown legacy phases are not reported as idle', () => {
  const s = deliveryFleetSummary({ state: 'READY', time: 0, drones: [
    { id: 'D1', phase: '待执行', order_id: 'O1' }, { id: 'D2', phase: '已停止', order_id: 'O2' }],
  orders: [{ accepted: true, state: '待执行', drone_id: 'D1', start_at: 0 }] })
  assert.equal(s.idle, 0)
  assert.equal(s.reserved, 1)
  assert.equal(s.unavailable, 1)
  assert.equal(s.waitingOrders, 1)
})

test('manually stopped future reservations cannot appear available for execution', () => {
  const summary = deliveryFleetSummary({ state: 'STOPPED', time: 5, orders: [], drones: [
    { id: 'D1', phase: '待执行', order_id: 'O1' }, { id: 'D2', phase: '站内待命', order_id: null }] })
  assert.equal(summary.unavailable, 1)
  assert.equal(summary.reserved, 0)
  assert.equal(summary.idle, 1)
})
