import { requestJson } from './api.ts'
import type { ScenarioDocument } from './scenarioWorkbench'

export const algorithms = ['shortest', 'nearest', 'distance_eta'] as const
export type Algorithm = typeof algorithms[number]
export const algorithmLabels: Record<Algorithm, string> = {
  shortest: '往返距离优先', nearest: '就近取货', distance_eta: '距离容差内早送达',
}
export interface BenchmarkSource { id: string; name: string; available: boolean }
export interface BenchmarkResult {
  algorithm: Algorithm; comparison_id: string; scenario_id: string; scenario_fingerprint: string; seed: number
  initial_conditions_fingerprint: string; initial_state_fingerprint: string
  runtime_version: Record<string, unknown>; policy_parameters: Record<string, unknown>
  associated_run_id: string; result_fingerprint: string; completion_status: string; warnings: string[]
  metrics: Record<string, number | null | undefined>
  orders: Array<{ id: string; accepted: boolean; drone_id?: string; [key: string]: unknown }>
  plan?: { optimized?: { jobs?: Array<Record<string, unknown>> } }
}
export interface BenchmarkComparison {
  id: string; comparison_id: string; format: string; status: string; created_at: string; error: string | null
  scenario_id: string; scenario_fingerprint: string; seed: number; runtime_version: Record<string, unknown>
  document: { schema_version: number; scenario_id: string; scenario_version: string; document: ScenarioDocument
    release_schedule: Array<{ order_id: string; released_at: number }>; fault_plan: unknown[]
    step_seconds: number; max_sim_seconds: number; simulation_start_seconds: number; distance_tolerance: number }
  result: BenchmarkResult[]
  read_validation?: { protocol_fingerprint_matches: boolean; result_fingerprints_match: boolean }
  metric_definitions?: Record<string, { unit: string }>
}
const object = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)
const number = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)

