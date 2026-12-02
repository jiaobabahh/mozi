import assert from 'node:assert/strict'
import { test } from 'node:test'
import { replayMeasure } from '../src/services/replayMeasurements.ts'
test('phase instrumentation retains one latest entry, never accumulates per playback step', () => {
  const old = global.window
  try {
    global.window = {}
    for (let i = 0; i < 10; i++) replayMeasure('test', performance.now())
    assert.equal(performance.getEntriesByName('mozi.replay.test').length, 1)
  } finally { global.window = old; performance.clearMeasures('mozi.replay.test') }
})
