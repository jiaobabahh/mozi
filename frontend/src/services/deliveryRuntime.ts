import type { DeliveryPlan, DeliveryPoint } from './deliveryPlayback'

export interface DeliveryCandidate {
  drone_id: string; eligible: boolean; reason: string
  distance_m?: number; delivered_at?: number; wait_seconds?: number
  within_distance_limit?: boolean
}
export interface RuntimeOrder {
  id: string; accepted: boolean; created_at: number; deadline_at: number
  priority?: number
  state: string; explanation: string; drone_id?: string; payload_kg: number
  estimated_delivery_at: number | null; start_at: number | null
  candidates: DeliveryCandidate[]
  late_delivered?: boolean; overdue?: boolean; fault_id?: string; outcome?: 'FAILED'
  dispatch_status?: 'WAITING' | 'ASSIGNED' | 'REJECTED' | 'STOPPED' | 'FAILED'
  arrival_sequence?: number; assigned_at?: number; start_wait_seconds?: number | null
  trip_id?: string; reassigned_from?: string; manual_review?: boolean
  cargo?: CargoCustody; recovery_status?: 'NONE' | 'WAITING' | 'REASSIGNED' | 'UNRECOVERABLE'
  recovery_reason?: string; current_attempt_id?: string | null; attempt_count?: number; attempts?: DeliveryAttempt[]
}
export interface CargoCustody { state: 'AT_PICKUP' | 'UNKNOWN' | 'ON_DRONE' | 'DELIVERED'; holder_drone_id?: string | null }
export interface DeliveryAttempt {
  id: string; order_id: string; number: number; drone_id: string; assigned_at: number; ended_at?: number
  status: 'ASSIGNED' | 'ACTIVE' | 'DELIVERED' | 'RETURNED' | 'FAILED' | 'INTERRUPTED_AFTER_DELIVERY'
  fault_id?: string; cargo_at_failure?: CargoCustody
}
export const cargoLabel = (cargo?: CargoCustody) => !cargo ? '旧记录未提供货物归属' :
  ({ AT_PICKUP: '仍在原取货点', UNKNOWN: '保管状态未知，禁止自动重派', ON_DRONE: `随 ${cargo.holder_drone_id ?? '故障机'} 携带`, DELIVERED: '已交付' }[cargo.state])
export function recoveryLabel(order: Partial<Pick<RuntimeOrder, 'recovery_status' | 'attempt_count' | 'drone_id' | 'recovery_reason'>>) {
  return order.recovery_status === 'WAITING' ? '可重派 · 等待健康飞机' : order.recovery_status === 'REASSIGNED'
    ? `第 ${order.attempt_count} 次尝试 · 当前 ${order.drone_id ?? '未分配'}` : order.recovery_status === 'UNRECOVERABLE'
      ? `不可自动恢复：${order.recovery_reason ?? '缺少恢复条件'}` : '尚未发生恢复重派'
}
export interface RollingDispatch {
  mode: 'rolling'; waiting_count: number; future_count: number; assigned_unfinished_count: number
  stopped_waiting_count?: number
  available_drone_count: number; busy_drone_count: number; unavailable_drone_count: number
  waiting_seconds_by_order: Record<string, number>; average_start_wait_seconds: number | null; start_wait_sample_count: number
}
export interface ContinuousDispatch {
  source: 'sample' | 'orders'
  coordinated?: boolean
  city_network?: boolean
  rounds: number; returned: number; charging: number; queued: number
  charge_seconds: number; next_release_at: number | null
}
export interface CoordinationStats {
  trips: number; pooled_trips: number; pooled_orders: number; saved_m: number
  staggered_trips: number; delay_seconds: number; reassigned: number; manual: number
  unresolved?: number
  flown_m: number; empty_m: number; energy_pct: number; utilization_pct: number
}
export interface DeliveryInputEvent {
  sequence: number; submitted_at: number; release_at: number; deadline_at: number; order_id: string
  priority?: number
  request_id: string | null; pickup: [number, number]; dropoff: [number, number]; payload_kg: number; deadline_seconds: number
}
export interface DeliveryFault {
  id: string; kind: 'DRONE_FAILURE' | 'ROUTE_UNREACHABLE'; at: number
  order_id: string | null; drone_id: string | null
  status: 'PENDING' | 'TRIGGERED' | 'SKIPPED'; reason?: string
  processed_at?: number; affected_order_id?: string; affected_drone_id?: string
}
export const faultKindLabel = { DRONE_FAILURE: '飞行中无人机故障', ROUTE_UNREACHABLE: '起飞前路线不可达' }
export const faultStatusLabel = { PENDING: '待触发', TRIGGERED: '已触发', SKIPPED: '已跳过' }
export const deliveryOrderStatusLabel = (order: Pick<RuntimeOrder, 'state' | 'late_delivered' | 'overdue'>) =>
  order.state === '已失败' ? order.state : `${order.state}${order.late_delivered ? ' · 迟到送达' : order.overdue ? ' · 已超时' : ''}`
