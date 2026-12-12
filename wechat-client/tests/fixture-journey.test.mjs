import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import test from 'node:test';
import {ApiError, FakeClock, FixtureApi, TrackWindow, fixtureSnapshot} from './helpers.mjs';

const require = createRequire(import.meta.url);
const {
  fixtureDeliveryRoute, fixtureFlightPosition, fixtureFlightSeconds, fixtureFlightWaypointSeconds,
  fixtureJourneyOrderId, fixtureRouteWaypoints,
} = require('../build/miniprogram/dev/delivery-route.js');
const {FixtureJourney} = require('../build/miniprogram/dev/fixture-journey.js');

const flightDurationMs = Math.ceil(fixtureFlightSeconds * 1000);
const mapPoint = ({latitude, longitude}) => ({latitude, longitude});
const lastWaypoint = fixtureRouteWaypoints.at(-1);

function flight(clock = new FakeClock()) {
  const api = new FixtureApi(clock);
  const snapshot = () => api.snapshot(fixtureJourneyOrderId).promise;
  const track = () => api.track(fixtureJourneyOrderId).promise;
  return {api, clock, snapshot, track};
}

function assertUnavailableTrack(promise) {
  return assert.rejects(promise, error =>
    error instanceof ApiError && error.status === 409 && error.code === 'DISPATCH_NOT_STARTED');
}

test('elapsed flight resolves exact waypoints and counts down the remaining route', () => {
  let previousMeters = Infinity;
  fixtureFlightWaypointSeconds.forEach((seconds, index) => {
    const result = fixtureFlightPosition(seconds);
    assert.deepEqual(result.position, fixtureRouteWaypoints[index]);
    assert.equal(result.remainingSeconds, fixtureFlightSeconds - seconds);
    assert.ok(result.remainingMeters < previousMeters);
    previousMeters = result.remainingMeters;
  });
  const midpoint = fixtureFlightPosition(fixtureFlightWaypointSeconds[1] / 2);
  const [start, firstCorner] = fixtureRouteWaypoints;
  assert.ok(midpoint.position.latitude > start.latitude && midpoint.position.latitude < firstCorner.latitude);
  assert.ok(midpoint.position.longitude > start.longitude && midpoint.position.longitude < firstCorner.longitude);
  assert.deepEqual(midpoint.remainingPoints, [mapPoint(midpoint.position), ...fixtureRouteWaypoints.slice(1).map(mapPoint)]);
  assert.equal(fixtureFlightPosition(fixtureFlightSeconds + 1).remainingMeters, 0);
  assert.throws(() => fixtureFlightPosition(NaN), RangeError);
});

test('the journey order starts in LOADED with no telemetry or early handover', async () => {
  const {api, snapshot, track} = flight();
  const preflight = await snapshot();
  assert.equal(preflight.delivery_task_status, 'LOADED');
  assert.equal(preflight.tracking_mode, 'NO_POSITION');
  assert.equal(preflight.current_position, null);
  assert.equal(preflight.track_availability, 'UNAVAILABLE');
  assert.equal(preflight.track_context, null);
  assert.equal(fixtureDeliveryRoute(preflight), null);
  await assertUnavailableTrack(track());
  assert.equal(api.journeyCommand('confirm'), false);
  assert.equal(api.journeyCommand('reset'), false);
  const list = await api.orders().promise;
  assert.equal(list.items.find(item => item.order_id === fixtureJourneyOrderId).current_task.status, 'LOADED');
  assert.deepEqual(await snapshot(), preflight);
});

test('one simulated second per real second keeps progress and estimated landing tied to the same sample', async () => {
  const {api, clock, snapshot} = flight();
  const takeoff = clock.now();
  assert.equal(api.journeyCommand('start'), true);
  assert.equal(api.journeyCommand('start'), false);
  assert.equal(api.journeyCommand('confirm'), false);
  const first = await snapshot();
  const firstRoute = fixtureDeliveryRoute(first);
  assert.equal(first.delivery_task_status, 'IN_TRANSIT');
  assert.equal(first.current_position.fixture_elapsed_seconds, 0);
  assert.deepEqual(first.current_position.display_position, fixtureRouteWaypoints[0]);
  assert.equal(firstRoute.remainingSeconds, fixtureFlightSeconds);

  await clock.advance(12_000);
  const later = await snapshot();
  const laterRoute = fixtureDeliveryRoute(later);
  assert.equal(later.current_position.fixture_elapsed_seconds, 12);
  assert.equal(Date.parse(later.current_position.sampled_at), takeoff + 12_000);
  assert.equal(later.position_health, 'FRESH');
  assert.ok(laterRoute.remainingMeters < firstRoute.remainingMeters);
  assert.equal(laterRoute.remainingSeconds, fixtureFlightSeconds - 12);
  assert.notDeepEqual(later.current_position.display_position, first.current_position.display_position);
  assert.deepEqual(laterRoute.remainingPoints[0], mapPoint(later.current_position.display_position));
  assert.deepEqual(laterRoute.remainingPoints.at(-1), mapPoint(lastWaypoint));
  const arrival = (state, route) => Date.parse(state.current_position.sampled_at) + route.remainingSeconds * 1000;
  assert.equal(arrival(later, laterRoute), arrival(first, firstRoute));
  later.current_position.fixture_elapsed_seconds++;
  assert.equal(fixtureDeliveryRoute(later), null);
});