/** Stable structural equality, not a substitute for the stored SHA-256. */
export function canonical(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(canonical).join(',')}]`
  if (object(v)) return `{${Object.keys(v).sort().map(k => `${JSON.stringify(k)}:${canonical(v[k])}`).join(',')}}`
  return JSON.stringify(v) ?? 'undefined'
}

export function isBenchmarkComparison(v: unknown): v is BenchmarkComparison {
  return object(v) && typeof v.id === 'string' && typeof v.status === 'string' && typeof v.scenario_id === 'string'
    && typeof v.scenario_fingerprint === 'string' && number(v.seed) && object(v.document) && object(v.document.document)
    && typeof v.document.document.name === 'string' && Array.isArray(v.document.document.orders)
    && object(v.runtime_version) && Array.isArray(v.result)
    && v.result.every(r => object(r) && typeof r.algorithm === 'string' && object(r.metrics)
      && typeof r.associated_run_id === 'string' && typeof r.result_fingerprint === 'string')
}

export async function benchmarkSources(signal?: AbortSignal): Promise<BenchmarkSource[]> {
  const v = await requestJson('/api/delivery/benchmarks/sources', { signal })
  if (!object(v) || !Array.isArray(v.sources) || !v.sources.every(s => object(s)
    && typeof s.id === 'string' && typeof s.name === 'string' && typeof s.available === 'boolean')) throw new Error('档案来源格式无效')
  return v.sources as BenchmarkSource[]
}

/** GET only. Bounded parallel detail reads; never creates or advances a run. */
export async function loadComparisons(source: string, signal?: AbortSignal): Promise<BenchmarkComparison[]> {
  const query = `?source=${encodeURIComponent(source)}`
  const list = await requestJson(`/api/delivery/benchmarks${query}`, { signal })
  if (!object(list) || !Array.isArray(list.comparisons) || list.comparisons.length > 100
    || !list.comparisons.every(r => object(r) && typeof r.id === 'string')) throw new Error('比较列表格式无效')
  const results: BenchmarkComparison[] = []
  for (let i = 0; i < list.comparisons.length; i += 4) {
    const batch = await Promise.all(list.comparisons.slice(i, i + 4).map(async r => {
      const data = await requestJson(`/api/delivery/benchmarks/${encodeURIComponent(r.id)}${query}&validate=true`, { signal })
      if (!isBenchmarkComparison(data) || data.id !== r.id) throw new Error('比较详情格式或编号不匹配')
      return data
    }))
    results.push(...batch)
  }
  return results.sort((a, b) => a.document.document.name.localeCompare(b.document.document.name)
    || a.seed - b.seed || a.created_at.localeCompare(b.created_at))
}

/** Fail closed: missing evidence is not evidence of fair conditions. */
export function comparisonIssues(c: BenchmarkComparison): string[] {
  const issues: string[] = []
  if (c.read_validation?.protocol_fingerprint_matches !== true || c.read_validation?.result_fingerprints_match !== true) issues.push('冻结协议或原始结果指纹未通过只读核验')
  if (c.format !== 'delivery-comparison-v1' || c.status !== 'FINISHED') issues.push('比较未完整结束或协议版本不受支持')
  if (!c.document || c.document.schema_version !== 1 || c.document.scenario_version !== 'delivery-scenario-v1'
    || c.document.scenario_id !== c.scenario_id || c.document.document.seed !== c.seed
    || !Array.isArray(c.document.release_schedule) || !Array.isArray(c.document.fault_plan)
    || !number(c.document.step_seconds) || !number(c.document.max_sim_seconds)) issues.push('场景、种子或实验协议不完整/不一致')
  if (!c.runtime_version.runtime_source_sha256 || !c.runtime_version.engine) issues.push('缺少软件版本证据')
  for (const [key, unit] of [['delivered_count', 'orders'], ['executed_horizontal_distance_m', 'm'],
    ['average_delivery_seconds', 'simulation_seconds'], ['p95_delivery_seconds', 'simulation_seconds'],
    ['simulation_end_time_seconds', 'simulation_seconds'], ['on_time_rate_all', 'ratio_0_to_1']]) {
    if (c.metric_definitions?.[key]?.unit !== unit) issues.push('指标单位缺失或与当前协议不一致')
  }
  if (c.result.length !== 3 || algorithms.some(a => c.result.filter(r => r.algorithm === a).length !== 1)) issues.push('未包含三种策略的唯一结果')
  for (const r of c.result) {
    if (r.comparison_id !== c.id || c.comparison_id !== c.id || r.scenario_id !== c.scenario_id
      || r.scenario_fingerprint !== c.scenario_fingerprint || r.seed !== c.seed) issues.push('子运行与比较的场景指纹、种子或编号不一致')
    if (!r.initial_conditions_fingerprint || !r.initial_state_fingerprint
      || r.initial_conditions_fingerprint !== c.result[0]?.initial_conditions_fingerprint
      || r.initial_state_fingerprint !== c.result[0]?.initial_state_fingerprint) issues.push('缺少一致的初始条件/实际机队状态证据')
    if (canonical(r.runtime_version) !== canonical(c.runtime_version)) issues.push('子运行的软件版本不同')
    const expected = r.algorithm === 'distance_eta' ? { distance_tolerance: c.document.distance_tolerance } : {}
    if (canonical(r.policy_parameters) !== canonical(expected)) issues.push('策略参数与冻结协议不一致')
    if (r.metrics.order_count !== c.document.document.orders?.length) issues.push('订单数量与冻结场景不一致')
  }
  return [...new Set(issues)]
}

export const scenarioName = (c: BenchmarkComparison) => c.document.document.name
const sceneLabels: Record<string, string> = { small: '小规模 · 基础配送', medium: '中规模 · 连续订单', complex: '复杂场景 · 时限与故障' }
export const scenarioLabel = (name: string) => sceneLabels[name.replace(/配送实验$/, '')] ?? name
export function filterComparisons(records: BenchmarkComparison[], scene: string, seed: string) {
  return records.filter(c => (!scene || scenarioName(c) === scene) && (!seed || String(c.seed) === seed))
}

export function repeatKey(c: BenchmarkComparison): string {
  return canonical({ scene: c.scenario_id, fingerprint: c.scenario_fingerprint, seed: c.seed,
    protocol: c.document, runtime: c.runtime_version,
    policies: c.result.map(r => [r.algorithm, r.policy_parameters]).sort((a, b) => String(a[0]).localeCompare(String(b[0]))) })
}
export function repeatAnalysis(records: BenchmarkComparison[], selected: BenchmarkComparison) {
  const key = repeatKey(selected)
  const matched = records.filter(c => repeatKey(c) === key && comparisonIssues(c).length === 0)
  const sameResults = matched.length > 0 && algorithms.every(a => new Set(matched.map(c =>
    c.result.find(r => r.algorithm === a)?.result_fingerprint)).size === 1)
  return { records: matched, independentSeeds: new Set(matched.map(c => c.seed)).size, sameResults,
    excluded: records.filter(c => scenarioName(c) === scenarioName(selected) && c.seed === selected.seed
      && (repeatKey(c) !== key || comparisonIssues(c).length > 0)).length }
}

export function metricValue(result: BenchmarkResult, key: string): number | null {
  if (key === 'simulation_end_time_seconds' && !['COMPLETED', 'EMPTY'].includes(result.completion_status)) return null
  const value = result.metrics[key]
  return number(value) && value >= 0 ? value : null
}
export function metricText(value: number | null | undefined, unit: 'count' | 'minutes' | 'km' | 'percent'): string {
  if (!number(value) || value < 0) return 'N/A'
  if (unit === 'count') return String(value)
  return (value / (unit === 'minutes' ? 60 : unit === 'km' ? 1000 : .01)).toFixed(unit === 'km' ? 3 : 2) + (unit === 'percent' ? '%' : '')
}
const completionLabels: Record<string, string> = { COMPLETED: '自然完成', TIME_LIMIT: '达到时限', EMPTY: '空场景' }
export const completionLabel = (state: string) => completionLabels[state] ?? '未完成'

const displayedMetrics = ['delivered_count', 'rejected_count', 'failed_count', 'on_time_rate_all',
  'on_time_rate_accepted', 'on_time_rate_delivered', 'average_delivery_seconds', 'p95_delivery_seconds',
  'executed_horizontal_distance_m', 'simulation_end_time_seconds']

export function strategyObservation(c: BenchmarkComparison): { kind: string; text: string } {
  const a = c.result.find(r => r.algorithm === 'shortest'), b = c.result.find(r => r.algorithm === 'distance_eta')
  if (!a || !b || comparisonIssues(c).length) return { kind: 'unknown', text: '缺少可比的完整结果，暂时无法判断两种策略的一致性。' }
  if (!displayedMetrics.every(k => metricValue(a, k) !== null && metricValue(b, k) !== null)) return { kind: 'unknown', text: '存在缺失或未完成指标，暂时无法判断展示指标是否完全一致。' }
  if (!displayedMetrics.every(k => metricValue(a, k) === metricValue(b, k))) return { kind: 'different', text: 'shortest 与 distance_eta 的展示指标存在差异；请结合逐单结果评估取舍。' }
  const decisions = (r: BenchmarkResult): unknown[] | null => {
    const jobs = r.plan?.optimized?.jobs
    if (!Array.isArray(r.orders) || !Array.isArray(jobs)) return null
    const result = []
    for (const o of [...r.orders].sort((x, y) => x.id.localeCompare(y.id))) {
      if (typeof o.accepted !== 'boolean') return null
      const job = jobs.find(j => j.id === o.id)
      if (o.accepted && (!o.drone_id || !job || job.drone_id !== o.drone_id || !Array.isArray(job.timeline)
        || !job.timeline.length || !job.timeline.every(p => object(p) && ['time', 'lon', 'lat', 'alt'].every(k => number(p[k])))
        || !['start', 'pickup_at', 'depart_at', 'delivered_at', 'return_at'].every(k => number(job[k])))) return null
      result.push({ id: o.id, accepted: o.accepted, drone: o.drone_id ?? null,
        job: job ? Object.fromEntries(['drone_id', 'start', 'pickup_at', 'depart_at', 'delivered_at', 'return_at', 'timeline',
          'cancelled_at', 'flight_ended_at', 'fault_id'].map(k => [k, job[k]])) : null })
    }
    return result
  }
  const da = decisions(a), db = decisions(b)
  if (da === null || db === null) return { kind: 'unknown', text: '展示指标一致；缺少完整逐单分配或航线证据，暂时无法判断决策是否相同。' }
  return canonical(da) === canonical(db)
    ? { kind: 'same-decisions', text: `展示指标一致；已核对 ${a.orders.length} 单的受理/拒单、机队分配、任务时序和已保存航线，决策记录也一致。不能据此断言两种策略等价或普遍最优。` }
    : { kind: 'same-metrics', text: '展示指标一致，但逐单分配、时序或航线不同；只是最终指标相同。' }
}