export interface DeliveryStationSnapshot {
  id: string
  lon: number
  lat: number
  charging_slots: number
  charging_count: number
  waiting_count: number
  available_slots: number
}

export interface DeliveryRunSnapshot {
  id: string; state: 'READY' | 'RUNNING' | 'PAUSED' | 'STOPPED'; time: number
  created_at?: string; started_at?: string | null; ended_at?: string | null
  /** Missing in legacy snapshots; never infer a successful completion from STOPPED alone. */
  end_reason?: 'COMPLETED' | 'MANUAL' | null
  pending_order_count?: number
  /** Immutable dispatch leg. Only the simulation clock and checkpoints may change. */
  dispatch_snapshot?: boolean
  continuous?: ContinuousDispatch
  coordination?: CoordinationStats
  dispatch_mode?: 'reserved' | 'rolling'; dispatch?: RollingDispatch; input_events?: DeliveryInputEvent[]
  recovery?: { version: 'uncollected-recovery-v1'; max_reassignments: number; attempt_count: number }
  speed: number; revision: number; blocked: boolean; plan?: DeliveryPlan
  orders: RuntimeOrder[]
  stations?: DeliveryStationSnapshot[]
  drones: { id: string; position: DeliveryPoint; battery: number; phase: string; order_id: string | null
    fault_id?: string; faulted?: boolean; emergency_until?: number; attempt_id?: string; cargo?: CargoCustody }[]
  faults?: DeliveryFault[]
  events: { id: number; time: number; kind: string; message: string; order_id: string | null; fault_id?: string; drone_id?: string | null }[]
  zones: { id: string; x: number; y: number; half: number }[]
  metrics: { accepted: number; rejected: number; delivered: number; on_time: number; failed?: number; late_delivered?: number; overdue?: number
    average_delivery_seconds: number | null; p95_delivery_seconds: number | null; planned_distance_m: number
    attempt_failed_count?: number; reassigned_count?: number; recovered_delivered_count?: number }
  persistence?: { saved_at: string; recovered_at: string | null }
}

export interface DeliveryRunSummary {
  id: string; city_name: string; state: DeliveryRunSnapshot['state']; blocked: boolean
  end_reason?: DeliveryRunSnapshot['end_reason']
  time: number; order_count: number; delivered: number; failed?: number; late_delivered?: number
  created_at: string; saved_at: string; recovered_at: string | null
}

export const runStateLabel = { READY: '待启动', RUNNING: '运行中', PAUSED: '已暂停', STOPPED: '已结束' }

export function deliveryRunStateLabel(run: Pick<DeliveryRunSnapshot, 'state' | 'end_reason'>) {
  return run.state !== 'STOPPED' ? runStateLabel[run.state]
    : run.end_reason === 'COMPLETED' ? '自然结束' : run.end_reason === 'MANUAL' ? '手动结束' : '已结束'
}

export const shouldPollDelivery = (run: Pick<DeliveryRunSnapshot, 'state'> | null) => run?.state !== 'STOPPED'

/** Count orders, not failed attempts or both admission and recovery queue membership. */
export const undeliveredOrderCount = (run: Pick<DeliveryRunSnapshot, 'orders'>) => new Set(run.orders.filter(o =>
  o.outcome !== 'FAILED' && o.state !== '已送达' && o.state !== '已失败'
  && (o.accepted || o.dispatch_status === 'WAITING' || o.dispatch_status === 'STOPPED')).map(o => o.id)).size

export const canDispatchDeliveryOrder = (run: Pick<DeliveryRunSnapshot, 'state' | 'blocked' | 'dispatch_mode' | 'dispatch_snapshot'>) =>
  !run.dispatch_snapshot && ((run.dispatch_mode === 'rolling' && run.state === 'PAUSED') || (!run.blocked && (run.state === 'READY' || run.state === 'RUNNING')))

