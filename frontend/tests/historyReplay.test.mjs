import assert from 'node:assert/strict'
import { test } from 'node:test'
import { prepareReplay, readReplay, ReplayClock, buildReplayTrails, loadReplay } from '../src/services/historyReplay.ts'

const metrics = { accepted: 1, rejected: 0, failed: 0, delivered: 0, on_time: 0, late_delivered: 0,
  average_delivery_seconds: null, p95_delivery_seconds: null, planned_distance_m: 100 }
const drone = (lon, phase = '前往送货', extra = {}) => ({ id: 'D1', position: { lon, lat: 22, alt: 120 },
  battery: 90, phase, order_id: 'O1', ...extra })
const frame = (seq, time, lon, extra = {}) => ({ seq, time, state: 'RUNNING', end_reason: null, speed: 30,
  kind: 'sample', event_sequence: seq, metrics, drones: [drone(lon)], order_changes: [], ...extra })
function fixture() {
  return { detail: { id: 'R1', city_name: '深圳', state: 'STOPPED', end_reason: 'COMPLETED',
    created_at: '2026-10-25T00:00:00Z', started_at: null, ended_at: null, saved_at: '2026-10-25T00:00:20Z',
    method: 'shortest', algorithm_version: 'v1', legacy: false, time: 10, order_count: 1, metrics,
    snapshot: { id: 'R1', state: 'STOPPED', revision: 1, time: 10, orders: [], drones: [], metrics },
    events: [], faults: [], event_count: 3,
    recording: { version: 1, origin: 'recorded', frame_count: 3, start_time: 0, end_time: 10,
      sample_interval_seconds: 5, has_earlier_gap: false } },
  frames: [frame(1, 0, 114, { order_changes: [{ id: 'O1', accepted: true, state: '执行中', drone_id: 'D1' }] }),
    frame(2, 5, 114.0005), frame(3, 10, 114.001, { state: 'STOPPED', end_reason: 'COMPLETED',
      drones: [drone(114.001, '站内待命', { order_id: null })],
      metrics: { ...metrics, delivered: 1 }, order_changes: [{ id: 'O1', accepted: true, state: '已送达', drone_id: 'D1' }] })],
  events: [{ id: 1, time: 0, kind: 'ASSIGNED', message: '已分配', order_id: 'O1' },
    { id: 2, time: 5, kind: 'DELIVERED', message: '送达检查点', order_id: 'O1' },
    { id: 3, time: 10, kind: 'COMPLETED', message: '结束', order_id: null }] }
}

test('normal archive replays stored positions and checkpoint business state without rerunning a plan', () => {
  const data = fixture(), original = structuredClone(data)
  const archive = prepareReplay(data.detail, data.frames, data.events)
  const halfway = readReplay(archive, 2.5)
  assert.equal(halfway.drones[0].position.lon, 114.00025)
  assert.equal(halfway.orders[0].state, '执行中')
  assert.equal(halfway.metrics.delivered, 0)
  assert.equal(readReplay(archive, 10).orders[0].state, '已送达')
  assert.equal(readReplay(archive, 10).endReason, 'COMPLETED')
  assert.deepEqual(data, original)
})

test('fault boundary holds trusted location; emergency descent interpolates only within its recorded phase', () => {
  const data = fixture()
  data.frames = [frame(1, 0, 114), frame(2, 5, 114.0005, { drones: [drone(114.0005, '模拟应急下降中', { faulted: true, fault_id: 'F1' })] }),
    frame(3, 10, 114.0005, { drones: [drone(114.0005, '模拟应急下降中', { faulted: true, fault_id: 'F1', position: { lon: 114.0005, lat: 22, alt: 100 } })] })]
  data.events = [{ id: 1, time: 0, kind: 'FAULT_SCHEDULED', fault_id: 'F1', message: '安排', order_id: null },
    { id: 2, time: 5, kind: 'FAULT_TRIGGERED', fault_id: 'F1', message: '故障', order_id: 'O1' }]
  data.detail.faults = [{ id: 'F1', kind: 'DRONE_FAILURE', at: 5, status: 'TRIGGERED', order_id: 'O1', drone_id: 'D1' }]
  const archive = prepareReplay(data.detail, data.frames, data.events)
  assert.equal(readReplay(archive, 2).drones[0].position.lon, 114)
  assert.equal(readReplay(archive, 2).faults[0].status, 'PENDING')
  assert.equal(readReplay(archive, 7.5).drones[0].position.alt, 110)
  assert.equal(readReplay(archive, 7.5).drones[0].battery, 90)
  assert.equal(readReplay(archive, 7.5).faults[0].status, 'TRIGGERED')
})

