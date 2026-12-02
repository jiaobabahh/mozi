import assert from 'node:assert/strict'
import { test } from 'node:test'
import { geometry, analysisPage, loadConflict } from '../src/services/conflictAnalysis.ts'
test('valid evidence and incomplete evidence remain distinct', () => {
  const point = { enu_m: [0, 1, 2], brackets: [{}] }
  assert.deepEqual(geometry({ minimum: { a: point, b: point } }), [[0, 1, 2], [0, 1, 2]])
  assert.equal(geometry({ minimum: { a: point, b: { enu_m: [NaN, 0, 0] } } }), null)
  assert.equal(geometry(null), null)
})
test('large event and unknown lists stay bounded without dropping records', () => {
  const list = Array.from({ length: 15077 }, (_, i) => i)
  const all = Array.from({ length: Math.ceil(list.length / 25) }, (_, i) => analysisPage(list, i).items).flat()
  assert.deepEqual(all, list);assert.equal(analysisPage(list, 0).items.length, 25)
})
test('query rejects mismatched experiment and missing result; preserves missing/zero/unknown', async () => {
  const original = global.fetch
  try {
    global.fetch = async () => ({ ok: true, json: async () => ({ run_id: 'wrong', status: 'analyzed' }) })
    await assert.rejects(loadConflict('R'), /ID/)
    global.fetch = async () => ({ ok: true, json: async () => ({ run_id: 'R', status: 'not_analyzed' }) })
    assert.equal((await loadConflict('R')).status, 'not_analyzed')
    global.fetch = async () => ({ ok: true, json: async () => ({ run_id: 'R', status: 'analyzed', result: { events: [], unknown: [{}] } }) })
    const value = await loadConflict('R');assert.equal(value.result.events.length, 0);assert.equal(value.result.unknown.length, 1)
  } finally { global.fetch = original }
})
test('failure is explicit, not a zero result', async () => {
  const original = global.fetch
  try { global.fetch = async () => ({ ok: false });await assert.rejects(loadConflict('R'), /失败/) } finally { global.fetch = original }
})
