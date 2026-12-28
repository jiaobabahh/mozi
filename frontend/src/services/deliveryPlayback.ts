import type { AirwayNetwork, OptimizationStats } from './cityAirways'

export interface DeliveryPoint { lon: number; lat: number; alt: number }
export interface TimedPoint extends DeliveryPoint { time: number; edge_id?: string | null }
export interface DeliveryStop {
  id: string; dropoff: DeliveryPoint; delivered_at: number; handoff_at: number
  payload_kg: number; created_at: number; deadline_at: number; battery_at_delivery: number
}
export interface DeliveryJob {
  dispatch_snapshot?: boolean
  round?: number
  manifest?: DeliveryStop[]
  separation_seconds?: number
  separation_reason?: string
  review_reason?: string
  loaded?: boolean
  battery_at_delivery?: number
  charge_start?: number
  id: string; drone_id: string; start: number; pickup_at: number; depart_at: number
  delivered_at: number; return_at: number; distance_m: number; detour_m: number
  battery_before: number; battery_after: number; charge_seconds: number; payload_kg: number
  pickup: DeliveryPoint; dropoff: DeliveryPoint; timeline: TimedPoint[]
  cancelled_at?: number; fault_id?: string; flight_ended_at?: number
}

/** A pooled flight owns one route and two separately tracked orders. */
export function jobHasOrder(job: DeliveryJob, id: string | null | undefined) {
  return !!id && (job.id === id || !!job.manifest?.some(stop => stop.id === id))
}
export interface DeliveryStrategy {
  optimization?: OptimizationStats
  method: string; jobs: DeliveryJob[]; rejected: { id: string; reason: string }[]
  total_distance_m: number; average_delivery_seconds: number | null
  makespan_seconds: number; completed_count: number; detour_m: number
}
export interface DeliveryPlan {
  network?: AirwayNetwork
  city_name: string; seed: number; center: DeliveryPoint
  stations: (DeliveryPoint & { id: string })[]
  drones: { id: string; home: DeliveryPoint; speed: number }[]
  obstacles: { id: string; corners: DeliveryPoint[]; height_m: number }[]
  optimized: DeliveryStrategy; baseline: DeliveryStrategy
}

export function deliveryPosition(points: TimedPoint[], time: number): DeliveryPoint {
  if (time <= points[0].time) return points[0]
  for (let i = 1; i < points.length; i++) {
    const next = points[i], previous = points[i - 1]
    if (time > next.time) continue
    const ratio = next.time === previous.time ? 1 : (time - previous.time) / (next.time - previous.time)
    return { lon: previous.lon + (next.lon - previous.lon) * ratio,
      lat: previous.lat + (next.lat - previous.lat) * ratio,
      alt: previous.alt + (next.alt - previous.alt) * ratio }
  }
  return points[points.length - 1]
}

export function deliveryState(job: DeliveryJob, time: number) {
  if (time < job.start) return '待执行'
  if (time < job.pickup_at) return '前往取货'
  if (time < job.depart_at) return '取货中'
  if (time < job.delivered_at) return '配送中'
  return '已送达'
}
