import type { DeliveryInputEvent, DeliveryRunSnapshot } from './deliveryRuntime'
import { jobHasOrder, type DeliveryJob } from './deliveryPlayback.ts'

/** Copy the route, never the old order identity, release time or absolute deadline. */
export function repeatRoute(input: DeliveryInputEvent) {
  return {
    pickup: input.pickup, dropoff: input.dropoff, payload_kg: input.payload_kg,
    deadline_minutes: Math.min(1440, Math.max(1, input.deadline_seconds / 60)),
  }
}

export function dispatchDuration(seconds: number) {
  const t = Math.max(0, Math.ceil(seconds))
  return t < 60 ? t + ' 秒' : Math.floor(t / 60) + ' 分 ' + t % 60 + ' 秒'
}

export function faultTargets(run: DeliveryRunSnapshot) {
  if (!run.continuous?.coordinated || run.state === 'STOPPED') return []
  const pending = new Set(run.faults?.filter(f => f.status === 'PENDING').map(f => f.drone_id))
  return run.drones.filter(drone => drone.order_id && !drone.faulted && !pending.has(drone.id)
    && run.plan?.optimized.jobs.some(job => job.drone_id === drone.id && jobHasOrder(job, drone.order_id)
      && job.cancelled_at == null && job.return_at > run.time))
}

/** A delivered order may still occupy the drone until its return. Only use the
 * server's active order for the live countdown, even if an earlier trip is selected. */
export function tripStatus(drone: DeliveryRunSnapshot['drones'][number], jobs: DeliveryJob[],
  time: number, stopped: boolean) {
  const trips = jobs.filter(job => job.drone_id === drone.id && job.cancelled_at == null)
  const job = trips.find(job => jobHasOrder(job, drone.order_id))
  const done = trips.filter(job => time >= job.return_at).length
  const round = job?.round ?? done + 1
  if (drone.faulted) return { caption: '故障停用', next: '' }
  if (!job) return { caption: done ? '完成 ' + done + ' 趟' : '尚未派单', next: '' }
  const caption = '第 ' + round + ' 趟 · ' + (job.manifest ? '拼单 ' + job.manifest.length + ' 单' : job.id)
  if (stopped) return { caption, next: '已停止' }
  const due = (at: number, label: string) => ({ caption, next: dispatchDuration(at - time) + '后' + label })
  if (job.charge_start != null && time < job.charge_start && job.charge_seconds > 0) return due(job.charge_start, '开始充电')
  if (time < job.start) return due(job.start, time >= job.start - (job.separation_seconds ?? 0) ? '错峰起飞' : '起飞')
  const stop = job.manifest?.find(stop => time < stop.delivered_at)
  if (stop) return due(stop.delivered_at, '送达 ' + stop.id)
  if (time < job.delivered_at) return due(job.delivered_at, '送达')
  return due(job.return_at, '返站')
}
