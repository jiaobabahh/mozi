import assert from 'node:assert/strict'
import { test } from 'node:test'
import { telemetryStore } from '../src/services/telemetryStore.ts'

globalThis.window = globalThis

function frame(timestamp, battery) {
  return JSON.stringify({
    fleet: [{
      id: 'UAV-001', task_id: '#TK-101', sector_id: 'SECTOR-WEST',
      lon: 113.928, lat: 22.528, alt: 160, heading: 90, speed: 5,
      battery, target_wp_index: 1, dist_to_wp: 100,
      flight_mode: 'PX4_POSCTL', timestamp, telemetry_source: 'PX4_SITL',
    }],
    conflicts: [], ugvs: [], wind_hazards: [], ai_latest_log: null,
  })
}

test('recorded telemetry can be imported, scrubbed and played without changing live state', async () => {
  const recording = JSON.stringify({
    format: 'mozi-telemetry-v1',
    frames: [{ at: 0, data: frame(1000, 90) }, { at: 20, data: frame(1001, 88) }],
  })
  telemetryStore.loadRecording(recording)
  assert.equal(telemetryStore.getPlaybackState().mode, 'replay')
  assert.equal(telemetryStore.getSnapshot().telemetry['UAV-001'].battery, 90)
  assert.ok(telemetryStore.getSnapshot().telemetry['UAV-001'].timestamp > 1000)
  telemetryStore.seekReplay(1)
  assert.equal(telemetryStore.getSnapshot().telemetry['UAV-001'].battery, 88)
  telemetryStore.playReplay()
  await new Promise((resolve) => setTimeout(resolve, 50))
  assert.equal(telemetryStore.getPlaybackState().position, 1)
  assert.equal(telemetryStore.getPlaybackState().playing, false)
  telemetryStore.exitReplay()
  assert.equal(telemetryStore.getPlaybackState().mode, 'live')
  assert.equal(JSON.parse(telemetryStore.exportRecording()).frames.length, 2)
})

test('invalid frame leaves an existing recording untouched', () => {
  const previous = telemetryStore.exportRecording()
  assert.throws(() => telemetryStore.loadRecording(JSON.stringify({
    format: 'mozi-telemetry-v1', frames: [{ at: 0, data: '{"fleet":"wrong"}' }],
  })), /格式不正确/)
  assert.equal(telemetryStore.exportRecording(), previous)
})
