import type { Waypoint } from '../types'

export function isWaypoint(value: unknown): value is Waypoint {
  if (typeof value !== 'object' || value === null) return false
  const waypoint = value as Record<string, unknown>
  return ['lon', 'lat', 'alt'].every(
    (key) => typeof waypoint[key] === 'number' && Number.isFinite(waypoint[key]),
  )
}
