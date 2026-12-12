import {ApiError, JsonObject, Order, OrderList, Snapshot, TrackPage} from './types';
export function record(value: unknown): JsonObject {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new ApiError(0, 'INVALID_RESPONSE');
  return value as JsonObject;
}
function requireFields(o: JsonObject, fields: string[]): void {
  if (fields.some(k => typeof o[k] !== 'string')) throw new ApiError(0, 'INVALID_RESPONSE');
}
export function decodeOrder(value: unknown): Order {
  const o = record(value);
  requireFields(o, ['order_id','order_status','order_version','stream_id','stream_generation','database_id','binding_generation']);
  const pickup = record(record(o.locations).pickup_station);
  requireFields(pickup, ['name','address']);
  if (!Number.isSafeInteger(o.total_amount_fen) || (o.total_amount_fen as number) < 0) throw new ApiError(0,'INVALID_RESPONSE');
  return o as unknown as Order;
}
export function decodeList(value: unknown): OrderList {
  const o = record(value);
  if (!Array.isArray(o.items) || (o.next_cursor !== null && typeof o.next_cursor !== 'string')) throw new ApiError(0,'INVALID_RESPONSE');
  return {items:o.items.map(decodeOrder),next_cursor:o.next_cursor as string|null};
}
export function decodeSnapshot(value: unknown): Snapshot {
  const o = record(value);
  requireFields(o, ['order_id','stream_id','stream_generation','binding_generation','coordinate_profile_id',
    'coordinate_publication_boundary','server_time','order_status','order_version','business_event_seq']);
  if (o.schema_version !== 'mozi.map.snapshot.v1' || o.view !== 'USER' || !Array.isArray(o.markers)
    || !['FOLLOW_EXECUTION','NO_POSITION','STATION_ONLY'].includes(String(o.tracking_mode))
    || !['IN_SYNC','SYNCING','RECONCILING'].includes(String(o.sync_state))
    || !['FRESH','STALE','UNAVAILABLE','INVALID_TIME'].includes(String(o.position_health))
    || !['AVAILABLE','UNAVAILABLE'].includes(String(o.track_availability))
    || !(o.track_context === null || typeof o.track_context === 'string')
    || !Number.isFinite(record(o.health_config).stale_after_ms) || (record(o.health_config).stale_after_ms as number) <= 0)
    throw new ApiError(0,'INVALID_RESPONSE');
  return o as unknown as Snapshot;
}
export function decodeTrack(value: unknown): TrackPage {
  const o = record(value);
  requireFields(o, ['order_id','stream_id','stream_generation','binding_generation','coordinate_profile_id','through_sample_seq','publication_boundary']);
  const coverage = record(o.coverage);
  if (o.schema_version !== 'mozi.map.track.v1' || o.view !== 'USER' || o.source_kind !== 'SIMULATION'
    || o.trajectory_kind !== 'RECORDED_SAMPLES' || !Array.isArray(o.items) || !Array.isArray(o.gaps)
    || typeof o.has_more !== 'boolean' || !(o.next_cursor === null || typeof o.next_cursor === 'string')
    || (o.has_more && !o.next_cursor) || (!o.has_more && o.next_cursor !== null)
    || coverage.full_flight_coverage !== 'NOT_PROVEN' || coverage.fixed_window_exhausted !== !o.has_more)
    throw new ApiError(0,'INVALID_RESPONSE');
  return o as unknown as TrackPage;
}