test('recorded samples keep a stable prefix and hit timed route corners', async () => {
  const {api, clock, snapshot, track} = flight();
  assert.equal(api.journeyCommand('start'), true);
  const firstCornerMs = Math.ceil(fixtureFlightWaypointSeconds[1] * 1000);
  await clock.advance(firstCornerMs - 1);
  const before = await track();
  assert.ok(before.items.length > 1);
  assert.ok(before.items.every(sample => sample.fixture_elapsed_seconds !== fixtureFlightWaypointSeconds[1]));
  await clock.advance(1);
  const state = await snapshot();
  const after = await track();
  assert.deepEqual(after.items.slice(0, before.items.length), before.items);
  assert.deepEqual(after.items.at(-1), state.current_position);
  assert.deepEqual(after.items.at(-1).display_position, fixtureRouteWaypoints[1]);
  assert.equal(after.items.at(-1).fixture_elapsed_seconds, fixtureFlightWaypointSeconds[1]);
  assert.ok(after.items.every((sample, index) => sample.sample_seq === String(index + 1)));
  const window = new TrackWindow();
  window.append(state, after);
  assert.equal(window.hasGaps, false);
  assert.deepEqual(window.items, after.items);
});

test('arrival waits for handover and replay resets the binding and discards prior telemetry', async () => {
  const {api, clock, snapshot, track} = flight();
  assert.equal(api.journeyCommand('start'), true);
  await clock.advance(flightDurationMs - 1);
  assert.equal((await snapshot()).delivery_task_status, 'IN_TRANSIT');
  assert.equal(api.journeyCommand('confirm'), false);
  await clock.advance(1);
  const arrived = await snapshot();
  const completeTrack = await track();
  assert.equal(arrived.delivery_task_status, 'ARRIVED');
  assert.equal(arrived.order_status, 'DELIVERING');
  assert.equal(arrived.tracking_mode, 'FOLLOW_EXECUTION');
  assert.deepEqual(arrived.current_position.display_position, lastWaypoint);
  assert.equal(fixtureDeliveryRoute(arrived), null);

  assert.equal(api.journeyCommand('confirm'), true);
  assert.equal(api.journeyCommand('confirm'), false);
  const ready = await snapshot();
  assert.equal(ready.order_status, 'READY_FOR_PICKUP');
  assert.equal(ready.tracking_mode, 'STATION_ONLY');
  assert.equal(ready.current_position, null);
  assert.equal(ready.execution_id, null);
  assert.deepEqual(ready.markers.map(marker => marker.kind), ['PICKUP_STATION']);
  await clock.advance(30_000);
  const clipped = await track();
  assert.equal(clipped.coverage.clipped_at_handover, true);
  assert.equal(clipped.coverage.handover_cutoff_sample_seq, completeTrack.through_sample_seq);
  assert.deepEqual(clipped.items, completeTrack.items);
  new TrackWindow().append(ready, clipped);

  assert.equal(api.journeyCommand('reset'), true);
  const reset = await snapshot();
  assert.equal(reset.order_id, ready.order_id);
  assert.equal(reset.delivery_task_status, 'LOADED');
  assert.notEqual(reset.binding_generation, ready.binding_generation);
  assert.equal(reset.track_context, null);
  assert.equal(reset.current_position, null);
  await assertUnavailableTrack(track());
  assert.equal(api.journeyCommand('start'), true);
  const restarted = await snapshot();
  assert.equal(restarted.order_id, ready.order_id);
  assert.equal(restarted.current_position.sample_seq, '1');
  assert.equal((await track()).items.length, 1);
  assert.throws(() => new TrackWindow().append(restarted, clipped), {code:'CLIENT_WINDOW_MISMATCH'});
});

test('night readiness fails closed when a planned flight would cross into darkness', () => {
  const clock = new FakeClock();
  clock.t = Date.parse('2026-12-02T09:59:30Z');
  const journey = new FixtureJourney(clock, now => fixtureSnapshot(fixtureJourneyOrderId, now), {});
  assert.equal(journey.command('start'), false);
  const state = journey.snapshot();
  assert.equal(state.delivery_task_status, 'LOADED');
  assert.equal(state.current_position, null);
  assert.equal(state.track_availability, 'UNAVAILABLE');
  assert.equal(state.fixtureDispatch.night, true);
  assert.equal(state.fixtureDispatch.allowed, false);
  assert.ok(state.fixtureDispatch.reasons.length > 0);
  assert.equal(journey.command('confirm'), false);
});

test('clock rollback cannot rewind the order or replace a recorded sample', async () => {
  const {api, clock, snapshot, track} = flight();
  assert.equal(api.journeyCommand('start'), true);
  await clock.advance(20_000);
  const advanced = await snapshot();
  const recorded = await track();
  clock.t -= 15_000;
  assert.deepEqual(await snapshot(), advanced);
  assert.deepEqual(await track(), recorded);
  await clock.advance(17_000);
  const resumed = await snapshot();
  assert.equal(resumed.current_position.fixture_elapsed_seconds, 22);
  assert.ok(fixtureDeliveryRoute(resumed).remainingMeters < fixtureDeliveryRoute(advanced).remainingMeters);
});
