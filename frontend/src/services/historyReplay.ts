import { replayMeasure } from './replayMeasurements.ts'
import { isExperimentHistoryDetail, type ExperimentHistoryDetail } from './deliveryHistory.ts'
import { requestJson } from './api.ts'
import type { DeliveryRunSnapshot, RuntimeOrder } from './deliveryRuntime.ts'

export type HistoryDrone = DeliveryRunSnapshot['drones'][number]
export type HistoryEvent = DeliveryRunSnapshot['events'][number]
export type HistoryOrder = Pick<RuntimeOrder, 'id' | 'accepted' | 'state'> & Partial<RuntimeOrder>
export interface HistoryFrame {
  seq: number; time: number; state: DeliveryRunSnapshot['state']; end_reason?: DeliveryRunSnapshot['end_reason']
  speed: number; kind: string; event_sequence: number; metrics: DeliveryRunSnapshot['metrics']
  drones: HistoryDrone[]; order_changes: HistoryOrder[]
  dispatch?: DeliveryRunSnapshot['dispatch']
}
export interface ReplayArchive {
  detail: ExperimentHistoryDetail; frames: HistoryFrame[]; events: HistoryEvent[]
  start: number; end: number; times: number[]; orders: HistoryOrder[][]; drones: HistoryDrone[][]
}
export interface ReplayView {
  time: number; checkpointTime: number; drones: HistoryDrone[]; orders: HistoryOrder[]; events: HistoryEvent[]
  metrics: DeliveryRunSnapshot['metrics']; runState: DeliveryRunSnapshot['state']; endReason: DeliveryRunSnapshot['end_reason']
  gaps: string[]; faults: NonNullable<DeliveryRunSnapshot['faults']>
  dispatch?: DeliveryRunSnapshot['dispatch']
}
const object = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null
const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
const integer = (value: unknown): value is number => finite(value) && Number.isSafeInteger(value) && value >= 0

// Archive-scoped derived data only. No frame/event is removed or mutated, and
// closing an archive permits its index to be collected with it.
const replayIndexes = new WeakMap<ReplayArchive, { barriers: HistoryEvent[] }>()
function barriersFor(archive: ReplayArchive) {
  let index = replayIndexes.get(archive)
  if (!index) {
    index = { barriers: archive.events.filter(event => /^(RECOVERED|RESET|REPLANNED|BLOCKED|FAULT_TRIGGERED)$/.test(event.kind)).sort((a, b) => a.id - b.id) }
    replayIndexes.set(archive, index)
  }
  return index.barriers
}
function upperEventBound(events: HistoryEvent[], id: number) {
  let low = 0, high = events.length
  while (low < high) {
    const middle = (low + high) >>> 1
    if (events[middle].id <= id) low = middle + 1
    else high = middle
  }
  return low
}

/** Presentation only: every saved event remains accessible by page and ID. */
export function historyEventsPage(events: HistoryEvent[], requestedPage: number, pageSize = 100) {
  if (!Number.isSafeInteger(pageSize) || pageSize < 1 || !Number.isFinite(requestedPage)) throw new RangeError('无效事件分页参数')
  const totalPages = Math.max(1, Math.ceil(events.length / pageSize))
  const page = Math.max(0, Math.min(totalPages - 1, Math.trunc(requestedPage)))
  return { page, totalPages, total: events.length, events: events.slice(page * pageSize, (page + 1) * pageSize) }
}
export function historyEventPageForId(events: HistoryEvent[], id: number, pageSize = 100) {
  if (!Number.isSafeInteger(pageSize) || pageSize < 1) throw new RangeError('无效事件分页参数')
  return Math.floor(Math.max(0, upperEventBound(events, id) - 1) / pageSize)
}
function validFrame(value: unknown): value is HistoryFrame {
  if (!object(value) || !integer(value.seq) || !finite(value.time) || value.time < 0
    || !['READY', 'RUNNING', 'PAUSED', 'STOPPED'].includes(String(value.state)) || !integer(value.event_sequence)
    || !finite(value.speed) || typeof value.kind !== 'string' || !object(value.metrics)
    || !finite(value.metrics.delivered) || !Array.isArray(value.drones) || !Array.isArray(value.order_changes)) return false
  return value.drones.every(drone => object(drone) && typeof drone.id === 'string' && object(drone.position)
    && finite(drone.position.lon) && Math.abs(drone.position.lon) <= 180 && finite(drone.position.lat) && Math.abs(drone.position.lat) <= 90
    && finite(drone.position.alt) && finite(drone.battery) && typeof drone.phase === 'string'
    && (drone.order_id === null || typeof drone.order_id === 'string'))
    && value.order_changes.every(order => object(order) && typeof order.id === 'string' && typeof order.accepted === 'boolean' && typeof order.state === 'string')
}
function validEvent(value: unknown): value is HistoryEvent {
  return object(value) && integer(value.id) && finite(value.time) && value.time >= 0
    && typeof value.kind === 'string' && typeof value.message === 'string'
}

