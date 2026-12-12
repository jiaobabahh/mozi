import {displayPosition, pickupMarker} from '../core/presentation';
import type {Position, Sample, Snapshot} from '../core/types';

type RoutePoint = Pick<Position, 'latitude' | 'longitude'>;

export interface DeliveryRoute {
  totalMeters: number;
  remainingMeters: number;
  remainingSeconds: number;
  remainingPoints: RoutePoint[];
}

export interface FixtureFlightPosition extends Omit<DeliveryRoute, 'totalMeters'> {
  position: Position;
}

export interface FixtureJourneySample extends Sample {
  fixture_elapsed_seconds: number;
}

export const fixtureJourneyOrderId = 'fixture-journey';

function point(longitude: number, latitude: number): Position {
  return {coordinate_system: 'GCJ-02', longitude, latitude};
}

// This plan belongs to the synthetic flight only. Each leg has its own flight speed.
const fixtureDeparture = point(114.0586, 22.5433);
const plannedLegs = [
  {end: point(114.0600, 22.5440), speedMetersPerSecond: 5},
  {end: point(114.0607, 22.5448), speedMetersPerSecond: 7},
  {end: point(114.0618, 22.5450), speedMetersPerSecond: 7},
  {end: point(114.0630, 22.5460), speedMetersPerSecond: 7},
  {end: point(114.0636, 22.5460), speedMetersPerSecond: 7},
  {end: point(114.0639, 22.5468), speedMetersPerSecond: 6},
  {end: point(114.0646, 22.5474), speedMetersPerSecond: 5},
  {end: point(114.0650, 22.5470), speedMetersPerSecond: 3},
];

export const fixtureRouteWaypoints: readonly Position[] = [
  fixtureDeparture,
  ...plannedLegs.map(leg => leg.end),
];

const radiansPerDegree = Math.PI / 180;
const earthRadiusMeters = 6371008.8;

function legDistance(a: RoutePoint, b: RoutePoint): number {
  const aLatitude = a.latitude * radiansPerDegree;
  const bLatitude = b.latitude * radiansPerDegree;
  const longitudeChange = (b.longitude - a.longitude) * radiansPerDegree;
  const haversine = Math.sin((bLatitude - aLatitude) / 2) ** 2
    + Math.cos(aLatitude) * Math.cos(bLatitude) * Math.sin(longitudeChange / 2) ** 2;
  return 2 * earthRadiusMeters * Math.asin(Math.min(1, Math.sqrt(haversine)));
}

const measuredLegs = plannedLegs.map((leg, index) => {
  const meters = legDistance(fixtureRouteWaypoints[index], leg.end);
  return {meters, seconds: meters / leg.speedMetersPerSecond};
});
const totalMeters = measuredLegs.reduce((sum, leg) => sum + leg.meters, 0);
const waypointSeconds = [0];
for (const leg of measuredLegs) waypointSeconds.push(waypointSeconds[waypointSeconds.length - 1] + leg.seconds);
export const fixtureFlightWaypointSeconds: readonly number[] = waypointSeconds;
export const fixtureFlightSeconds = waypointSeconds[waypointSeconds.length - 1];

export function fixtureFlightPosition(elapsedSeconds: number): FixtureFlightPosition {
  if (!Number.isFinite(elapsedSeconds)) throw new RangeError('Invalid elapsed fixture flight time');
  const elapsed = Math.max(0, Math.min(elapsedSeconds, fixtureFlightSeconds));
  const legIndex = measuredLegs.findIndex((_, index) => elapsed < waypointSeconds[index + 1]);
  if (legIndex === -1) {
    const position = {...fixtureRouteWaypoints[fixtureRouteWaypoints.length - 1]};
    return {position, remainingMeters: 0, remainingSeconds: 0, remainingPoints: []};
  }

  const start = fixtureRouteWaypoints[legIndex];
  const end = fixtureRouteWaypoints[legIndex + 1];
  const leg = measuredLegs[legIndex];
  const fraction = (elapsed - waypointSeconds[legIndex]) / leg.seconds;
  const position = point(
    start.longitude + fraction * (end.longitude - start.longitude),
    start.latitude + fraction * (end.latitude - start.latitude),
  );
  const remainingPoints = [position, ...fixtureRouteWaypoints.slice(legIndex + 1)]
    .map(({latitude, longitude}) => ({latitude, longitude}));
  const laterMeters = measuredLegs.slice(legIndex + 1).reduce((sum, next) => sum + next.meters, 0);
  return {
    position,
    remainingMeters: (1 - fraction) * leg.meters + laterMeters,
    remainingSeconds: fixtureFlightSeconds - elapsed,
    remainingPoints,
  };
}