test('missing samples and implausible teleports hold position and break the recorded trail', () => {
  for (const next of [frame(2, 30, 114.001), frame(2, 5, 120)]) {
    const data = fixture(); data.frames = [frame(1, 0, 114), next]
    const archive = prepareReplay(data.detail, data.frames, data.events)
    assert.equal(readReplay(archive, 2.5).drones[0].position.lon, 114)
    assert.ok(readReplay(archive, 2.5).gaps.length)
    assert.equal(buildReplayTrails(archive).length, 0)
  }
})

test('playback clock pauses, resumes, changes speed, steps and clamps to actual archive bounds', () => {
  const clock = new ReplayClock([10, 15, 20])
  clock.advance(2); assert.equal(clock.getSnapshot().time, 10)
  clock.play(); clock.advance(1); assert.equal(clock.getSnapshot().time, 11)
  clock.pause(); clock.advance(20); assert.equal(clock.getSnapshot().time, 11)
  clock.setSpeed(2); clock.play(); clock.advance(1); assert.equal(clock.getSnapshot().time, 13)
  clock.setSpeed(4); clock.advance(1); assert.equal(clock.getSnapshot().time, 17)
  clock.step(-1); assert.equal(clock.getSnapshot().time, 15)
  clock.step(1); assert.equal(clock.getSnapshot().time, 20)
  clock.seek(-100); assert.equal(clock.getSnapshot().time, 10)
  clock.restart(); clock.advance(100); assert.deepEqual(clock.getSnapshot(), { time: 20, playing: false, speed: 4 })
  clock.home(); assert.equal(clock.getSnapshot().time, 10)
  assert.throws(() => clock.setSpeed(120))
})

test('partial histories keep their real range; empty or corrupt archives never invent a path', () => {
  const data = fixture()
  data.detail.recording.has_earlier_gap = true
  data.frames = data.frames.slice(1)
  const archive = prepareReplay(data.detail, data.frames, data.events)
  assert.equal(archive.start, 5)
  assert.equal(readReplay(archive, 0).time, 5)
  assert.throws(() => prepareReplay(data.detail, [], []), /没有历史轨迹/)
  for (const frames of [[frame(1, 5, 114), frame(2, 0, 114)], [frame(1, 0, NaN)],
    [frame(1, 0, 114, { drones: [null] })], [frame(1, 0, 114, { order_changes: [null] })]]) {
    assert.throws(() => prepareReplay(data.detail, frames, []), /轨迹|检查点/)
  }
})

test('repeated seeks preserve unique historical events and checkpoint order changes', () => {
  const data = fixture()
  data.frames.splice(2, 0, frame(4, 5, 114.0005, { event_sequence: 2, order_changes: [{ id: 'O1', accepted: true, state: '接驳中' }] }))
  data.frames.at(-1).seq = 5
  const archive = prepareReplay(data.detail, data.frames, [...data.events, data.events[0]])
  const original = structuredClone(archive.events)
  for (const time of [10, 0, 5, 10, 5, 0, 10]) readReplay(archive, time)
  assert.equal(readReplay(archive, 5).orders[0].state, '接驳中')
  assert.equal(readReplay(archive, 5).events.length, 2)
  assert.equal(readReplay(archive, 10).events.length, 3)
  assert.deepEqual(archive.events, original)
})

test('archive loader uses only read-only historical routes, paginates and freezes the selected upper boundary', async () => {
  const data = fixture(), requests = []
  data.detail.recording.last_seq = 3; data.detail.recording.last_event_id = 3
  const boundary = async (url, options) => {
    requests.push([url, options?.method ?? 'GET'])
    if (url.endsWith('/R1')) return data.detail
    if (url.includes('/frames?after_seq=0')) return { run_id: 'R1', frames: data.frames.slice(0, 2), has_more: true, next_after_seq: 2 }
    if (url.includes('/frames?after_seq=2')) return { run_id: 'R1', frames: [data.frames[2], frame(4, 15, 115)], has_more: false, next_after_seq: 4 }
    if (url.includes('/events?after_id=0')) return { run_id: 'R1', events: data.events, has_more: false, next_after_id: 3 }
    throw Error('Unexpected route: ' + url)
  }
  const archive = await loadReplay('R1', { request: boundary })
  assert.equal(archive.end, 10)
  assert.equal(archive.frames.length, 3)
  assert.ok(requests.every(([url, method]) => url.startsWith('/api/delivery/history/') && method === 'GET'))
  assert.deepEqual(data.frames.map(f => f.seq), [1, 2, 3])
})

