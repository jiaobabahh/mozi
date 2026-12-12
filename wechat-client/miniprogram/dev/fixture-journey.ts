import {ApiError} from '../core/types';
import type {Clock, Snapshot, TrackPage} from '../core/types';
import {fixtureFlightPosition, fixtureFlightSeconds, fixtureFlightWaypointSeconds, fixtureJourneyOrderId} from './delivery-route';
import type {FixtureJourneySample} from './delivery-route';
import {evaluateNightFlight} from './night-flight';
import type {NightFlightDecision, NightReadiness} from './night-flight';

export const fixtureJourneyId = fixtureJourneyOrderId;
export type FixtureJourneyAction = 'start' | 'confirm' | 'reset';
type JourneyPhase = 'LOADED' | 'IN_TRANSIT' | 'ARRIVED' | 'READY_FOR_PICKUP';
type JourneyDispatch = NightFlightDecision & {takeoffAtMs: number};

const flightDurationMs = Math.ceil(fixtureFlightSeconds * 1000);
const regularSamples = Array.from({length: Math.ceil(fixtureFlightSeconds / 2)}, (_, index) => index * 2);
// Sampling corners as well as regular intervals keeps the recorded line on the simulated route.
const sampleTimes = [...new Set([...regularSamples, ...fixtureFlightWaypointSeconds])]
  .sort((first, second) => first - second)
  .map(seconds => ({seconds, offsetMs: Math.ceil(seconds * 1000)}));

export class FixtureJourney {
  private phase: JourneyPhase = 'LOADED';
  private generation = 1;
  private version = 5;
  private takeoffAtMs: number | null = null;
  private dispatch: JourneyDispatch | undefined;
  private latestTime = Number.NEGATIVE_INFINITY;

  constructor(
    private readonly clock: Clock,
    private readonly makeSnapshot: (now: number) => Snapshot,
    private readonly readiness: NightReadiness,
  ) {}

  private synchronize(): number {
    const now = Math.max(this.latestTime, this.clock.now());
    this.latestTime = now;
    if (this.phase === 'IN_TRANSIT' && this.takeoffAtMs !== null && now >= this.takeoffAtMs + flightDurationMs) {
      this.phase = 'ARRIVED';
      this.version++;
    }
    return now;
  }

  command(action: FixtureJourneyAction): boolean {
    const now = this.synchronize();
    if (action === 'start' && this.phase === 'LOADED') {
      const decision = evaluateNightFlight(now, now + flightDurationMs, this.readiness);
      this.dispatch = {takeoffAtMs: now, ...decision};
      this.version++;
      if (!decision.allowed) return false;
      this.takeoffAtMs = now;
      this.phase = 'IN_TRANSIT';
      return true;
    }
    if (action === 'confirm' && this.phase === 'ARRIVED') {
      this.phase = 'READY_FOR_PICKUP';
      this.version++;
      return true;
    }
    if (action === 'reset' && this.phase === 'READY_FOR_PICKUP') {
      this.phase = 'LOADED';
      this.generation++;
      this.version++;
      this.takeoffAtMs = null;
      this.dispatch = undefined;
      return true;
    }
    return false;
  }

  private execution(base: Snapshot) {
    const {delivery_task_id, execution_id, execution_stream_id} = base;
    if (!delivery_task_id || !execution_id || !execution_stream_id) {
      throw new Error('The fixture journey requires a task and an execution identity');
    }
    return {
      delivery_task_id,
      execution_id,
      execution_stream_id,
      execution_generation: String(this.generation),
      binding_generation: String(this.generation),
    };
  }

