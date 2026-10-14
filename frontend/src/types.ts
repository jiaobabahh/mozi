export interface Waypoint {
  lon: number
  lat: number
  alt: number
}

export interface Obstacle {
  id: string
  name: string
  lon: number
  lat: number
  radius: number
  min_alt: number
  max_alt: number
}

export interface AvoidancePlan {
  status: 'SUCCESS'
  uav_id: string
  original_waypoints: Waypoint[]
  planned_waypoints: Waypoint[]
}

export type ConflictSeverity = 'TA_ADVISORY' | 'RA_CRITICAL'

export interface AirspaceConflict {
  uav_a: string
  uav_b: string
  severity: ConflictSeverity
  dist_3d: number
  tcpa_seconds: number
  min_sep_3d: number
  suggested_action_a: string
  suggested_action_b: string
}

export interface UavCertificate {
  uom_registration_id: string
  airworthiness_cert_valid: boolean
  category: string
  payload_capacity_kg: number
}

export interface BidDetail {
  uav_id: string
  qualified: boolean
  disqualify_reason: string | null
  bid_cost: number | null
  current_battery?: number
  distance_km?: number | null
  airspace_authorized?: boolean
}

export interface DispatchResult {
  status: 'SUCCESS' | 'DISPATCH_FAILED'
  task_id: string
  reason?: string
  clearance_token?: string | null
  winner_id: string | null
  winning_cost?: number | null
  all_bids: BidDetail[]
}

export interface Sector {
  id: string
  name: string
  center: Waypoint
  radius: number
  color: string
  description: string
}

export type MissionState = 'RUNNING' | 'QUEUEING' | 'COMPLETED'

export interface Mission {
  id: string
  name: string
  assigned_uav: string
  sector_id: string
  state: MissionState
  waypoints: Waypoint[]
}

export interface UavTelemetry {
  id: string
  task_id: string
  sector_id: string
  lon: number
  lat: number
  alt: number
  heading: number
  speed: number
  battery: number
  target_wp_index: number
  dist_to_wp: number
  flight_mode: string
  leader_id?: string | null
  uom_id?: string
  timestamp: number
  telemetry_source?: 'KINEMATICS' | 'PX4_SITL'
  attitude?: { roll: number; pitch: number; yaw: number } | null
  px4_armed?: boolean | null
  px4_satellites?: number | null
  px4_battery_valid?: boolean
}

export type Px4ConnectionState =
  | 'DISABLED'
  | 'LISTENING'
  | 'ONLINE'
  | 'STALE'
  | 'ERROR'

export interface Px4BridgeStatus {
  enabled: boolean
  connection_state: Px4ConnectionState
  connection_url: string
  last_heartbeat: number | null
  error: string | null
  position_valid: boolean
}

export type UgvStatus =
  | 'STANDBY'
  | 'MOVING_TO_DOCK'
  | 'DOCK_READY'
  | 'DOCKING'
  | 'DELIVERING'
  | 'DELIVERY_COMPLETED'

export interface UgvTelemetry {
  id: string
  lon: number
  lat: number
  alt: number
  heading: number
  speed: number
  battery: number
  status: UgvStatus
  has_cargo: boolean
  timestamp: number
}

export type AirGroundMissionState =
  | 'IDLE'
  | 'APPROACHING'
  | 'TRANSFERRING'
  | 'DELIVERING'
  | 'FINISHED'

export interface AirGroundHandshake {
  mission_state: AirGroundMissionState
  transfer_progress: number
  vertiport: {
    id: string
    name: string
    lon: number
    lat: number
    radius_m: number
  }
  active_uav: string | null
  active_ugv: string | null
}

export interface WindHazard {
  id: string
  lon: number
  lat: number
  radius_m: number
  wind_speed_mps: number
  direction_deg: number
  name: string
}

export type AILogLevel = 'INFO' | 'WARNING' | 'EMERGENCY'

export interface AILog {
  time: string
  level: AILogLevel
  title: string
  detail: string
}

export interface AIIntentDispatchResult {
  status: 'SUCCESS'
  intent: 'DISPATCH_MISSION'
  confidence: number
  mission_name: string
  target_sector: string
  assigned_uav: string
  target_coordinates: Waypoint
  reasoning: string
  task_id: string
  clearance_token: string
  planned_waypoints: Waypoint[]
}

export type TelemetryConnectionStatus =
  | 'connecting'
  | 'connected'
  | 'disconnected'
  | 'failed'