function discontinuity(archive: ReplayArchive, left: HistoryFrame, right: HistoryFrame, drone: HistoryDrone, next?: HistoryDrone) {
  if (!next) return '下一个检查点缺少设备，保持最后可信位置'
  if (right.time - left.time > archive.detail.recording.sample_interval_seconds * 1.5) return '采样存在缺口，保持最后可信位置'
  if (left.state !== right.state || drone.phase !== next.phase || drone.order_id !== next.order_id
    || drone.attempt_id !== next.attempt_id
    || drone.fault_id !== next.fault_id || drone.faulted !== next.faulted) return '状态边界，保持检查点位置'
  if (['gap', 'reset', 'discontinuity'].includes(right.kind)) return '记录断点，保持检查点位置'
  const barriers = barriersFor(archive)
  for (let at = upperEventBound(barriers, left.event_sequence); at < barriers.length && barriers[at].id <= right.event_sequence; at++) {
    const event = barriers[at]
    if ((!event.drone_id || event.drone_id === drone.id) && (!event.order_id || event.order_id === drone.order_id)) return '事件断点，保持检查点位置'
  }
  const a = drone.position, b = next.position
  const distance = Math.hypot((a.lon - b.lon) * 111320 * Math.cos(a.lat * Math.PI / 180),
    (a.lat - b.lat) * 111320, a.alt - b.alt)
  // A conservative display guard, not a flight speed limit or a safety claim.
  if (distance > 200 * (right.time - left.time)) return '位置跳变，停止平滑插值'
  return null
}

export function prepareReplay(detail: ExperimentHistoryDetail, frames: HistoryFrame[], events: HistoryEvent[]): ReplayArchive {
  if (!frames.length) throw new Error('这条记录没有历史轨迹，不能生成回放')
  if (!frames.every(validFrame)) throw new Error('历史轨迹检查点损坏，不能回放')
  const ordered = [...frames].sort((a, b) => a.seq - b.seq)
  if (ordered.some((frame, index) => index > 0 && (frame.seq === ordered[index - 1].seq || frame.time < ordered[index - 1].time))) {
    throw new Error('历史轨迹序号或时间不一致，不能回放')
  }
  if (!events.every(validEvent)) throw new Error('历史事件检查点损坏，不能回放')
  const states = new Map<string, HistoryOrder>()
  const orders = ordered.map(frame => {
    for (const order of frame.order_changes) states.set(order.id, { ...states.get(order.id), ...order })
    return [...states.values()]
  })
  const devices = new Map<string, HistoryDrone>()
  const drones = ordered.map(frame => {
    for (const drone of frame.drones) devices.set(drone.id, drone)
    return [...devices.values()]
  })
  return { detail, frames: ordered, events: [...new Map(events.map(event => [event.id, event])).values()].sort((a, b) => a.id - b.id),
    start: ordered[0].time, end: ordered.at(-1)!.time, times: [...new Set(ordered.map(frame => frame.time))], orders, drones }
}

