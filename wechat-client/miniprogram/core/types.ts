export type JsonObject = Record<string, unknown>;
export interface Position { coordinate_system: 'GCJ-02'; longitude: number; latitude: number }
export interface Conversion { status: string; verification_mode?: string }
export interface Coordinate { display_position: Position | null; conversion: Conversion }
export interface Marker extends Coordinate { kind: 'PICKUP_STATION' | 'HANDOVER_POINT'; id: string; name: string; address: string }
export interface Identity {
  order_id: string; stream_id: string; stream_generation: string;
  delivery_task_id: string | null; binding_generation: string;
  execution_id: string | null; execution_stream_id: string | null; execution_generation: string | null;
  coordinate_profile_id: string;
}
export interface Sample extends Coordinate {
  stream_id: string; stream_generation: string; delivery_task_id: string; binding_generation: string;
  execution_id: string; execution_stream_id: string; execution_generation: string;
  sample_seq: string; sampled_at: string; display_segment_id: string | null; connect_to_previous: boolean;
  sample_execution_watermark: {execution_stream_id: string; execution_generation: string; execution_seq: string};
}
export interface Snapshot extends Identity {
  schema_version: 'mozi.map.snapshot.v1'; view: 'USER'; server_time: string;
  order_status: string; order_version: string; business_event_seq: string; recovery_state: string;
  delivery_task_status: string | null;
  tracking_mode: 'FOLLOW_EXECUTION' | 'NO_POSITION' | 'STATION_ONLY';
  sync_state: 'IN_SYNC' | 'SYNCING' | 'RECONCILING';
  execution_state: string | null; current_position: Sample | null;
  position_health: 'FRESH' | 'STALE' | 'UNAVAILABLE' | 'INVALID_TIME';
  position_age_ms: number | null; observation_health: string; markers: Marker[];
  coordinate_publication_boundary: string;
  track_context: string | null; track_availability: 'AVAILABLE' | 'UNAVAILABLE'; track_reason: string | null;
  recommended_poll_interval_ms?: number; health_config: {stale_after_ms: number};
}
export interface Gap { from_sample_seq: string; through_sample_seq: string; reason: string }
export interface TrackPage extends Identity {
  schema_version: 'mozi.map.track.v1'; view: 'USER'; availability: 'AVAILABLE' | 'UNAVAILABLE';
  source_kind: 'SIMULATION'; trajectory_kind: 'RECORDED_SAMPLES';
  items: Sample[]; gaps: Gap[]; next_cursor: string | null; has_more: boolean;
  through_sample_seq: string; publication_boundary: string; coordinate_publication_boundary?: string;
  processed_execution_watermark?: {execution_stream_id: string; execution_generation: string; execution_seq: string};
  coverage: {full_flight_coverage: 'NOT_PROVEN'; clipped_at_handover?: boolean; handover_cutoff_sample_seq?: string | null;
    has_gaps_through_page?: boolean; scanned_from_seq?: string; scanned_through_seq?: string; fixed_window_exhausted: boolean};
}
export interface Order {
  order_id: string; order_status: string; order_version: string; stream_id: string; stream_generation: string;
  database_id: string; binding_generation: string; total_amount_fen: number;
  current_task: {delivery_task_id: string; status: string} | null;
  locations: {pickup_station: {name: string; address: string}};
}
export interface OrderList {items: Order[]; next_cursor: string | null}
export interface RequestHandle<T> { promise: Promise<T>; cancel(): void }
export interface MapApi {
  orders(cursor?: string): RequestHandle<OrderList>;
  order(id: string): RequestHandle<Order>;
  snapshot(id: string): RequestHandle<Snapshot>;
  track(id: string, query: {context?: string; cursor?: string; limit: number}): RequestHandle<TrackPage>;
}
export interface Clock {now(): number; setTimeout(fn: () => void, ms: number): number; clearTimeout(id: number): void}
export class ApiError extends Error {
  constructor(public status: number, public code: string) {super(code); this.name = 'ApiError'}
}
export const sharedIdentity = (s: Identity): string => JSON.stringify([
  s.order_id, s.stream_id, s.stream_generation, s.delivery_task_id, s.binding_generation,
]);
export const executionIdentity = (s: Identity): string | null =>
  s.execution_id && s.execution_stream_id && s.execution_generation
    ? JSON.stringify([s.execution_id, s.execution_stream_id, s.execution_generation]) : null;
export const authorityIdentity = (s: Snapshot): string => JSON.stringify([
  sharedIdentity(s), executionIdentity(s), s.coordinate_profile_id, s.tracking_mode === 'STATION_ONLY', s.sync_state === 'RECONCILING',
]);
export function compareDecimal(a: string, b: string): number {
  if (!/^(0|[1-9]\d*)$/.test(a) || !/^(0|[1-9]\d*)$/.test(b)) throw new ApiError(0, 'INVALID_RESPONSE');
  return a.length === b.length ? (a === b ? 0 : a < b ? -1 : 1) : a.length < b.length ? -1 : 1;
}
