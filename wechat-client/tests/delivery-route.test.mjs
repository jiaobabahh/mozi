import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {ApiError, clone, FakeClock, FixtureApi, fixtureOrder, fixtureSnapshot, fixtureTrack, flush, result} from './helpers.mjs';

const require = createRequire(import.meta.url);
const {fixtureDeliveryRoute, fixtureRouteWaypoints} = require('../build/miniprogram/dev/delivery-route.js');

function flatPoint({latitude, longitude}) {
  return {latitude, longitude};
}

function greatCircleMeters(from, to) {
  function vector({latitude, longitude}) {
    const phi = latitude * Math.PI / 180;
    const theta = longitude * Math.PI / 180;
    return [Math.cos(phi) * Math.cos(theta), Math.cos(phi) * Math.sin(theta), Math.sin(phi)];
  }
  const [x, y, z] = vector(from);
  const [a, b, c] = vector(to);
  return 6371008.8 * Math.atan2(Math.hypot(y*c - z*b, z*a - x*c, x*b - y*a), x*a + y*b + z*c);
}

test('planned distance and flight time are sums of the bent route and its individual leg speeds', () => {
  const snapshot = fixtureSnapshot();
  const currentIndex = fixtureRouteWaypoints.findIndex(waypoint =>
    waypoint.longitude === snapshot.current_position.display_position.longitude
    && waypoint.latitude === snapshot.current_position.display_position.latitude);
  assert.ok(currentIndex > 0);
  const result = fixtureDeliveryRoute(snapshot);
  assert.ok(result);
  const waypoints = fixtureRouteWaypoints.slice(currentIndex);
  assert.deepEqual(result.remainingPoints, waypoints.map(flatPoint));
  const legs = fixtureRouteWaypoints.slice(1).map((end, index) =>
    greatCircleMeters(fixtureRouteWaypoints[index], end));
  const tail = legs.slice(currentIndex);
  assert.ok(Math.abs(result.totalMeters - legs.reduce((sum, length) => sum + length, 0)) < 0.01);
  assert.ok(Math.abs(result.remainingMeters - tail.reduce((sum, length) => sum + length, 0)) < 0.01);
  assert.ok(result.totalMeters > result.remainingMeters);
  assert.ok(result.remainingMeters > greatCircleMeters(waypoints[0], waypoints.at(-1)) + 20);
  const expectedSeconds = tail.reduce((sum, length, index) => sum + length / [7, 6, 5, 3][index], 0);
  assert.ok(Math.abs(result.remainingSeconds - expectedSeconds) < 0.01);

  const recorded = fixtureTrack(snapshot).items;
  assert.deepEqual(recorded.map(sample => sample.display_position), fixtureRouteWaypoints.slice(1, currentIndex + 1));
  assert.equal(recorded.at(-1).sampled_at, snapshot.current_position.sampled_at);
  recorded.slice(1).forEach((sample, index) => {
    const observedSeconds = (Date.parse(sample.sampled_at) - Date.parse(recorded[index].sampled_at)) / 1000;
    assert.ok(Math.abs(observedSeconds - legs[index + 1] / 7) < 0.002);
  });
});

test('a demo plan requires a matching trip, usable station and on-route position', () => {
  const cases = [
    s => { s.order_id = 'fixture-other'; },
    s => { s.delivery_task_status = 'ARRIVED'; },
    s => { s.tracking_mode = 'STATION_ONLY'; },
    s => { s.sync_state = 'RECONCILING'; },
    s => { s.current_position.execution_generation = '2'; },
    s => { s.current_position.display_position.latitude += 0.01; },
    s => { s.current_position.conversion.status = 'FAILED'; },
    s => { s.markers = s.markers.filter(marker => marker.kind !== 'PICKUP_STATION'); },
  ];
  for (const change of cases) {
    const snapshot = fixtureSnapshot();
    change(snapshot);
    assert.equal(fixtureDeliveryRoute(snapshot), null);
  }
  const stale = fixtureSnapshot();
  stale.position_health = 'STALE';
  stale.position_age_ms = 15000;
  assert.ok(fixtureDeliveryRoute(stale), 'last-known position can still show the plan for reference');
});

test('the demo flight starts with a fresh sample and retains that sample on later reads', async () => {
  const clock = new FakeClock();
  const api = new FixtureApi(clock);
  await clock.advance(30000);
  const track = await api.track('fixture-flight').promise;
  const first = await api.snapshot('fixture-flight').promise;
  assert.equal(first.position_health, 'FRESH');
  assert.equal(first.current_position.sampled_at, track.items.at(-1).sampled_at);
  await clock.advance(10000);
  const later = await api.snapshot('fixture-flight').promise;
  assert.equal(later.position_health, 'STALE');
  assert.equal(later.current_position.sampled_at, first.current_position.sampled_at);
});

