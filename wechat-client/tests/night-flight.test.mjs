import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {ApiError, clone, deferred, FakeClock, FixtureApi, flush} from './helpers.mjs';

const require = createRequire(import.meta.url);
const {evaluateNightFlight, shenzhenClock} = require('../build/miniprogram/dev/night-flight.js');
const {fixtureDispatchFor, fixtureNightDispatchId} = require('../build/miniprogram/dev/fixtures.js');
const {fixtureJourneyId} = require('../build/miniprogram/dev/fixture-journey.js');
const december2 = time => Date.parse(`2026-12-02T${time}+08:00`);
const ready = {
  weatherClear: true,
  visibilityAdequate: true,
  departureLighting: true,
  arrivalLighting: true,
  positionLinkHealthy: true,
  batteryReservePercent: 30,
};

test('Shenzhen clock uses UTC+8 across midnight and smoothly varies brightness at dawn and dusk', () => {
  assert.deepEqual(shenzhenClock(Date.parse('2026-12-02T16:04:00Z')), {
    date: '2026-12-03',
    time: '00:04',
    daylight: 0,
    night: true,
  });
  const daylight = times => times.map(time => shenzhenClock(december2(time)).daylight);
  assert.deepEqual(daylight(['06:00', '06:30', '07:00', '07:30', '08:00']), [0, .15625, .5, .84375, 1]);
  assert.deepEqual(daylight(['16:00', '16:30', '17:00', '17:30', '18:00']), [1, .84375, .5, .15625, 0]);
  assert.equal(shenzhenClock(december2('05:59')).night, true);
  assert.equal(shenzhenClock(december2('06:00')).night, false);
  assert.equal(shenzhenClock(december2('17:59')).night, false);
  assert.equal(shenzhenClock(december2('18:00')).night, true);
  assert.equal(shenzhenClock(NaN), null);
});

test('dispatch checks the entire flight window for night, including daylight departures and midnight rollover', () => {
  assert.deepEqual(evaluateNightFlight(december2('17:55'), december2('17:59:59.999'), null),
    {allowed: true, night: false, reasons: []});
  const dusk = evaluateNightFlight(december2('17:55'), december2('18:00'), null);
  assert.equal(dusk.night, true);
  assert.equal(dusk.allowed, false);
  assert.equal(dusk.reasons.length, 6);
  assert.deepEqual(evaluateNightFlight(december2('23:55'), Date.parse('2026-12-03T00:03:00+08:00'), ready),
    {allowed: true, night: true, reasons: []});
  assert.equal(evaluateNightFlight(december2('05:59'), december2('06:07'), null).allowed, false);
  assert.equal(evaluateNightFlight(december2('12:00'), Date.parse('2026-12-03T12:00:00+08:00'), null).night, true);
  assert.equal(evaluateNightFlight(december2('20:00'), december2('19:00'), ready).allowed, false);
  assert.equal(evaluateNightFlight(NaN, december2('20:00'), ready).allowed, false);
});

test('night readiness requires each explicit check and estimated landing reserve of at least 30 percent', () => {
  const decide = readiness => evaluateNightFlight(december2('21:00'), december2('21:12'), readiness);
  assert.equal(decide(ready).allowed, true);
  for (const key of ['weatherClear', 'visibilityAdequate', 'departureLighting', 'arrivalLighting', 'positionLinkHealthy']) {
    const unknown = decide({...ready, [key]: null});
    assert.equal(unknown.allowed, false, key);
    assert.equal(unknown.reasons.length, 1, key);
    assert.match(unknown.reasons[0], /未确认/, key);
    const failed = decide({...ready, [key]: false});
    assert.equal(failed.allowed, false, key);
    assert.equal(failed.reasons.length, 1, key);
    assert.notEqual(failed.reasons[0], unknown.reasons[0], key);
  }
  assert.match(decide({...ready, batteryReservePercent: 29.9}).reasons[0], /30%/);
  for (const batteryReservePercent of [null, NaN, -1, 101]) {
    assert.match(decide({...ready, batteryReservePercent}).reasons[0], /电量未确认/);
  }
});

test('held night fixture has no execution or track and shows explicit failed conditions', async () => {
  const clock = new FakeClock();
  clock.t = december2('12:00');
  const api = new FixtureApi(clock);
  const before = await api.snapshot(fixtureNightDispatchId).promise;
  assert.equal(before.delivery_task_status, 'LOADED');
  assert.equal(before.tracking_mode, 'NO_POSITION');
  assert.equal(before.current_position, null);
  assert.equal(before.execution_id, null);
  assert.equal(before.track_availability, 'UNAVAILABLE');
  assert.equal((await api.order(fixtureNightDispatchId).promise).current_task.status, 'LOADED');
  const dispatch = fixtureDispatchFor(before);
  assert.equal(dispatch.takeoffAtMs, december2('21:00'));
  assert.equal(dispatch.night, true);
  assert.equal(dispatch.allowed, false);
  assert.equal(dispatch.reasons.length, 2);
  assert.match(dispatch.reasons.join(' '), /降落点照明未确认/);
  assert.match(dispatch.reasons.join(' '), /30%/);
  await assert.rejects(api.track(fixtureNightDispatchId).promise, {status: 409, code: 'DISPATCH_HELD'});
  await clock.advance(1000);
  assert.deepEqual(fixtureDispatchFor(await api.snapshot(fixtureNightDispatchId).promise), dispatch);
});

