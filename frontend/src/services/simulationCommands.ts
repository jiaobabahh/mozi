import type { AIIntentDispatchResult, AvoidancePlan, BidDetail, DispatchResult } from '../types'
import { requestJson } from './api.ts'
import { isWaypoint } from './waypoint.ts'

function isAvoidancePlan(value: unknown): value is AvoidancePlan {
  if (typeof value !== 'object' || value === null) return false
  const plan = value as Record<string, unknown>
  return (
    plan.status === 'SUCCESS' &&
    typeof plan.uav_id === 'string' &&
    Array.isArray(plan.original_waypoints) &&
    plan.original_waypoints.length >= 2 &&
    plan.original_waypoints.every(isWaypoint) &&
    Array.isArray(plan.planned_waypoints) &&
    plan.planned_waypoints.length >= 2 &&
    plan.planned_waypoints.every(isWaypoint)
  )
}

function isBidDetail(value: unknown): value is BidDetail {
  if (typeof value !== 'object' || value === null) return false
  const bid = value as Record<string, unknown>
  return (
    typeof bid.uav_id === 'string' &&
    typeof bid.qualified === 'boolean' &&
    (typeof bid.disqualify_reason === 'string' || bid.disqualify_reason === null) &&
    (typeof bid.bid_cost === 'number' || bid.bid_cost === null) &&
    (bid.current_battery === undefined || typeof bid.current_battery === 'number') &&
    (bid.distance_km === undefined ||
      typeof bid.distance_km === 'number' ||
      bid.distance_km === null)
  )
}

function isDispatchResult(value: unknown): value is DispatchResult {
  if (typeof value !== 'object' || value === null) return false
  const result = value as Record<string, unknown>
  if (
    typeof result.task_id !== 'string' ||
    !Array.isArray(result.all_bids) ||
    !result.all_bids.every(isBidDetail)
  ) {
    return false
  }

  if (result.status === 'SUCCESS') {
    return (
      typeof result.winner_id === 'string' &&
      typeof result.clearance_token === 'string' &&
      typeof result.winning_cost === 'number' &&
      Number.isFinite(result.winning_cost)
    )
  }

  return (
    result.status === 'DISPATCH_FAILED' &&
    result.winner_id === null &&
    (result.reason === undefined || typeof result.reason === 'string') &&
    (result.clearance_token === undefined || result.clearance_token === null)
  )
}

function isAIIntentDispatchResult(value: unknown): value is AIIntentDispatchResult {
  if (typeof value !== 'object' || value === null) return false
  const result = value as Record<string, unknown>
  return (
    result.status === 'SUCCESS' &&
    result.intent === 'DISPATCH_MISSION' &&
    typeof result.confidence === 'number' &&
    Number.isFinite(result.confidence) &&
    result.confidence >= 0 &&
    result.confidence <= 1 &&
    typeof result.mission_name === 'string' &&
    typeof result.target_sector === 'string' &&
    typeof result.assigned_uav === 'string' &&
    isWaypoint(result.target_coordinates) &&
    typeof result.reasoning === 'string' &&
    typeof result.task_id === 'string' &&
    typeof result.clearance_token === 'string' &&
    Array.isArray(result.planned_waypoints) &&
    result.planned_waypoints.length >= 2 &&
    result.planned_waypoints.every(isWaypoint)
  )
}

function post(url: string, body?: object) {
  return requestJson(url, body === undefined ? { method: 'POST' } : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

async function postAndCheckStatus(url: string, error: string) {
  const payload = await post(url)
  if (typeof payload !== 'object' || !payload || !('status' in payload) || payload.status !== 'SUCCESS') {
    throw new TypeError(error)
  }
  return payload
}

export async function planAvoidance(uavId: string) {
  const payload = await post(`/api/plan-avoidance/${encodeURIComponent(uavId)}`)
  if (!isAvoidancePlan(payload) || payload.uav_id !== uavId) {
    throw new TypeError('避障规划响应格式不正确')
  }
  return payload
}

export async function tenderEmergencyTask() {
  const taskId = `#EMG-${Date.now()}`
  const payload = await post('/api/dispatch/tender-task', {
    task_id: taskId,
    task_name: '深圳湾口岸特许药械极速跨境投递',
    target_lon: 114.048,
    target_lat: 22.535,
    target_alt: 200,
    payload_kg: 2,
  })
  if (!isDispatchResult(payload) || payload.task_id !== taskId) throw new TypeError('合规拍卖结果格式不正确')
  return payload
}

export async function dispatchNaturalCommand(command: string) {
  const payload = await post('/api/ai/natural-dispatch', { command })
  if (!isAIIntentDispatchResult(payload)) throw new TypeError('AI 意图派单响应格式不正确')
  return payload
}

export function triggerAirGround() {
  return postAndCheckStatus('/api/air-ground/trigger', '空地协同启动响应格式不正确')
}

export function toggleWind() {
  return postAndCheckStatus('/api/wind-hazards/demo-toggle', '微气象风场响应格式不正确')
}

const cooperationEndpoints = {
  headon: '/api/tcas/simulate-headon',
  resolve: '/api/tcas/resolve-auto',
  formation: '/api/formation/toggle',
}

export type CooperationAction = keyof typeof cooperationEndpoints

export async function cooperate(action: CooperationAction) {
  const result = await postAndCheckStatus(cooperationEndpoints[action], '协同操作响应格式不正确')
  if (action === 'headon') {
    if (!('scenario' in result) || result.scenario !== 'HEADON_INJECTED') {
      throw new TypeError('对头冲突场景响应格式不正确')
    }
    return '对头冲突场景已注入，TCAS 正在计算最近会遇点。'
  }
  if (action === 'resolve') {
    const count = 'resolved_count' in result ? result.resolved_count : null
    if (typeof count !== 'number' || !Number.isSafeInteger(count) || count < 0) {
      throw new TypeError('冲突解脱响应格式不正确')
    }
    return count > 0
      ? `协同解脱指令已下发 · ${count} 组冲突`
      : '当前没有需要立即解脱的 RA 冲突。'
  }

  const formation = 'formation' in result ? result.formation : null
  if (formation === 'ACTIVE') return 'UAV-002 正在加入 UAV-001 的右后方伴飞编队。'
  if (formation === 'DISBANDED') return '双机编队已解散，从机恢复原任务航线。'
  throw new TypeError('编队状态响应格式不正确')
}
