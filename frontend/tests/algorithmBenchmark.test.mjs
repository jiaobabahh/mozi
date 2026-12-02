import assert from 'node:assert/strict'
import { test } from 'node:test'
import { algorithms, comparisonIssues, filterComparisons, repeatAnalysis, repeatKey, metricText,
  metricValue, strategyObservation, loadComparisons, benchmarkSources } from '../src/services/algorithmBenchmark.ts'

// Test fixtures only. The production dashboard always reads archived API data.
function comparison(id = 'compare-1', seed = 42) {
  const runtime = { engine: 'delivery-benchmark-v1', runtime_source_sha256: 'version-1', python: '3.11.9' }
  const metrics = { order_count: 2, accepted_count: 2, delivered_count: 1, rejected_count: 0,
    failed_count: 1, late_delivered_count: 1, on_time_count: 0, on_time_rate_all: 0,
    on_time_rate_accepted: 0, on_time_rate_delivered: 0, average_delivery_seconds: 120.123,
    p95_delivery_seconds: 180.5, executed_horizontal_distance_m: 1234.56, simulation_end_time_seconds: 240 }
  return { id, comparison_id: id, format: 'delivery-comparison-v1', status: 'FINISHED', seed,
    scenario_id: 'scene-1', scenario_fingerprint: 'scene-hash', runtime_version: runtime, created_at: '2026-10-25T00:00:00Z',
    read_validation: { protocol_fingerprint_matches: true, result_fingerprints_match: true },
    metric_definitions: Object.fromEntries([['delivered_count', 'orders'], ['executed_horizontal_distance_m', 'm'],
      ['average_delivery_seconds', 'simulation_seconds'], ['p95_delivery_seconds', 'simulation_seconds'],
      ['simulation_end_time_seconds', 'simulation_seconds'], ['on_time_rate_all', 'ratio_0_to_1']].map(([key, unit]) => [key, { unit }])),
    document: { schema_version: 1, scenario_id: 'scene-1', scenario_version: 'delivery-scenario-v1',
      document: { name: 'small', seed, orders: [{ id: 'O1' }, { id: 'O2' }] }, release_schedule: [], fault_plan: [],
      step_seconds: 5, max_sim_seconds: 3600, simulation_start_seconds: 0, distance_tolerance: .05 },
    result: algorithms.map(algorithm => ({ algorithm, comparison_id: id, scenario_id: 'scene-1', scenario_fingerprint: 'scene-hash', seed,
      initial_conditions_fingerprint: 'conditions', initial_state_fingerprint: 'actual-scene', runtime_version: structuredClone(runtime),
      policy_parameters: algorithm === 'distance_eta' ? { distance_tolerance: .05 } : {}, associated_run_id: `${id}-${algorithm}`,
      completion_status: 'COMPLETED', result_fingerprint: `behavior-${algorithm}`, metrics: structuredClone(metrics),
      orders: [{ id: 'O1', accepted: true, drone_id: 'D1' }, { id: 'O2', accepted: true, drone_id: 'D2' }],
      plan: { optimized: { jobs: ['O1', 'O2'].map((id, i) => ({ id, drone_id: `D${i + 1}`, start: 0, pickup_at: 30, depart_at: 60, delivered_at: 120, return_at: 240, timeline: [{ time: 0, lon: 114, lat: 22, alt: 120 }, { time: 240, lon: 114.01, lat: 22, alt: 120 }] })) } }, warnings: [] })),
  }
}

test('three strategies preserve actual failure rejection and late counts without merging', () => {
  const c = comparison()
  assert.deepEqual(comparisonIssues(c), [])
  assert.deepEqual(c.result.map(r => r.algorithm), ['shortest', 'nearest', 'distance_eta'])
  assert.equal(metricValue(c.result[0], 'delivered_count'), 1)
  assert.equal(metricValue(c.result[0], 'failed_count'), 1)
  assert.equal(metricValue(c.result[0], 'rejected_count'), 0)
  assert.equal(metricValue(c.result[0], 'late_delivered_count'), 1)
})

test('scene and seed filters never return other conditions', () => {
  const a = comparison(), b = comparison('second', 43), c = comparison('third')
  c.document.document.name = 'medium'
  assert.deepEqual(filterComparisons([a, b, c], 'small', '42'), [a])
  assert.deepEqual(filterComparisons([a, b, c], 'small', ''), [a, b])
})

test('deterministic repeats count as one seed and keep their individual IDs', () => {
  const a = comparison(), b = comparison('repeat'), anotherSeed = comparison('seed43', 43)
  const analysis = repeatAnalysis([a, b, anotherSeed], a)
  assert.equal(analysis.records.length, 2)
  assert.equal(analysis.independentSeeds, 1)
  assert.equal(analysis.sameResults, true)
  assert.notEqual(a.result[0].associated_run_id, b.result[0].associated_run_id)
})

test('different protocol runtime policy and scene versions do not form a repeat group', () => {
  const original = comparison()
  for (const change of [c => { c.document.step_seconds = 10 }, c => { c.document.fault_plan = [{ at: 10 }] },
    c => { c.runtime_version.runtime_source_sha256 = 'version-2' }, c => { c.scenario_fingerprint = 'other' },
    c => { c.result[2].policy_parameters.distance_tolerance = .1 }]) {
    const other = structuredClone(original); other.id = 'other'; change(other)
    assert.notEqual(repeatKey(original), repeatKey(other))
    assert.equal(repeatAnalysis([original, other], original).records.length, 1)
  }
})

