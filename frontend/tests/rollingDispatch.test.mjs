import assert from 'node:assert/strict'
import { test } from 'node:test'
import { canDispatchDeliveryOrder, deliveryFleetSummary, isDeliverySnapshot } from '../src/services/deliveryRuntime.ts'
import { prepareReplay, readReplay } from '../src/services/historyReplay.ts'

const dispatch = { mode: 'rolling', waiting_count: 1, future_count: 2, assigned_unfinished_count: 1,
  available_drone_count: 0, busy_drone_count: 1, unavailable_drone_count: 0,
  waiting_seconds_by_order: { B: 10 }, average_start_wait_seconds: 0, start_wait_sample_count: 1 }

test('rolling paused registration differs from reserved paused dispatch and terminal injection', () => {
  assert.equal(canDispatchDeliveryOrder({ dispatch_mode: 'rolling', state: 'PAUSED', blocked: false }), true)
  assert.equal(canDispatchDeliveryOrder({ dispatch_mode: 'reserved', state: 'PAUSED', blocked: false }), false)
  assert.equal(canDispatchDeliveryOrder({ dispatch_mode: 'rolling', state: 'STOPPED', blocked: false }), false)
})

test('unassigned rolling waiting orders are not confused with rejection or future reservations', () => {
  const result = deliveryFleetSummary({ state: 'RUNNING', time: 10, drones: [], orders: [
    { id: 'B', accepted: false, dispatch_status: 'WAITING', state: '等待调度' },
    { id: 'C', accepted: false, dispatch_status: 'REJECTED', state: '未派出' }] })
  assert.equal(result.unassignedOrders, 1)
  assert.equal(result.waitingOrders, 0)
  assert.equal(result.executingOrders, 0)
})

test('rolling snapshot counters preserve zero and null and reject invalid values', () => {
  const base = { id: 'R', state: 'RUNNING', revision: 1, orders: [], drones: [], dispatch_mode: 'rolling' }
  assert.equal(isDeliverySnapshot({ ...base, dispatch }), true)
  assert.equal(isDeliverySnapshot({ ...base, dispatch: { ...dispatch, average_start_wait_seconds: null } }), true)
  for (const bad of [{ waiting_count: -1 }, { future_count: NaN }, { waiting_seconds_by_order: { B: -1 } }, { average_start_wait_seconds: NaN }]) {
    assert.equal(isDeliverySnapshot({ ...base, dispatch: { ...dispatch, ...bad } }), false)
  }
  assert.equal(isDeliverySnapshot({ ...base, dispatch_mode: 'unknown' }), false)
})

test('recorded waiting, assignment and queue counts follow checkpoints on repeated replay seeks', () => {
  const metrics = { delivered: 0, failed: 0, rejected: 0 }
  const frame = (seq, time, changes, summary) => ({ seq, time, state: 'RUNNING', speed: 1,
    kind: 'state', event_sequence: seq, metrics, drones: [], order_changes: changes, dispatch: summary })
  const frames = [frame(1, 0, [], { ...dispatch, waiting_count: 0 }),
    frame(2, 10, [{ id: 'B', accepted: false, state: '等待调度', dispatch_status: 'WAITING', start_at: null }], dispatch),
    frame(3, 460, [{ id: 'B', accepted: true, state: '前往取货', dispatch_status: 'ASSIGNED', start_at: 460 }], { ...dispatch, waiting_count: 0 })]
  const archive = prepareReplay({ recording: { sample_interval_seconds: 5 }, faults: [] }, frames, [])
  assert.equal(readReplay(archive, 5).orders.length, 0)
  for (let i = 0; i < 3; i++) {
    assert.equal(readReplay(archive, 10).orders[0].state, '等待调度')
    assert.equal(readReplay(archive, 10).dispatch.waiting_count, 1)
    assert.equal(readReplay(archive, 460).orders[0].state, '前往取货')
    assert.equal(readReplay(archive, 460).dispatch.waiting_count, 0)
  }
  assert.equal(frames[1].order_changes[0].accepted, false)
})