export function readReplay(archive: ReplayArchive, requestedTime: number): ReplayView {
  if (!Number.isFinite(requestedTime)) throw new Error('无效回放时刻')
  const time = Math.max(archive.start, Math.min(archive.end, requestedTime))
  let low = 0, high = archive.frames.length
  while (low < high) {
    const middle = (low + high) >>> 1
    if (archive.frames[middle].time <= time) low = middle + 1
    else high = middle
  }
  const index = Math.max(0, low - 1), left = archive.frames[index], right = archive.frames[index + 1]
  const gaps: string[] = []
  const drones = (archive.drones?.[index] ?? left.drones).map(drone => {
    if (!left.drones.some(item => item.id === drone.id)) { gaps.push(`${drone.id}：当前检查点缺少设备，保持最后可信位置`); return drone }
    const next = right?.drones.find(item => item.id === drone.id)
    if (!right || right.time <= left.time || time === left.time) return drone
    const reason = discontinuity(archive, left, right, drone, next)
    if (reason) { gaps.push(`${drone.id}：${reason}`); return drone }
    if (!next) return drone
    const amount = (time - left.time) / (right.time - left.time)
    return { ...drone, position: { lon: drone.position.lon + (next.position.lon - drone.position.lon) * amount,
      lat: drone.position.lat + (next.position.lat - drone.position.lat) * amount,
      alt: drone.position.alt + (next.position.alt - drone.position.alt) * amount } }
  })
  const events = archive.events.filter(event => event.id <= left.event_sequence && event.time <= time)
  const faults = archive.detail.faults.flatMap(fault => {
    const history = events.filter(event => event.fault_id === fault.id)
    if (!history.length) return []
    const status = history.some(event => event.kind === 'FAULT_TRIGGERED') ? 'TRIGGERED'
      : history.some(event => event.kind === 'FAULT_SKIPPED') ? 'SKIPPED' : 'PENDING'
    return [{ ...fault, status } as NonNullable<DeliveryRunSnapshot['faults']>[number]]
  })
  return { time, checkpointTime: left.time, drones, orders: archive.orders[index], metrics: left.metrics, events, faults,
    runState: left.state, endReason: left.end_reason, gaps, ...(left.dispatch ? { dispatch: left.dispatch } : {}) }
}

/** Bounded read-only loading. Never calls a live run, planner or mutation API. */
export async function loadReplay(id: string, options: { signal?: AbortSignal; request?: typeof requestJson } = {}) {
  const request = options.request ?? requestJson
  const checkAbort = () => options.signal?.throwIfAborted()
  checkAbort()
  const root = `/api/delivery/history/${encodeURIComponent(id)}`
  const detail = await request(root, { signal: options.signal })
  checkAbort()
  if (!isExperimentHistoryDetail(detail) || detail.id !== id) throw new Error('历史实验详情与回放不匹配')
  if (!detail.recording.frame_count) throw new Error('这条记录没有历史轨迹，不能生成回放')
  const pages = async (kind: 'frames' | 'events') => {
    const values: unknown[] = []
    const count = kind === 'frames' ? detail.recording.frame_count : detail.event_count
    const upper = (kind === 'frames' ? detail.recording.last_seq : detail.recording.last_event_id) ?? Number.POSITIVE_INFINITY
    let cursor = 0
    while (values.length < count) {
      checkAbort()
      const page = await request(`${root}/${kind}?${kind === 'frames' ? 'after_seq' : 'after_id'}=${cursor}&limit=1000`, { signal: options.signal })
      checkAbort()
      if (!object(page) || page.run_id !== id || !Array.isArray(page[kind]) || typeof page.has_more !== 'boolean') throw new Error('历史分页返回不匹配')
      const entries = page[kind] as unknown[]
      const key = kind === 'frames' ? 'seq' : 'id'
      const next = page[kind === 'frames' ? 'next_after_seq' : 'next_after_id']
      let previous = cursor
      for (const entry of entries) {
        if (!object(entry) || !integer(entry[key]) || (entry[key] as number) <= previous) throw new Error('历史分页游标不一致')
        previous = entry[key] as number
        if (previous <= upper && values.length < count) values.push(entry)
      }
      if (!page.has_more || previous >= upper || values.length >= count) break
      if (!integer(next) || next !== previous || next <= cursor) throw new Error('历史分页未前进')
      cursor = next
    }
    if (values.length !== count) throw new Error('历史记录在加载时发生变化或缺失，请关闭后重新打开')
    return values
  }
  const [frames, events] = await Promise.all([pages('frames'), pages('events')])
  checkAbort()
  const indexStarted = performance.now()
  const archive = prepareReplay(detail, frames as HistoryFrame[], events as HistoryEvent[])
  replayMeasure('trajectory-index', indexStarted)
  if (archive.start !== detail.recording.start_time || archive.end !== detail.recording.end_time
    || (detail.recording.last_seq !== undefined && archive.frames.at(-1)!.seq !== detail.recording.last_seq)) {
    throw new Error('历史轨迹与保存范围不一致，请重新打开')
  }
  return archive
}