  private recordedSamples(base: Snapshot, now: number): FixtureJourneySample[] {
    const takeoff = this.takeoffAtMs;
    if (takeoff === null) return [];
    const execution = this.execution(base);
    const elapsedMs = now - takeoff;
    return sampleTimes.filter(({offsetMs}) => offsetMs <= elapsedMs).map(({seconds, offsetMs}, index) => {
      const sequence = String(index + 1);
      return {
        stream_id: base.stream_id,
        stream_generation: base.stream_generation,
        ...execution,
        sample_seq: sequence,
        sampled_at: new Date(takeoff + offsetMs).toISOString(),
        display_position: fixtureFlightPosition(seconds).position,
        conversion: {status: 'SUCCESS', verification_mode: 'TEST_DOUBLE'},
        fixture_elapsed_seconds: seconds,
        display_segment_id: `${execution.execution_stream_id}:display:${execution.execution_generation}`,
        connect_to_previous: index > 0,
        sample_execution_watermark: {
          execution_stream_id: execution.execution_stream_id,
          execution_generation: execution.execution_generation,
          execution_seq: sequence,
        },
      };
    });
  }

  snapshot(): Snapshot {
    const now = this.synchronize();
    const base = this.makeSnapshot(now);
    const stationOnly = this.phase === 'READY_FOR_PICKUP';
    const hasStarted = this.takeoffAtMs !== null;
    const follow = hasStarted && !stationOnly;
    const samples = follow ? this.recordedSamples(base, now) : [];
    const current = samples[samples.length - 1] ?? null;
    const age = current ? now - Date.parse(current.sampled_at) : null;
    const execution = this.execution(base);
    const snapshot: Snapshot & {fixtureDispatch?: JourneyDispatch} = {
      ...base,
      ...execution,
      server_time: new Date(now).toISOString(),
      order_status: stationOnly ? 'READY_FOR_PICKUP' : 'DELIVERING',
      order_version: String(this.version),
      business_event_seq: String(this.version),
      delivery_task_status: stationOnly ? 'DELIVERED' : this.phase,
      execution_id: follow ? execution.execution_id : null,
      execution_stream_id: follow ? execution.execution_stream_id : null,
      execution_generation: follow ? execution.execution_generation : null,
      execution_state: follow ? this.phase : null,
      tracking_mode: stationOnly ? 'STATION_ONLY' : follow ? 'FOLLOW_EXECUTION' : 'NO_POSITION',
      current_position: current,
      position_health: age === null ? 'UNAVAILABLE' : age >= base.health_config.stale_after_ms ? 'STALE' : 'FRESH',
      position_age_ms: age,
      markers: stationOnly ? base.markers.filter(marker => marker.kind === 'PICKUP_STATION') : base.markers,
      coordinate_publication_boundary: String(this.generation),
      track_context: hasStarted ? `${fixtureJourneyId}:track:${this.generation}` : null,
      track_availability: hasStarted ? 'AVAILABLE' : 'UNAVAILABLE',
      track_reason: hasStarted ? null : 'NOT_STARTED',
    };
    if (this.dispatch) snapshot.fixtureDispatch = {...this.dispatch, reasons: [...this.dispatch.reasons]};
    return snapshot;
  }

  track(): TrackPage {
    const now = this.synchronize();
    const base = this.makeSnapshot(now);
    const items = this.recordedSamples(base, now);
    const last = items[items.length - 1];
    if (!last) throw new ApiError(409, 'DISPATCH_NOT_STARTED');
    const stationOnly = this.phase === 'READY_FOR_PICKUP';
    return {
      order_id: base.order_id,
      stream_id: base.stream_id,
      stream_generation: base.stream_generation,
      coordinate_profile_id: base.coordinate_profile_id,
      ...this.execution(base),
      schema_version: 'mozi.map.track.v1',
      view: 'USER',
      source_kind: 'SIMULATION',
      trajectory_kind: 'RECORDED_SAMPLES',
      availability: 'AVAILABLE',
      items,
      gaps: [],
      has_more: false,
      next_cursor: null,
      through_sample_seq: last.sample_seq,
      publication_boundary: last.sample_seq,
      coordinate_publication_boundary: String(this.generation),
      processed_execution_watermark: last.sample_execution_watermark,
      coverage: {
        full_flight_coverage: 'NOT_PROVEN',
        clipped_at_handover: stationOnly,
        handover_cutoff_sample_seq: stationOnly ? last.sample_seq : null,
        has_gaps_through_page: false,
        scanned_from_seq: '1',
        scanned_through_seq: last.sample_seq,
        fixed_window_exhausted: true,
      },
    };
  }
}
