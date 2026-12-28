import { isDeliverySnapshot, type DeliveryRunSnapshot, type DeliveryRunSummary } from './deliveryRuntime.ts'
import { validOptimization, type OptimizationStats } from './cityAirways.ts'

export interface ExperimentHistorySummary extends DeliveryRunSummary {
  dispatch_snapshot?: boolean
  continuous?: boolean
  coordinated?: boolean
  city_network?: boolean
  optimization?: OptimizationStats
  method: string; algorithm_version: string; started_at: string | null; ended_at: string | null; legacy: boolean
  metrics: { accepted: number; delivered: number; failed: number; rejected: number; on_time: number; late_delivered: number; overdue?: number }
}
export interface ExperimentHistoryDetail extends ExperimentHistorySummary {
  snapshot: DeliveryRunSnapshot
  events: DeliveryRunSnapshot['events']; faults: NonNullable<DeliveryRunSnapshot['faults']>; event_count: number
  recording: { version: number; origin: string; frame_count: number; start_time: number | null; end_time: number | null
    sample_interval_seconds: number; has_earlier_gap: boolean; last_seq?: number; last_event_id?: number }
}
export interface ExperimentHistoryList { runs: ExperimentHistorySummary[]; total: number; limit: number; offset: number }

export function historyAlgorithmLabel(method: string, frozen = false, continuous = false, coordinated = false, cityNetwork = false) {
  if (frozen) return '调度快照 · 到站结束'
  if (cityNetwork) return '城市航网 · 协同调度'
  const strategy = ({ shortest: '最短往返距离', nearest: '最近取货点', distance_eta: '距离与送达时间优化' } as Record<string, string>)[method] ?? method
  return coordinated ? '协同调度 · ' + strategy : continuous ? '连续调度 · ' + strategy : strategy
}
export function historyTime(value: string | null | undefined) {
  if (!value) return '未记录'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '未记录' : date.toLocaleString('zh-CN', { hour12: false })
}
function isObject(value: unknown): value is Record<string, unknown> { return typeof value === 'object' && value !== null }
const count = (value: unknown) => typeof value === 'number' && Number.isInteger(value) && value >= 0
function isSummary(value: unknown): value is ExperimentHistorySummary {
  if (!isObject(value) || !isObject(value.metrics)) return false
  return typeof value.id === 'string' && typeof value.city_name === 'string'
    && (value.coordinated === undefined || typeof value.coordinated === 'boolean')
    && (value.city_network === undefined || typeof value.city_network === 'boolean')
    && (value.optimization === undefined || validOptimization(value.optimization as OptimizationStats))
    && ['READY', 'RUNNING', 'PAUSED', 'STOPPED'].includes(String(value.state))
    && (value.end_reason === undefined || value.end_reason === null || value.end_reason === 'MANUAL' || value.end_reason === 'COMPLETED')
    && typeof value.created_at === 'string' && typeof value.saved_at === 'string'
    && (value.started_at === null || typeof value.started_at === 'string')
    && (value.ended_at === null || typeof value.ended_at === 'string')
    && typeof value.method === 'string' && typeof value.algorithm_version === 'string' && typeof value.legacy === 'boolean'
    && count(value.order_count) && ['accepted', 'delivered', 'failed', 'rejected', 'on_time', 'late_delivered'].every(key => count((value.metrics as Record<string, unknown>)[key]))
}
export function isExperimentHistoryList(value: unknown): value is ExperimentHistoryList {
  return isObject(value) && Array.isArray(value.runs) && value.runs.every(isSummary)
    && count(value.total) && count(value.limit) && count(value.offset)
}
export function isExperimentHistoryDetail(value: unknown): value is ExperimentHistoryDetail {
  if (!isSummary(value) || !isObject(value) || !isObject(value.recording)) return false
  const recording = value.recording
  return isDeliverySnapshot(value.snapshot) && value.snapshot.id === value.id
    && Array.isArray(value.events) && value.events.every(event => isObject(event) && count(event.id) && typeof event.message === 'string' && typeof event.time === 'number' && Number.isFinite(event.time))
    && Array.isArray(value.faults) && isDeliverySnapshot({ ...value.snapshot, faults: value.faults }) && count(value.event_count)
    && count(recording.frame_count) && recording.version === 1 && typeof recording.origin === 'string'
    && (recording.last_seq === undefined || count(recording.last_seq)) && (recording.last_event_id === undefined || count(recording.last_event_id))
    && typeof recording.has_earlier_gap === 'boolean' && typeof recording.sample_interval_seconds === 'number' && recording.sample_interval_seconds >= 5
    && [recording.start_time, recording.end_time].every(time => time === null || (typeof time === 'number' && Number.isFinite(time) && time >= 0))
}
