export interface DeliveryCity { id: string; name: string; lon: number; lat: number }

/** Nationwide overview, including the southern island region; not a delivery planning extent. */
export const CHINA_VIEW_BOUNDS = [72, 3, 136, 54] as const
