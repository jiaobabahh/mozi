import assert from 'node:assert/strict'
import { test } from 'node:test'
import { prepareReplay, readReplay, buildReplayTrails, historyEventsPage, historyEventPageForId } from '../src/services/historyReplay.ts'

test('event presentation pages retain every event, ID, order and original object', () => {
  const events = Array.from({ length: 257 }, (_, i) => ({ id: i * 3 + 1, time: i, kind: 'FAULT_TRIGGERED', message: `事件${i}` }))
  const flattened = [0, 1, 2].flatMap(page => historyEventsPage(events, page).events)
  assert.equal(flattened.length, 257)
  flattened.forEach((event, index) => assert.equal(event, events[index]))
  assert.equal(historyEventsPage(events, -5).page, 0)
  assert.equal(historyEventsPage(events, 100).page, 2)
  assert.equal(historyEventPageForId(events, events[200].id), 2)
  assert.equal(historyEventPageForId(events, 0), 0)
  assert.equal(historyEventPageForId(events, 999999), 2)
  assert.deepEqual(historyEventsPage([], 0).events, [])
  assert.equal(historyEventsPage([], 0).totalPages, 1)
  assert.throws(() => historyEventsPage(events, 0, 0))
})

test('indexed discontinuities preserve exact event-sequence, device and order scopes', () => {
  const drone = (lon) => ({ id: 'D1', position: { lon, lat: 22, alt: 120 }, battery: 90, phase: '配送中', order_id: 'O1' })
  const frames = [0, 5].map((time, index) => ({ seq: index + 1, time, state: 'RUNNING', speed: 1,
    kind: 'sample', event_sequence: index + 1, metrics: { delivered: 0 }, drones: [drone(114 + index * .0001)], order_changes: [] }))
  const detail = { recording: { sample_interval_seconds: 5 }, faults: [] }
  const irrelevant = Array.from({ length: 10000 }, (_, i) => ({ id: i + 3, time: 5, kind: 'ASSIGNED', message: '普通事件' }))
  for (const event of [
    { id: 2, kind: 'FAULT_TRIGGERED', drone_id: 'D2' },
    { id: 2, kind: 'FAULT_TRIGGERED', order_id: 'OTHER' },
    { id: 3, kind: 'FAULT_TRIGGERED', drone_id: 'D1' },
    { id: 2, kind: 'FAULT_SCHEDULED', drone_id: 'D1' },
  ]) {
    const archive = prepareReplay(detail, frames, [...irrelevant, { time: 5, message: '边界', ...event }])
    assert.equal(readReplay(archive, 2.5).drones[0].position.lon, 114.00005)
    assert.equal(buildReplayTrails(archive).length, 1)
  }
  for (const scope of [{}, { drone_id: 'D1' }, { order_id: 'O1' }]) {
    const archive = prepareReplay(detail, frames, [{ id: 2, time: 5, message: '边界', kind: 'FAULT_TRIGGERED', ...scope }])
    assert.equal(readReplay(archive, 2.5).drones[0].position.lon, 114)
    assert.equal(buildReplayTrails(archive).length, 0)
  }
})