const lastRecordedWaypoint = 4;
export const fixtureElapsedFlightSeconds = measuredLegs.slice(0, lastRecordedWaypoint)
  .reduce((sum, leg) => sum + leg.seconds, 0);
export const fixtureRecordedRoute = fixtureRouteWaypoints.slice(1, lastRecordedWaypoint + 1)
  .map((position, index) => ({
    position,
    secondsBeforeCurrent: measuredLegs.slice(index + 1, lastRecordedWaypoint)
      .reduce((sum, leg) => sum + leg.seconds, 0),
  }));

function samePoint(a: Position, b: Position): boolean {
  return a.latitude === b.latitude && a.longitude === b.longitude;
}

export function fixtureDeliveryRoute(snapshot: Snapshot | null): DeliveryRoute | null {
  if (!snapshot || (snapshot.order_id !== 'fixture-flight' && snapshot.order_id !== fixtureJourneyOrderId)
    || snapshot.coordinate_profile_id !== 'client-fixture-profile'
    || snapshot.order_status !== 'DELIVERING' || snapshot.delivery_task_status !== 'IN_TRANSIT'
    || snapshot.tracking_mode !== 'FOLLOW_EXECUTION' || snapshot.sync_state !== 'IN_SYNC') return null;

  const sample = snapshot.current_position;
  if (!sample || sample.conversion.verification_mode !== 'TEST_DOUBLE'
    || sample.stream_id !== snapshot.stream_id || sample.stream_generation !== snapshot.stream_generation
    || sample.delivery_task_id !== snapshot.delivery_task_id || sample.binding_generation !== snapshot.binding_generation
    || sample.execution_id !== snapshot.execution_id || sample.execution_stream_id !== snapshot.execution_stream_id
    || sample.execution_generation !== snapshot.execution_generation) return null;

  const station = pickupMarker(snapshot.markers);
  if (station?.id !== 'fixture-s' || station.conversion.verification_mode !== 'TEST_DOUBLE') return null;

  const current = displayPosition(sample, true);
  const destination = displayPosition(station, true);
  const arrival = plannedLegs[plannedLegs.length - 1].end;
  if (!current || !destination || !samePoint(destination, arrival)) return null;

  if (snapshot.order_id === fixtureJourneyOrderId) {
    const elapsed = (sample as Partial<FixtureJourneySample>).fixture_elapsed_seconds;
    if (typeof elapsed !== 'number' || !Number.isFinite(elapsed)
      || elapsed < 0 || elapsed >= fixtureFlightSeconds) return null;
    const {position, remainingMeters, remainingSeconds, remainingPoints} = fixtureFlightPosition(elapsed);
    return samePoint(current, position) ? {totalMeters, remainingMeters, remainingSeconds, remainingPoints} : null;
  }

  const currentWaypoint = fixtureRouteWaypoints.findIndex(waypoint => samePoint(current, waypoint));
  if (currentWaypoint < 0 || currentWaypoint >= measuredLegs.length) return null;

  const remainingLegs = measuredLegs.slice(currentWaypoint);
  return {
    totalMeters,
    remainingMeters: remainingLegs.reduce((sum, leg) => sum + leg.meters, 0),
    remainingSeconds: remainingLegs.reduce((sum, leg) => sum + leg.seconds, 0),
    remainingPoints: fixtureRouteWaypoints.slice(currentWaypoint).map(({latitude, longitude}) => ({latitude, longitude})),
  };
}
