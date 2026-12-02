import type { AirGroundHandshake, Mission, UavTelemetry } from '../types'

export function describeMissionProgress(
  mission: Mission,
  aircraft?: UavTelemetry,
  handshake?: AirGroundHandshake,
  stale = false,
) {
  const current = aircraft?.task_id === mission.id ? aircraft : undefined
  const handoff = current && handshake?.active_uav === mission.assigned_uav &&
    ['APPROACHING', 'TRANSFERRING', 'DELIVERING'].includes(handshake.mission_state)
  const step = mission.state === 'COMPLETED' ? 3 : mission.state === 'QUEUEING' ? 0 : handoff ? 2 : 1
  const stages = [mission.assigned_uav ? '待执行' : '待分配', '执行中', '接驳中', '已完成']
  const label = stages[step]
  let detail = step === 3 ? '任务服务已确认完成。' : step === 0
    ? '任务等待调度；可查看详情了解执行安排。'
    : step === 2 ? handshake?.mission_state === 'DELIVERING'
      ? '货物已交给地面车辆，正在配送；等待任务完成确认。'
      : '正在进行空地接驳；可查看详情了解转运状态。'
    : '任务正在执行；点击卡片定位飞行器并观察航线。'
  let issue: string | null = null
  if (mission.state !== 'COMPLETED') {
    if (stale) issue = '进度数据可能已过期，当前为上次记录。请刷新任务；若实时数据中断，请重新连接。'
    else if (!current && mission.state === 'RUNNING') issue = '尚未收到执行飞行器的数据。请刷新任务或查看连接详情。'
    else if (current?.flight_mode.startsWith('RTH_')) issue = '飞行器正在安全返航或等待处置。请查看飞行器详情，确认任务安排。'
    else if (current && current.battery < 25) issue = '执行飞行器储备电量不足。请查看详情，确认返航与后续安排。'
    if (!stale && current && handshake?.active_uav === current.id && handshake.mission_state === 'FINISHED') {
      detail = '接驳流程已结束；任务尚未被任务服务确认为完成。'
    }
  }
  return { step, stages, label, detail, issue }
}