test('night flight fixture keeps the dispatch decision after later reads', async () => {
  const clock = new FakeClock();
  clock.t = december2('21:00');
  const api = new FixtureApi(clock);
  const first = await api.snapshot('fixture-flight').promise;
  assert.equal(first.delivery_task_status, 'IN_TRANSIT');
  assert.equal(first.tracking_mode, 'FOLLOW_EXECUTION');
  const dispatch = fixtureDispatchFor(first);
  assert.equal(dispatch.night, true);
  assert.equal(dispatch.allowed, true);
  assert.deepEqual(dispatch.reasons, []);
  clock.t = Date.parse('2026-12-03T08:00:00+08:00');
  const later = await api.snapshot('fixture-flight').promise;
  assert.equal(later.position_health, 'STALE');
  assert.deepEqual(fixtureDispatchFor(later), dispatch);
});

test('the full journey dispatches at night while the incomplete night example stays on the ground', async () => {
  const clock = new FakeClock();
  clock.t = december2('21:00');
  const api = new FixtureApi(clock);
  assert.equal(api.journeyCommand('start'), true);
  const flight = await api.snapshot(fixtureJourneyId).promise;
  const held = await api.snapshot(fixtureNightDispatchId).promise;
  assert.equal(fixtureDispatchFor(flight).night, true);
  assert.equal(fixtureDispatchFor(flight).allowed, true);
  assert.equal(flight.delivery_task_status, 'IN_TRANSIT');
  assert.ok(flight.current_position);
  assert.equal(fixtureDispatchFor(held).allowed, false);
  assert.equal(held.delivery_task_status, 'LOADED');
  assert.equal(held.current_position, null);
});

async function withMap(orderId, timestamp, action) {
  const savedWx = globalThis.wx;
  const savedPage = globalThis.Page;
  const clock = new FakeClock();
  clock.t = timestamp;
  let definition;
  globalThis.wx = {
    request() { throw Error('Network calls are outside this fixture test'); },
    onNetworkStatusChange() {},
    offNetworkStatusChange() {},
  };
  globalThis.Page = value => { definition = value; };
  const runtimePath = require.resolve('../build/miniprogram/services/runtime.js');
  const pagePath = require.resolve('../build/miniprogram/pages/delivery-map/index.js');
  delete require.cache[runtimePath];
  delete require.cache[pagePath];
  const runtime = require(runtimePath);
  Object.assign(runtime.clock, {now: clock.now, setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout});
  const source = new FixtureApi(clock);
  runtime.api.snapshot = id => source.snapshot(id);
  runtime.api.order = id => source.order(id);
  runtime.api.track = id => source.track(id);
  require(pagePath);
  const page = {
    ...definition,
    data: clone(definition.data),
    setData(patch, callback) {
      Object.assign(this.data, patch);
      callback?.();
    },
  };
  try {
    page.onLoad({orderId});
    page.onShow();
    await flush();
    await action({page, runtime, clock});
  } finally {
    page.onUnload();
    delete require.cache[pagePath];
    delete require.cache[runtimePath];
    globalThis.wx = savedWx;
    globalThis.Page = savedPage;
  }
}

function skyChannels(style) {
  const match = style.match(/--mozi-sky:#([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})/i);
  assert.ok(match);
  return match.slice(1).map(byte => Number.parseInt(byte, 16));
}

test('delivery clock and sky palette update together while the open page brightens at dawn', async () => {
  await withMap('fixture-arrived', december2('06:58'), async ({page, clock}) => {
    assert.equal(page.data.localTime, '06:58');
    const before = skyChannels(page.data.themeStyle);
    await clock.advance(120000);
    assert.equal(page.data.localTime, '07:00');
    const after = skyChannels(page.data.themeStyle);
    assert.ok(after.every((channel, index) => channel > before[index]));
  });
});

test('delivery ETA uses the recorded sample across midnight and disappears once that sample ages out', async () => {
  await withMap('fixture-flight', december2('23:59:54.500'), async ({page, clock}) => {
    assert.equal(page.data.localTime, '23:59');
    assert.match(page.data.routeSummary.arrivalTime, /12\s*月\s*0?3\s*日\s*00:00/);
    const first = page.data.routeSummary.arrivalTime;
    await clock.advance(5000);
    assert.equal(page.data.routeSummary.arrivalTime, first, 'polling must not shift the estimated arrival');
    await clock.advance(5000);
    assert.equal(page.data.localTime, '00:00');
    assert.equal(page.data.routeSummary.arrivalTime, '');
    assert.ok(page.data.routeSummary.referenceDuration);
    assert.match(page.data.routeSummary.positionTime, /12\s*月\s*0?2\s*日\s*23:59/);
  });
});

test('held page has no route or ETA and clears the dispatch explanation during an account switch', async () => {
  await withMap(fixtureNightDispatchId, december2('12:00'), async ({page, runtime}) => {
    assert.match(page.data.stage, /夜间配送暂缓/);
    assert.equal(page.data.nightDispatch.held, true);
    assert.equal(page.data.nightDispatch.plannedDeparture, '21:00');
    assert.equal(page.data.nightDispatch.reasons.length, 2);
    assert.equal(page.data.routeSummary, null);
    assert.deepEqual(page.data.mapPolylines, []);
    assert.ok(page.data.markers.every(marker => marker.id !== 3));

    const newSession = deferred();
    runtime.api.snapshot = () => newSession;
    runtime.session.setIdentity('OTHER_FIXTURE_USER');
    assert.equal(page.data.nightDispatch, null);
    assert.deepEqual(page.data.markers, []);
    await flush();
    newSession.reject(new ApiError(403, 'DENIED'));
    await flush();
    assert.equal(page.data.accessDenied, true);
    assert.equal(page.data.nightDispatch, null);
    assert.equal(page.data.routeSummary, null);
  });
});
