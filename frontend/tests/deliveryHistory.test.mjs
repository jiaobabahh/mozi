import assert from 'node:assert/strict'
import { test } from 'node:test'
import { historyAlgorithmLabel, historyTime, isExperimentHistoryList, isExperimentHistoryDetail } from '../src/services/deliveryHistory.ts'

const summary = { id: 'run-1', city_name: '深圳', state: 'STOPPED', end_reason: 'COMPLETED',
  created_at: '2026-10-24T00:00:00Z', started_at: '2026-10-24T00:01:00Z', ended_at: '2026-10-24T00:02:00Z',
  saved_at: '2026-10-24T00:02:00Z', method: 'shortest', algorithm_version: 'delivery-runtime-v1',
  legacy: false, order_count: 3, metrics: { accepted: 2, delivered: 1, failed: 1, rejected: 1, on_time: 0, late_delivered: 1 } }
const detail = { ...summary, snapshot: { id: 'run-1', state: 'STOPPED', revision: 1, orders: [], drones: [] },
  events: [], faults: [], event_count: 0,
  recording: { version: 1, origin: 'recorded', frame_count: 10, start_time: 0, end_time: 40, sample_interval_seconds: 5, has_earlier_gap: false } }

test('archive list preserves dates, algorithm, failure, rejection and late delivery counts', () => {
  assert.equal(isExperimentHistoryList({ runs: [summary], total: 1, limit: 20, offset: 0 }), true)
  for (const changes of [{ metrics: { ...summary.metrics, failed: -1 } }, { started_at: 12 },
    { method: null }, { end_reason: 'FAILED' }, { created_at: null }]) {
    assert.equal(isExperimentHistoryList({ runs: [{ ...summary, ...changes }], total: 1, limit: 20, offset: 0 }), false)
  }
})
test('legacy archives accept unknown dates and zero captured frames without inventing history', () => {
  const legacy = { ...detail, started_at: null, ended_at: null, legacy: true,
    recording: { ...detail.recording, origin: 'legacy_checkpoint', frame_count: 0, start_time: null, end_time: null, has_earlier_gap: true } }
  assert.equal(isExperimentHistoryDetail(legacy), true)
  assert.equal(historyTime(null), '未记录')
  assert.equal(historyTime(undefined), '未记录')
  assert.equal(historyTime('invalid'), '未记录')
})
test('read-only details reject mismatched runs and corrupted recording metadata', () => {
  assert.equal(isExperimentHistoryDetail(detail), true)
  for (const changes of [{ snapshot: { ...detail.snapshot, id: 'different' } },
    { recording: { ...detail.recording, frame_count: -1 } }, { recording: { ...detail.recording, end_time: NaN } },
    { recording: { ...detail.recording, sample_interval_seconds: 0 } }, { faults: [null] }, { events: [null] }]) {
    assert.equal(isExperimentHistoryDetail({ ...detail, ...changes }), false)
  }
})
test('algorithm labels describe the stored policy and preserve unknown historical versions', () => {
  assert.equal(historyAlgorithmLabel('shortest'), '最短往返距离')
  assert.equal(historyAlgorithmLabel('shortest', true), '调度快照 · 到站结束')
  assert.equal(historyAlgorithmLabel('shortest', false, true, true), '协同调度 · 最短往返距离')
  assert.equal(historyAlgorithmLabel('shortest', false, true, true, true), '城市航网 · 协同调度')
  assert.equal(historyAlgorithmLabel('nearest', false, true), '连续调度 · 最近取货点')
  assert.equal(historyAlgorithmLabel('nearest'), '最近取货点')
  assert.equal(historyAlgorithmLabel('distance_eta'), '距离与送达时间优化')
  assert.equal(historyAlgorithmLabel('old-policy'), 'old-policy')
})
