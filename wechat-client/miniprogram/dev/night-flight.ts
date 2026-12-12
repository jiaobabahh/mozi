/** Fixed schedule and readiness checks for the Shenzhen simulation. */
const minuteMs = 60_000;
const hourMs = 60 * minuteMs;
const dayMs = 24 * hourMs;
const shenzhenOffsetMs = 8 * hourMs;
const morningMs = 6 * hourMs;
const eveningMs = 18 * hourMs;
const twilightMs = 2 * hourMs;
const minimumLandingReservePercent = 30;

export interface NightReadiness {
  weatherClear?: boolean | null;
  visibilityAdequate?: boolean | null;
  departureLighting?: boolean | null;
  arrivalLighting?: boolean | null;
  positionLinkHealthy?: boolean | null;
  batteryReservePercent?: number | null;
}

export interface ShenzhenClock {
  date: string;
  time: string;
  daylight: number;
  night: boolean;
}

export interface NightFlightDecision {
  allowed: boolean;
  night: boolean;
  reasons: string[];
}

function localDate(timestampMs: number): Date | null {
  const date = new Date(timestampMs + shenzhenOffsetMs);
  return Number.isNaN(date.getTime()) ? null : date;
}

function wallTimeMs(date: Date): number {
  return ((date.getTime() % dayMs) + dayMs) % dayMs;
}

function isNight(wallTime: number): boolean {
  return wallTime < morningMs || wallTime >= eveningMs;
}

function easeDaylight(value: number): number {
  const fraction = Math.max(0, Math.min(1, value));
  return fraction ** 2 * (3 - 2 * fraction);
}

export function shenzhenClock(timestampMs: number): ShenzhenClock | null {
  const local = localDate(timestampMs);
  if (!local) return null;
  const wallTime = wallTimeMs(local);
  const [date, time] = local.toISOString().split('T');
  return {
    date,
    time: time.slice(0, 5),
    daylight: Math.min(easeDaylight((wallTime - morningMs) / twilightMs), easeDaylight((eveningMs - wallTime) / twilightMs)),
    night: isNight(wallTime),
  };
}

export function evaluateNightFlight(
  takeoffAtMs: number,
  arrivalAtMs: number,
  readiness: NightReadiness | null,
): NightFlightDecision {
  const takeoff = localDate(takeoffAtMs);
  const arrival = localDate(arrivalAtMs);
  if (!takeoff || !arrival || arrivalAtMs < takeoffAtMs) {
    return {allowed: false, night: false, reasons: ['任务时刻不可用']};
  }
  const takeoffWallTime = wallTimeMs(takeoff);
  const night = isNight(takeoffWallTime) || arrivalAtMs - takeoffAtMs >= eveningMs - takeoffWallTime;
  if (!night) return {allowed: true, night, reasons: []};

  const reasons: string[] = [];
  const checks = [
    {value: readiness?.weatherClear, failed: '天气条件未达标', unknown: '天气条件未确认'},
    {value: readiness?.visibilityAdequate, failed: '能见度不足', unknown: '能见度未确认'},
    {value: readiness?.departureLighting, failed: '起飞点照明不可用', unknown: '起飞点照明未确认'},
    {value: readiness?.arrivalLighting, failed: '降落点照明不可用', unknown: '降落点照明未确认'},
    {value: readiness?.positionLinkHealthy, failed: '定位与通信链路异常', unknown: '定位与通信链路未确认'},
  ];
  for (const {value, failed, unknown} of checks) {
    if (value !== true) reasons.push(value === false ? failed : unknown);
  }
  const reserve = readiness?.batteryReservePercent;
  if (typeof reserve !== 'number' || !Number.isFinite(reserve) || reserve < 0 || reserve > 100) {
    reasons.push('预计落地电量未确认');
  } else if (reserve < minimumLandingReservePercent) {
    reasons.push(`预计落地电量低于 ${minimumLandingReservePercent}%`);
  }
  return {allowed: reasons.length === 0, night, reasons};
}