/** Full recorded paths, split at every untrusted or semantically different interval. */
export function buildReplayTrails(archive: ReplayArchive) {
  const segments: { droneId: string; points: HistoryDrone['position'][] }[] = []
  const active = new Map<string, typeof segments[number]>()
  for (let index = 1; index < archive.frames.length; index++) {
    const left = archive.frames[index - 1], right = archive.frames[index]
    if (right.time === left.time) { active.clear(); continue }
    for (const drone of left.drones) {
      const next = right.drones.find(item => item.id === drone.id)
      if (discontinuity(archive, left, right, drone, next) || !next) { active.delete(drone.id); continue }
      if (drone.position.lon === next.position.lon && drone.position.lat === next.position.lat && drone.position.alt === next.position.alt) continue
      let segment = active.get(drone.id)
      if (!segment) { segment = { droneId: drone.id, points: [drone.position] }; segments.push(segment); active.set(drone.id, segment) }
      segment.points.push(next.position)
    }
  }
  return segments
}

export class ReplayClock {
  private times: number[]
  private snapshot: { time: number; playing: boolean; speed: number }
  private listeners = new Set<() => void>()
  constructor(times: number[]) {
    if (!times.length || times.some(time => !Number.isFinite(time))) throw new Error('没有有效回放时间范围')
    this.times = [...new Set(times)].sort((a, b) => a - b)
    this.snapshot = { time: this.times[0], playing: false, speed: 1 }
  }
  getSnapshot = () => this.snapshot
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener) } }
  private update(next: Partial<typeof this.snapshot>) {
    this.snapshot = { ...this.snapshot, ...next }
    for (const listener of this.listeners) listener()
  }
  seek = (time: number) => {
    if (!Number.isFinite(time)) throw new Error('无效回放时刻')
    this.update({ time: Math.max(this.times[0], Math.min(this.times.at(-1)!, time)), playing: false })
  }
  play = () => { if (this.snapshot.time < this.times.at(-1)!) this.update({ playing: true }) }
  pause = () => this.update({ playing: false })
  home = () => this.seek(this.times[0])
  restart = () => { this.home(); this.play() }
  setSpeed = (speed: number) => {
    if (![1, 2, 4].includes(speed)) throw new Error('回放倍速仅支持 1、2、4')
    this.update({ speed })
  }
  step = (direction: -1 | 1) => {
    const time = direction === 1 ? this.times.find(at => at > this.snapshot.time)
      : this.times.findLast(at => at < this.snapshot.time)
    this.seek(time ?? (direction === 1 ? this.times.at(-1)! : this.times[0]))
  }
  advance = (elapsedSeconds: number) => {
    if (!this.snapshot.playing || !Number.isFinite(elapsedSeconds) || elapsedSeconds <= 0) return
    const time = Math.min(this.times.at(-1)!, this.snapshot.time + elapsedSeconds * this.snapshot.speed)
    this.update({ time, playing: time < this.times.at(-1)! })
  }
}