/** Counts describe the frozen snapshot, including paused flight positions, not real-aircraft availability. */
export function deliveryFleetSummary(run: Pick<DeliveryRunSnapshot, 'state' | 'time' | 'drones' | 'orders' | 'pending_order_count'>) {
  const flying = new Set(['前往取货', '取货中', '配送中', '交付中', '返站中'])
  const reserved = new Set(['待执行', '等待充电', '充电中', '等待错峰'])
  const counts = { active: 0, idle: 0, reserved: 0, unavailable: 0, unknown: 0, returning: 0,
    waitingOrders: 0, executingOrders: 0, unassignedOrders: 0, pendingReleases: run.pending_order_count ?? 0 }
  for (const drone of run.drones) {
    if ((run.state === 'STOPPED' && drone.order_id) || drone.faulted || drone.phase.includes('故障') || drone.phase === '已停止' || drone.phase === '航线受阻') counts.unavailable++
    else if (drone.phase === '站内待命' || drone.phase === '原地待命') counts.idle++
    else if (reserved.has(drone.phase)) counts.reserved++
    else if (flying.has(drone.phase)) { counts.active++; if (drone.phase === '返站中') counts.returning++ }
    else counts.unknown++
  }
  for (const order of run.orders) {
    if (order.dispatch_status === 'WAITING') { counts.unassignedOrders++; continue }
    if (!order.accepted || order.outcome === 'FAILED' || ['已失败', '已送达', '已停止'].includes(order.state)) continue
    if (!order.drone_id || order.start_at === null) counts.unassignedOrders++
    else if (run.state === 'READY' || order.start_at > run.time) counts.waitingOrders++
    else counts.executingOrders++
  }
  return counts
}

function validEndReason(value: object) {
  return !('end_reason' in value) || value.end_reason === null
    || value.end_reason === 'COMPLETED' || value.end_reason === 'MANUAL'
}

export type DeliveryPickKind = 'pickup' | 'dropoff' | 'zone'
export interface DeliveryMapPick { kind: DeliveryPickKind; x: number; y: number; sequence: number }

/** Same local WGS84 curvature model as city_delivery.LocalFrame. */
export function deliveryLocalPoint(lon: number, lat: number, center: DeliveryPoint): [number, number] {
  const phi = center.lat * Math.PI / 180, e2 = 6.69437999014e-3
  const denominator = 1 - e2 * Math.sin(phi) ** 2
  const north = 6378137 * (1 - e2) / denominator ** 1.5 * Math.PI / 180
  const east = 6378137 / Math.sqrt(denominator) * Math.cos(phi) * Math.PI / 180
  return [(lon - center.lon) * east, (lat - center.lat) * north]
}

function isStationSnapshot(value: unknown, continuous: boolean): value is DeliveryStationSnapshot {
  if (typeof value !== 'object' || value === null) return false

  const s = value as Record<string, unknown>
  const counts = [s.charging_slots, s.charging_count, s.waiting_count, s.available_slots]

  return typeof s.id === 'string'
    && typeof s.lon === 'number'
    && Number.isFinite(s.lon)
    && typeof s.lat === 'number'
    && Number.isFinite(s.lat)
    && counts.every(v => typeof v === 'number' && Number.isInteger(v) && v >= 0)
    // Linked runs exclude externally reserved slots. All slots can be occupied.
    && (continuous || (s.charging_slots as number) >= 1)
    && (s.charging_count as number) <= (s.charging_slots as number)
}

export function isDeliverySnapshot(value: unknown): value is DeliveryRunSnapshot {
  return typeof value === 'object' && value !== null && 'id' in value && typeof value.id === 'string'
    && 'state' in value && ['READY', 'RUNNING', 'PAUSED', 'STOPPED'].includes(String(value.state)) && validEndReason(value)
    && 'orders' in value && Array.isArray(value.orders) && 'revision' in value
    && 'drones' in value && Array.isArray(value.drones)
    && (!('dispatch_snapshot' in value) || typeof value.dispatch_snapshot === 'boolean')
    && (!('dispatch_mode' in value) || value.dispatch_mode === 'reserved' || value.dispatch_mode === 'rolling')
    && (!('dispatch' in value) || isRollingDispatch(value.dispatch))
    && (!('continuous' in value) || isContinuousDispatch(value.continuous))
    && (!('coordination' in value) || isCoordination(value.coordination))
    && (!('recovery' in value) || (typeof value.recovery === 'object' && value.recovery !== null
      && 'version' in value.recovery && value.recovery.version === 'uncollected-recovery-v1'
      && 'max_reassignments' in value.recovery && Number.isSafeInteger(value.recovery.max_reassignments)
      && Number(value.recovery.max_reassignments) >= 1 && Number(value.recovery.max_reassignments) <= 3
      && 'attempt_count' in value.recovery && Number.isSafeInteger(value.recovery.attempt_count) && Number(value.recovery.attempt_count) >= 0))
    && (!('faults' in value) || (Array.isArray(value.faults) && value.faults.every(isDeliveryFault)))
    && (
      !('stations' in value)
      || (Array.isArray(value.stations) && value.stations.every(s => isStationSnapshot(s, 'continuous' in value)))
    )
}