test('mismatched conditions or missing cryptographic evidence stop chart comparison', () => {
  for (const change of [c => { c.result[1].seed = 43 }, c => { c.result[1].scenario_fingerprint = 'bad' },
    c => { c.result[1].initial_state_fingerprint = 'other' }, c => { c.result[1].runtime_version = {} },
    c => { c.read_validation.protocol_fingerprint_matches = false }, c => { c.metric_definitions.average_delivery_seconds.unit = 'minutes' },
    c => { c.status = 'INTERRUPTED' }, c => { c.result.pop() }]) {
    const value = comparison(); change(value)
    assert.ok(comparisonIssues(value).length > 0)
  }
})

test('zero null missing and incomplete are distinct and display correct units and precision', () => {
  assert.equal(metricText(0, 'count'), '0')
  assert.equal(metricText(0, 'minutes'), '0.00')
  assert.equal(metricText(null, 'minutes'), 'N/A')
  assert.equal(metricText(undefined, 'km'), 'N/A')
  assert.equal(metricText(NaN, 'count'), 'N/A')
  assert.equal(metricText(123.456, 'minutes'), '2.06')
  assert.equal(metricText(1234.56, 'km'), '1.235')
  assert.equal(metricText(.4166667, 'percent'), '41.67%')
  const r = comparison().result[0]; r.completion_status = 'TIME_LIMIT'
  assert.equal(metricValue(r, 'simulation_end_time_seconds'), null)
  assert.equal(metricValue(r, 'delivered_count'), 1)
})

test('identical shown metrics are checked against actual allocation timing and route records', () => {
  const value = comparison()
  assert.equal(strategyObservation(value).kind, 'same-decisions')
  value.result[2].orders[0].drone_id = 'D3'
  value.result[2].plan.optimized.jobs[0].drone_id = 'D3'
  assert.equal(strategyObservation(value).kind, 'same-metrics')
  value.result[2].plan = undefined
  assert.equal(strategyObservation(value).kind, 'unknown')
})

test('missing decision evidence never becomes an assertion that algorithms chose the same decisions', () => {
  const c = comparison()
  c.result[2].plan.optimized.jobs[0].timeline = []
  assert.equal(strategyObservation(c).kind, 'unknown')
  c.result[2].plan.optimized.jobs = []
  assert.equal(strategyObservation(c).kind, 'unknown')
  c.result[2].metrics.average_delivery_seconds = null
  assert.equal(strategyObservation(c).kind, 'unknown')
})

test('repeated results with different fingerprints are reported instead of averaged away', () => {
  const a = comparison(), b = comparison('repeat')
  b.result[0].result_fingerprint = 'changed'
  assert.equal(repeatAnalysis([a, b], a).sameResults, false)
})

test('archived fetches only use GET and bind details to IDs and explicit source', async () => {
  const calls = [], oldFetch = globalThis.fetch
  globalThis.fetch = async (url, options) => {
    calls.push({ url, method: options.method ?? 'GET' })
    const body = url.endsWith('/sources') ? { sources: [{ id: 'workspace', name: '工作台', available: true }] }
      : url.includes('/compare-1?') ? comparison() : { comparisons: [{ id: 'compare-1' }] }
    return new Response(JSON.stringify(body), { status: 200 })
  }
  try {
    assert.equal((await benchmarkSources()).length, 1)
    assert.equal((await loadComparisons('workspace')).length, 1)
    assert.ok(calls.every(c => c.method === 'GET'))
    assert.ok(calls[2].url.includes('source=workspace&validate=true'))
  } finally { globalThis.fetch = oldFetch }
})

test('mismatched archive IDs are rejected rather than mixing datasets', async () => {
  const oldFetch = globalThis.fetch
  globalThis.fetch = async url => new Response(JSON.stringify(url.includes('/compare-1?')
    ? comparison('different') : { comparisons: [{ id: 'compare-1' }] }), { status: 200 })
  try { await assert.rejects(loadComparisons('workspace'), /编号不匹配/) }
  finally { globalThis.fetch = oldFetch }
})

test('empty and all-rejected samples keep true zero outcomes and unavailable durations', () => {
  const result = comparison().result[0]
  result.completion_status = 'EMPTY'
  Object.assign(result.metrics, { delivered_count: 0, rejected_count: 0, failed_count: 0,
    simulation_end_time_seconds: 0, average_delivery_seconds: null, p95_delivery_seconds: null,
    on_time_rate_all: null, on_time_rate_accepted: null })
  assert.equal(metricText(metricValue(result, 'simulation_end_time_seconds'), 'minutes'), '0.00')
  assert.equal(metricText(metricValue(result, 'average_delivery_seconds'), 'minutes'), 'N/A')
  result.completion_status = 'COMPLETED'
  result.metrics.rejected_count = 2
  result.metrics.on_time_rate_all = 0
  assert.equal(metricText(metricValue(result, 'rejected_count'), 'count'), '2')
  assert.equal(metricText(metricValue(result, 'on_time_rate_all'), 'percent'), '0.00%')
  assert.equal(metricText(metricValue(result, 'on_time_rate_accepted'), 'percent'), 'N/A')
})

test('an aborted source load never yields a usable comparison', async () => {
  const oldFetch = globalThis.fetch
  globalThis.fetch = async (_url, options) => {
    if (options.signal.aborted) throw new DOMException('Cancelled', 'AbortError')
    throw new Error('Test expected an aborted request')
  }
  const controller = new AbortController(); controller.abort()
  try { await assert.rejects(loadComparisons('workspace', controller.signal), { name: 'AbortError' }) }
  finally { globalThis.fetch = oldFetch }
})