async function withMap(action) {
  const savedWx = globalThis.wx;
  const savedPage = globalThis.Page;
  const clock = new FakeClock();
  let definition;
  let networkChanged;
  globalThis.wx = {
    request() { throw Error('Network calls are outside this fixture test'); },
    onNetworkStatusChange(listener) { networkChanged = listener; },
    offNetworkStatusChange() { networkChanged = undefined; },
  };
  globalThis.Page = value => { definition = value; };
  const runtimePath = require.resolve('../build/miniprogram/services/runtime.js');
  delete require.cache[runtimePath];
  const runtime = require(runtimePath);
  Object.assign(runtime.clock, {now: clock.now, setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout});
  const pagePath = require.resolve('../build/miniprogram/pages/delivery-map/index.js');
  delete require.cache[pagePath];
  require(pagePath);
  const page = {
    ...definition,
    data: clone(definition.data),
    setData(patch, callback) {
      Object.assign(this.data, patch);
      callback?.();
    },
  };
  let snapshot = fixtureSnapshot('fixture-flight', clock.now());
  runtime.api.snapshot = () => result(snapshot);
  runtime.api.order = () => result(fixtureOrder(snapshot));
  runtime.api.track = () => result(fixtureTrack(snapshot));
  try {
    page.onLoad({orderId: snapshot.order_id});
    page.onShow();
    await flush();
    await action({
      page, clock, snapshot, runtime,
      setConnected(isConnected) { networkChanged({isConnected}); },
    });
  } finally {
    page.onUnload();
    delete require.cache[pagePath];
    delete require.cache[runtimePath];
    globalThis.wx = savedWx;
    globalThis.Page = savedPage;
  }
}

function dottedLines({data}) {
  return data.mapPolylines.filter(line => line.dottedLine === true);
}

test('delivery page shows the planned remainder and ETA independently of recorded tracks', async () => {
  await withMap(async ({page, clock, snapshot}) => {
    assert.equal(dottedLines(page).length, 1);
    assert.deepEqual(dottedLines(page)[0].points, fixtureDeliveryRoute(snapshot).remainingPoints);
    assert.ok(page.data.polyline.length > 0);
    assert.ok(page.data.polyline.every(line => !line.dottedLine));
    assert.ok(page.data.routeSummary.totalDistance);
    assert.ok(page.data.routeSummary.remainingDistance);
    assert.ok(page.data.routeSummary.arrivalEstimate);
    assert.match(page.data.deliveryTip, /交接|取餐/);

    page.history();
    page.history();
    await flush();
    assert.deepEqual(page.data.polyline, []);
    assert.equal(dottedLines(page).length, 1);

    snapshot.position_health = 'STALE';
    snapshot.position_age_ms = 15000;
    await clock.advance(2100);
    assert.equal(dottedLines(page).length, 1);
    assert.match(page.data.routeSummary.remainingLabel, /记录/);
    assert.equal(page.data.routeSummary.arrivalEstimate, '');
  });
});

test('delivery page clears the planned line during offline and denied states', async () => {
  await withMap(async ({page, setConnected, runtime}) => {
    assert.ok(page.data.routeSummary);
    setConnected(false);
    assert.equal(page.data.routeSummary, null);
    assert.equal(dottedLines(page).length, 0);
    setConnected(true);
    await flush();
    assert.ok(page.data.routeSummary);

    runtime.api.snapshot = () => ({promise: Promise.reject(new ApiError(403, 'DENIED')), cancel() {}});
    await page.controller.refresh();
    assert.equal(page.data.accessDenied, true);
    assert.equal(page.data.routeSummary, null);
    assert.equal(dottedLines(page).length, 0);
  });
});

test('arriving removes flight ETA and pickup stays gated by confirmed handover', async () => {
  await withMap(async ({page, snapshot}) => {
    assert.ok(page.data.routeSummary);
    snapshot.delivery_task_status = 'ARRIVED';
    snapshot.order_version = '6';
    await page.controller.refresh();
    assert.equal(page.data.routeSummary, null);
    assert.equal(dottedLines(page).length, 0);
    assert.match(page.data.deliveryTip, /交接/);
    assert.equal(page.data.stationOnly, false);

    snapshot.delivery_task_status = 'DELIVERED';
    snapshot.order_status = 'READY_FOR_PICKUP';
    snapshot.order_version = '7';
    snapshot.tracking_mode = 'STATION_ONLY';
    snapshot.current_position = null;
    snapshot.position_health = 'UNAVAILABLE';
    snapshot.position_age_ms = null;
    snapshot.execution_id = null;
    snapshot.execution_stream_id = null;
    snapshot.execution_generation = null;
    await page.controller.refresh();
    assert.equal(page.data.stationOnly, true);
    assert.equal(page.data.routeSummary, null);
    assert.equal(dottedLines(page).length, 0);
    assert.deepEqual(page.data.markers.map(marker => marker.id), [1]);
    assert.match(page.data.deliveryTip, /取餐/);
  });
});