function isContinuousDispatch(value: unknown): value is ContinuousDispatch {
  if (typeof value !== 'object' || value === null) return false
  const c = value as Record<string, unknown>
  return (c.source === 'orders' || c.source === 'sample')
    && (c.coordinated === undefined || typeof c.coordinated === 'boolean')
    && (c.city_network === undefined || typeof c.city_network === 'boolean')
    && ['rounds', 'returned', 'charging', 'queued'].every(k => Number.isSafeInteger(c[k]) && Number(c[k]) >= 0)
    && typeof c.charge_seconds === 'number' && Number.isFinite(c.charge_seconds) && c.charge_seconds >= 0
    && (c.next_release_at === null || (typeof c.next_release_at === 'number' && Number.isFinite(c.next_release_at) && c.next_release_at >= 0))
}

function isCoordination(value: unknown): value is CoordinationStats {
  if (typeof value !== 'object' || value === null) return false
  const stats = value as Record<string, unknown>
  return ['trips', 'pooled_trips', 'pooled_orders', 'staggered_trips', 'reassigned', 'manual']
    .every(k => Number.isSafeInteger(stats[k]) && Number(stats[k]) >= 0)
    && ['saved_m', 'delay_seconds', 'flown_m', 'empty_m', 'energy_pct', 'utilization_pct']
      .every(k => typeof stats[k] === 'number' && Number.isFinite(stats[k]) && stats[k] >= 0)
}

function isRollingDispatch(value: unknown): value is RollingDispatch {
  if (typeof value !== 'object' || value === null) return false
  const d = value as Record<string, unknown>
  return d.mode === 'rolling' && ['waiting_count', 'future_count', 'assigned_unfinished_count', 'available_drone_count',
    'busy_drone_count', 'unavailable_drone_count', 'start_wait_sample_count'].every(k => typeof d[k] === 'number' && Number.isSafeInteger(d[k]) && d[k] >= 0)
    && typeof d.waiting_seconds_by_order === 'object' && d.waiting_seconds_by_order !== null
    && Object.values(d.waiting_seconds_by_order).every(v => typeof v === 'number' && Number.isFinite(v) && v >= 0)
    && (d.average_start_wait_seconds === null || (typeof d.average_start_wait_seconds === 'number' && Number.isFinite(d.average_start_wait_seconds) && d.average_start_wait_seconds >= 0))
}

function isDeliveryFault(value: unknown): value is DeliveryFault {
  if (typeof value !== 'object' || value === null) return false
  const fault = value as Record<string, unknown>
  return typeof fault.id === 'string' && fault.id.length > 0
    && (fault.kind === 'DRONE_FAILURE' || fault.kind === 'ROUTE_UNREACHABLE')
    && typeof fault.at === 'number' && Number.isFinite(fault.at) && fault.at >= 0
    && (fault.status === 'PENDING' || fault.status === 'TRIGGERED' || fault.status === 'SKIPPED')
    && ((typeof fault.order_id === 'string' && fault.drone_id === null)
      || (typeof fault.drone_id === 'string' && fault.order_id === null))
}

export function isDeliveryHistory(value: unknown): value is { runs: DeliveryRunSummary[] } {
  return typeof value === 'object' && value !== null && 'runs' in value && Array.isArray(value.runs)
    && value.runs.every(run => typeof run === 'object' && run !== null
      && typeof run.id === 'string' && typeof run.city_name === 'string' && validEndReason(run)
      && ['READY', 'RUNNING', 'PAUSED', 'STOPPED'].includes(run.state)
      && typeof run.time === 'number' && typeof run.order_count === 'number'
      && typeof run.delivered === 'number' && typeof run.saved_at === 'string')
}
