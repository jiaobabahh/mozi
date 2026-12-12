import type { DeliveryPlan } from './deliveryPlayback'
import type { RuntimeOrder, DeliveryRunSnapshot } from './deliveryRuntime'

// Kept in agreement with the scenario protocol by a cross-layer contract test.
export const MAX_DELIVERY_DRONES = 20

export type LocalPoint = [number, number]
export interface ScenarioStation { id: string; name: string; x: number; y: number; charging_slots?: number }
// Default mirrors Station in delivery_scenarios. Do not insert it into a legacy document.
export const chargingSlots = (station: ScenarioStation) => station.charging_slots ?? 16
export interface ScenarioDrone { id: string; station_id: string; speed_mps: number; capacity_kg: number; battery_percent: number }
export interface ScenarioOrder { id: string; pickup: LocalPoint; dropoff: LocalPoint; payload_kg: number; deadline_minutes: number }
export interface ScenarioObstacle { id: string; x: number; y: number; half_x: number; half_y: number }
export interface ScenarioDocument {
  format: 'delivery-scenario-v1'; name: string; city_name: string; center: { lon: number; lat: number }; seed: number
  stations: ScenarioStation[]; drones: ScenarioDrone[]; orders: ScenarioOrder[]; obstacles: ScenarioObstacle[]
  parameters: { source: '仿真假设'; drain_percent_per_km: number; reserve_percent: number
    charge_percent_per_second: number; service_seconds: number; safety_margin_m: number }
}
export interface SavedScenario { id: string; name: string; city_name: string; created_at: string
  input_fingerprint: string; parent_id: string | null; document: ScenarioDocument }
export type ScenarioTarget = { kind: 'station' | 'pickup' | 'dropoff' | 'obstacle'; id: string }
export type DispatchStrategy = 'shortest' | 'nearest' | 'distance_eta'
export interface StrategyResult { strategy: DispatchStrategy; distance_tolerance?: number; orders: RuntimeOrder[]; plan: DeliveryPlan
  metrics: DeliveryRunSnapshot['metrics'] & { order_count: number; average_wait_seconds: number | null
    on_time_rate_all: number | null; on_time_rate_accepted: number | null } }
export interface ScenarioExperiment { id: string; name: string; scenario_id: string; input_fingerprint: string
  include_distance_eta?: boolean; distance_tolerance?: number
  created_at: string; status: 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'INTERRUPTED'; error: string | null
  result: { format: string; document: ScenarioDocument; algorithm_version: string; strategies: StrategyResult[] } | null }

