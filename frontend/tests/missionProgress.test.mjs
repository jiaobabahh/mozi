import assert from 'node:assert/strict'
import { test } from 'node:test'
import { describeMissionProgress } from '../src/services/missionProgress.ts'

const mission = { id: 'TASK-1', assigned_uav: 'UAV-001', state: 'RUNNING' }
const aircraft = { id: 'UAV-001', task_id: 'TASK-1', flight_mode: 'EN_ROUTE', battery: 80 }
const handshake = { active_uav: 'UAV-001', mission_state: 'TRANSFERRING' }

test('queued missions distinguish reserved aircraft from unassigned work', () => {
  assert.equal(describeMissionProgress({ ...mission, state: 'QUEUEING' }).label, '待执行')
  assert.equal(describeMissionProgress({ ...mission, state: 'QUEUEING', assigned_uav: '' }).label, '待分配')
})

test('handoff only affects the mission currently executed by its aircraft', () => {
  assert.equal(describeMissionProgress(mission, aircraft, handshake).step, 2)
  assert.equal(describeMissionProgress(mission, { ...aircraft, task_id: 'OTHER' }, handshake).step, 1)
  assert.equal(describeMissionProgress(mission, aircraft, { ...handshake, active_uav: 'UAV-002' }).step, 1)
})

test('handoff completion and accepted dispatch never imply mission completion', () => {
  assert.equal(describeMissionProgress(mission, aircraft, { ...handshake, mission_state: 'FINISHED' }).step, 1)
  assert.equal(describeMissionProgress(mission, { ...aircraft, flight_mode: 'DISPATCHED_CONTRACT' }).step, 1)
  assert.equal(describeMissionProgress({ ...mission, state: 'COMPLETED' }, aircraft, handshake).step, 3)
})

test('stale telemetry takes precedence over aircraft warnings', () => {
  assert.match(describeMissionProgress(mission, { ...aircraft, battery: 10 }, handshake, true).issue, /上次记录/)
  assert.match(describeMissionProgress(mission, { ...aircraft, battery: 10 }).issue, /储备电量不足/)
  assert.match(describeMissionProgress(mission, { ...aircraft, flight_mode: 'RTH_HOLD' }).issue, /安全返航/)
  assert.match(describeMissionProgress(mission).issue, /尚未收到/)
  assert.equal(describeMissionProgress({ ...mission, state: 'COMPLETED' }, undefined, undefined, true).issue, null)
})