test('loader rejects mismatched pages, missing checkpoints and aborted requests without mixing experiments', async () => {
  const data = fixture()
  for (const response of [{ run_id: 'OTHER', frames: data.frames, has_more: false, next_after_seq: 3 },
    { run_id: 'R1', frames: data.frames.slice(1), has_more: false, next_after_seq: 3 }]) {
    await assert.rejects(() => loadReplay('R1', { request: async url => url.endsWith('/R1') ? data.detail
      : url.includes('/events') ? { run_id: 'R1', events: data.events, has_more: false, next_after_id: 3 } : response }))
  }
  const abort = new AbortController(); abort.abort()
  await assert.rejects(() => loadReplay('R1', { signal: abort.signal, request: async () => data.detail }))
  const other = fixture(); other.detail.id = 'R2'; other.frames = [frame(1, 50, 116)]
  const first = prepareReplay(data.detail, data.frames, data.events), second = prepareReplay(other.detail, other.frames, [])
  assert.equal(readReplay(first, 0).drones[0].position.lon, 114)
  assert.equal(readReplay(second, 0).drones[0].position.lon, 116)
})

test('a device missing from a checkpoint stays at its last trusted position with a gap warning', () => {
  const data = fixture(); data.frames[1].drones = []
  const archive = prepareReplay(data.detail, data.frames, data.events)
  const missing = readReplay(archive, 7)
  assert.equal(missing.drones[0].position.lon, 114)
  assert.ok(missing.gaps.some(message => message.includes('缺少')))
  assert.equal(readReplay(archive, 10).drones[0].position.lon, 114.001)
})

test('phase, associated order, fault identity, recovery and reset boundaries never blend positions', () => {
  for (const change of [{ state: 'PAUSED' }, { kind: 'reset' }, { drones: [drone(114.0005, '返站中')] },
    { drones: [drone(114.0005, '前往送货', { order_id: 'O2' })] },
    { drones: [drone(114.0005, '前往送货', { fault_id: 'F2' })] }]) {
    const data = fixture(); data.frames = [frame(1, 0, 114), frame(2, 5, 114.0005, change)]
    assert.equal(readReplay(prepareReplay(data.detail, data.frames, []), 2).drones[0].position.lon, 114)
  }
  const data = fixture(); data.events[1].kind = 'RECOVERED'
  assert.equal(readReplay(prepareReplay(data.detail, data.frames, data.events), 2).drones[0].position.lon, 114)
})

test('one recorded checkpoint and unknown legacy end reason remain truthful at every boundary', () => {
  const data = fixture(); delete data.detail.end_reason
  data.frames = [frame(1, 42, 114, { state: 'STOPPED', end_reason: undefined })]
  const archive = prepareReplay(data.detail, data.frames, [])
  for (const time of [-10, 0, 42, 999]) {
    const view = readReplay(archive, time)
    assert.equal(view.time, 42); assert.equal(view.endReason, undefined)
  }
  const clock = new ReplayClock([42]); clock.play(); clock.advance(10)
  assert.deepEqual(clock.getSnapshot(), { time: 42, playing: false, speed: 1 })
  assert.throws(() => readReplay(archive, NaN))
})

test('independent replay sessions and unsubscribed observers do not share clock or mutate archives', () => {
  const first = new ReplayClock([0, 5, 10]), second = new ReplayClock([100, 105])
  let notifications = 0
  const unsubscribe = first.subscribe(() => notifications++)
  first.play(); first.advance(1); assert.equal(first.getSnapshot().time, 1)
  unsubscribe(); first.advance(1)
  assert.equal(notifications, 2)
  assert.deepEqual(second.getSnapshot(), { time: 100, playing: false, speed: 1 })
})

test('aborting an in-flight historical load rejects its eventual result', async () => {
  const data = fixture(), controller = new AbortController()
  await assert.rejects(() => loadReplay('R1', { signal: controller.signal, request: async () => {
    controller.abort(); return data.detail
  } }))
})