export const strategyNames = { shortest: '完整往返距离优先', nearest: '就近取货派单', distance_eta: '距离容差内早送达' }
export const experimentStates = { PENDING: '等待计算', RUNNING: '正在比较', SUCCEEDED: '已完成', FAILED: '计算失败', INTERRUPTED: '已中断' }
export const minutes = (value: number | null) => value === null ? '—' : `${(value / 60).toFixed(2)} 分钟`
export const percent = (value: number | null) => value === null ? '—' : `${(value * 100).toFixed(1)}%`
export const scenarioSignature = (doc: ScenarioDocument) => JSON.stringify(doc)
export function targetPosition(doc: ScenarioDocument, target: ScenarioTarget): LocalPoint | null {
  if (target.kind === 'station') { const item = doc.stations.find(s => s.id === target.id); return item ? [item.x, item.y] : null }
  if (target.kind === 'obstacle') { const item = doc.obstacles.find(s => s.id === target.id); return item ? [item.x, item.y] : null }
  const item = doc.orders.find(order => order.id === target.id)
  return item ? item[target.kind] : null
}
export function geometryError(doc: ScenarioDocument): string | null {
  if (doc.stations.some(s => s.charging_slots !== undefined &&
    (!Number.isInteger(s.charging_slots) || s.charging_slots < 1 || s.charging_slots > 16))) return '每站共享充电位须为 1–16 的整数'
  if (doc.drones.length < 1 || doc.drones.length > MAX_DELIVERY_DRONES) return `机队数量须为 1–${MAX_DELIVERY_DRONES} 架`
  if (!Number.isFinite(doc.center.lon) || !Number.isFinite(doc.center.lat) || doc.center.lon < 73 || doc.center.lon > 135 || doc.center.lat < 18 || doc.center.lat > 54) return '城市中心经度应为 73–135，纬度应为 18–54'
  const inRange = (values: number[]) => values.every(value => Number.isFinite(value) && Math.abs(value) <= 10000)
  if (doc.stations.some(item => !inRange([item.x, item.y]))) return '站点必须位于城市中心 ±10 公里范围内'
  if (doc.orders.some(item => !inRange([...item.pickup, ...item.dropoff]))) return '取送点必须位于城市中心 ±10 公里范围内'
  if (doc.obstacles.some(item => !inRange([item.x - item.half_x, item.x + item.half_x, item.y - item.half_y, item.y + item.half_y])
    || ![item.half_x, item.half_y].every(value => Number.isFinite(value) && value >= 10 && value <= 2000))) return '障碍半边长须为 10–2000 米，且边界不得超出 ±10 公里'
  return null
}
export function moveTarget(doc: ScenarioDocument, target: ScenarioTarget, point: LocalPoint): ScenarioDocument {
  const next = structuredClone(doc)
  if (target.kind === 'station' || target.kind === 'obstacle') {
    const item = next[target.kind === 'station' ? 'stations' : 'obstacles'].find(entry => entry.id === target.id)
    if (item) [item.x, item.y] = point
  } else {
    const item = next.orders.find(entry => entry.id === target.id)
    if (item) item[target.kind] = point
  }
  return next
}
export function resizeObstacle(doc: ScenarioDocument, id: string, corner: number, point: LocalPoint): ScenarioDocument {
  const next = structuredClone(doc), item = next.obstacles.find(entry => entry.id === id)
  if (!item) return next
  const opposite: LocalPoint = [item.x + (corner === 0 || corner === 3 ? 1 : -1) * item.half_x,
    item.y + (corner < 2 ? 1 : -1) * item.half_y]
  item.x = (point[0] + opposite[0]) / 2; item.y = (point[1] + opposite[1]) / 2
  item.half_x = Math.abs(point[0] - opposite[0]) / 2; item.half_y = Math.abs(point[1] - opposite[1]) / 2
  return next
}
export function playbackState(job: DeliveryPlan['optimized']['jobs'][number], time: number) {
  if (time < job.start && job.charge_seconds > 0 && time >= job.start - job.charge_seconds) return '充电中'
  return time < job.start ? '待执行' : time < job.pickup_at ? '前往取货' : time < job.depart_at ? '取货中'
    : time < job.delivered_at - 30 ? '配送中' : time < job.delivered_at ? '交付中' : time < job.return_at ? '已送达 · 返站中' : '已送达 · 已返站'
}
export function downloadFile(name: string, value: string, type: string) {
  const url = URL.createObjectURL(new Blob([value], { type }))
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = name; anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
export function experimentCsv(item: ScenarioExperiment) {
  const cell = (value: unknown) => {
    const raw = String(value ?? ''), safe = typeof value === 'string' && /^[=+@-]/.test(raw) ? `'${raw}` : raw
    return `"${safe.replaceAll('"', '""')}"`
  }
  const rows: unknown[][] = [['实验编号', '场景版本', '输入指纹', '派单策略', '仿真送达', '未派出', '准时率_全部订单', '准时率_已受理', '往返航程米', '平均等待秒', '平均送达秒', 'P95送达秒', '算法版本', '距离容差比例']]
  for (const strategy of item.result?.strategies ?? []) {
    const m = strategy.metrics
    rows.push([item.id, item.scenario_id, item.input_fingerprint, strategyNames[strategy.strategy], m.delivered, m.rejected,
      m.on_time_rate_all, m.on_time_rate_accepted, m.planned_distance_m, m.average_wait_seconds, m.average_delivery_seconds, m.p95_delivery_seconds,
      item.result?.algorithm_version, strategy.distance_tolerance])
  }
  if (item.result?.document?.stations) {
    rows.push([], ['站点编号', '站点名称', '共享充电位'])
    for (const station of item.result.document.stations) rows.push([station.id, station.name, chargingSlots(station)])
  }
  rows.push([], ['逐单比较', '订单编号', '派单策略', '是否受理', '飞行器', '等待秒', '预计送达秒', '派单或拒单原因'])
  for (const strategy of item.result?.strategies ?? []) for (const order of strategy.orders) {
    rows.push(['', order.id, strategyNames[strategy.strategy], order.accepted ? '已受理' : '未派出', order.drone_id,
      order.start_at, order.estimated_delivery_at, order.explanation])
  }
  return '\ufeff' + rows.map(row => row.map(cell).join(',')).join('\r\n')
}

/** 修正浏览器回放滑块终点的浮点数精度误差 */
export function normalizeReplayTime(
  value: number,
  maxTime: number
): number {
  return Math.abs(maxTime - value) < 1e-9
    ? maxTime
    : value
}

/** 判断回放是否应该自动停止 */
export function shouldStopReplay(
  playing: boolean,
  time: number,
  maxTime: number
): boolean {
  return playing && time >= maxTime
}
