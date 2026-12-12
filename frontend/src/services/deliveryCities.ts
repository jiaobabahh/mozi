export interface DeliveryCity { id: string; name: string; lon: number; lat: number }

export type DeliveryEntry = { kind: 'city'; city: DeliveryCity } | { kind: 'run'; id: string } | { kind: 'resume' }

export function deliveryStart(entry: DeliveryEntry, saved: string | null): {city?: DeliveryCity; runId: string | null} {
  if (entry.kind === 'city') return { city: entry.city, runId: null }
  return { runId: entry.kind === 'run' ? entry.id : saved }
}

/** Nationwide overview, including the southern island region; not a delivery planning extent. */
export const CHINA_VIEW_BOUNDS = [72, 3, 136, 54] as const
