import { simulationFetch } from './platformTransport.ts'
import { replayMeasure } from './replayMeasurements.ts'
export interface ProximityEvent {
  id: string; pair: [string, string]; start: number; end: number
  minimum: { time: number; horizontal_m: number; vertical_m: number; distance_3d_m: number
    a: { enu_m: number[]; brackets: unknown[] }; b: { enu_m: number[]; brackets: unknown[] } }
}
export interface ConflictResult {
  analysis_id: string; analysis_version: string; input_fingerprint: string
  config: { origin_lon: number; origin_lat: number; origin_height_m: number; horizontal_m: number; vertical_m: number }
  events: ProximityEvent[]; unknown: { pair: string[]; start: number; end: number; reasons: string[] }[]
  stats: { unknown_pair_seconds: number; known_pair_seconds: number }
}
export interface ConflictResponse { status: 'analyzed' | 'not_analyzed'; run_id: string; synthetic?: boolean; result?: ConflictResult }
export function geometry(event: ProximityEvent | null) {
  if (!event) return null
  const { a, b } = event.minimum
  return [a, b].every(p => p?.enu_m?.length === 3 && p.enu_m.every(Number.isFinite) && p.brackets?.length)
    ? [a.enu_m, b.enu_m] : null
}
export function analysisPage<T>(items: T[], page: number, size = 25) {
  const pages = Math.max(1, Math.ceil(items.length / size)), index = Math.max(0, Math.min(pages - 1, page))
  return { items: items.slice(index * size, (index + 1) * size), pages, index }
}
export async function loadConflict(runId: string, signal?: AbortSignal): Promise<ConflictResponse> {
  const response = await simulationFetch(`/api/delivery/history/${encodeURIComponent(runId)}/conflicts`, { signal, cache: 'no-store' })
  if (!response.ok) throw new Error('冲突分析失败或与历史档案不匹配；请检查分析文件')
  const decodeStarted = performance.now()
  const value = await response.json() as ConflictResponse
  if (value.run_id !== runId || !['analyzed', 'not_analyzed'].includes(value.status)) throw new Error('分析实验 ID 不匹配')
  if (value.status === 'analyzed' && (!value.result || !Array.isArray(value.result.events) || !Array.isArray(value.result.unknown))) throw new Error('冲突分析格式错误')
  if (value.result) value.result.events = [...value.result.events].sort((a, b) => a.start - b.start || a.id.localeCompare(b.id))
  replayMeasure('conflict-decode-index', decodeStarted)
  return value
}
