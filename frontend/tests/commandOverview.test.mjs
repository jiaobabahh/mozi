import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createLiveCommands } from '../src/services/liveCommands.ts'
import { overviewStatus } from '../src/services/overviewStatus.ts'
import { routeForPage } from '../src/services/workspaceRoute.ts'
import {
  cooperate,
  dispatchNaturalCommand,
  planAvoidance,
  tenderEmergencyTask,
} from '../src/services/simulationCommands.ts'

function operation() {
  const { promise, resolve, reject } = Promise.withResolvers()
  const events = []
  return {
    events, resolve, reject,
    command: {
      start: () => events.push('start'),
      request() { events.push('request'); return promise },
      success: value => events.push(value),
      failure: error => events.push(error),
      finish: () => events.push('finish'),
    },
  }
}

test('回放期间不发送实时指令，退出回放后也不展示此前的迟到响应', async () => {
  let blocked = 0
  const gate = createLiveCommands(() => blocked++)
  const tender = operation(), wind = operation(), natural = operation()
  const a = gate.run('tender', tender.command)
  const b = gate.run('wind', wind.command)
  gate.setReplay(true)
  await gate.run('natural', natural.command)
  assert.equal(blocked, 1)
  assert.deepEqual(natural.events, [])
  gate.setReplay(false)
  tender.resolve('done')
  wind.reject(new Error('failed'))
  await Promise.all([a, b])
  assert.deepEqual(tender.events, ['start', 'request', 'finish'])
  assert.deepEqual(wind.events, ['start', 'request', 'finish'])
})

test('重复点击不会重复提交，失败后允许明确重试', async () => {
  const gate = createLiveCommands(assert.fail)
  const first = operation(), next = operation()
  const pending = gate.run('natural', first.command)
  await gate.run('natural', next.command)
  assert.deepEqual(next.events, [])
  first.reject(new Error('没有可用机体'))
  await pending
  assert.deepEqual(first.events, ['start', 'request', '没有可用机体', 'finish'])
  next.resolve('accepted')
  await gate.run('natural', next.command)
  assert.deepEqual(next.events, ['start', 'request', 'accepted', 'finish'])
})

test('切换避障目标时旧响应不能清除新机体的忙碌状态', async () => {
  const gate = createLiveCommands(assert.fail)
  const a = operation(), b = operation()
  const first = gate.run('avoidance', a.command, 'A')
  const second = gate.run('avoidance', b.command, 'B')
  a.resolve('outdated')
  await first
  assert.deepEqual(a.events, ['start', 'request'])
  b.resolve('new route')
  await second
  assert.deepEqual(b.events, ['start', 'request', 'new route', 'finish'])
})

test('避障 A → B → A 复用尚未完成的 A 请求，只接收 A 的航路', async () => {
  const gate = createLiveCommands(assert.fail)
  const a = operation(), b = operation(), repeat = operation()
  const first = gate.run('avoidance', a.command, 'A')
  const second = gate.run('avoidance', b.command, 'B')
  const third = gate.run('avoidance', repeat.command, 'A')
  a.resolve('route A')
  b.resolve('route B')
  repeat.resolve('duplicate')
  await Promise.all([first, second, third])
  assert.ok(!repeat.events.includes('request'))
  assert.deepEqual(a.events.slice(-2), ['route A', 'finish'])
  assert.deepEqual(b.events, ['start', 'request'])
})

test('总览明确区分遥测过期、适航核验、余电警报与历史回放', () => {
  const state = {
    connection: { status: 'connected', retryAttempt: 0, lastError: null },
    isReplaying: false, dataStale: false, conflicts: [], certificateError: null,
    telemetry: { A: { battery: 25 } }, certificates: { A: { airworthiness_cert_valid: true } },
  }
  assert.equal(overviewStatus(state).safetyTone, 'safe')
  assert.equal(overviewStatus({ ...state, certificates: {} }).safetyLabel, '核验中')
  assert.equal(overviewStatus({ ...state, certificateError: 'err' }).safetyLabel, '核验异常')
  assert.equal(overviewStatus({ ...state, telemetry: { A: { battery: 24 } } }).safetyTone, 'alert')
  const stale = overviewStatus({ ...state, dataStale: true })
  assert.equal(stale.connectionInfo.canReconnect, true)
  assert.equal(stale.safetyLabel, '需关注')
  const replay = overviewStatus({ ...state, isReplaying: true, dataStale: true })
  assert.equal(replay.connectionLabel, '历史遥测回放')
  assert.equal(replay.safetyLabel, '回放')
})

test('工作台仅在进入实时配送时使用实验运行编号', () => {
  assert.deepEqual(routeForPage('delivery', 'r1'), {
    page: 'delivery', initialView: 'delivery', entry: { kind: 'run', id: 'r1' },
  })
  assert.deepEqual(routeForPage('delivery').entry, { kind: 'resume' })
  for (const page of ['benchmark', 'overview', 'experiment']) {
    assert.deepEqual(routeForPage(page, 'r1'), { page })
  }
})

test('避障结果必须对应请求的机体和有效航点', async t => {
  const waypoints = [{ lon: 114, lat: 22, alt: 100 }, { lon: 114.2, lat: 22, alt: 110 }]
  const result = { status: 'SUCCESS', uav_id: 'A/B', original_waypoints: waypoints, planned_waypoints: waypoints }
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/plan-avoidance/A%2FB')
    assert.equal(options.method, 'POST')
    return Response.json(result)
  })
  assert.deepEqual(await planAvoidance('A/B'), result)
  result.uav_id = 'Y'
  await assert.rejects(planAvoidance('A/B'), /响应格式/)
  result.uav_id = 'A/B'
  result.planned_waypoints = [waypoints[0], { ...waypoints[1], lat: null }]
  await assert.rejects(planAvoidance('A/B'), /响应格式/)
})

test('自然语言派单只提交原指令，后端拒绝时不自动重发', async t => {
  const command = '请派重载机型前往盐田'
  const fetch = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/ai/natural-dispatch')
    assert.deepEqual(JSON.parse(options.body), { command })
    return Response.json({ detail: '机体不可用' }, { status: 409 })
  })
  await assert.rejects(dispatchNaturalCommand(command), /机体不可用/)
  assert.equal(fetch.mock.callCount(), 1)
})

test('合规派单保留无可用机体的原因，拒绝显示无关任务的结果', async t => {
  let mismatch = false
  t.mock.method(globalThis, 'fetch', async (_url, options) => Response.json({
    task_id: mismatch ? 'other' : JSON.parse(options.body).task_id,
    status: 'DISPATCH_FAILED', winner_id: null, reason: '载荷不足', all_bids: [],
  }))
  assert.equal((await tenderEmergencyTask()).reason, '载荷不足')
  mismatch = true
  await assert.rejects(tenderEmergencyTask(), /结果格式/)
})

test('协同指令需区分成功、未解脱和无效响应', async t => {
  let result = { status: 'SUCCESS', resolved_count: 0 }
  t.mock.method(globalThis, 'fetch', async () => Response.json(result))
  assert.match(await cooperate('resolve'), /没有需要/)
  result = { status: 'SUCCESS', scenario: 'HEADON_INJECTED' }
  assert.match(await cooperate('headon'), /已注入/)
  result = { status: 'SUCCESS', formation: 'DISBANDED' }
  assert.match(await cooperate('formation'), /已解散/)
  result = { status: 'FAILED' }
  for (const action of ['resolve', 'headon', 'formation']) {
    await assert.rejects(cooperate(action), /响应格式/)
  }
  result = { status: 'SUCCESS', resolved_count: -1 }
  await assert.rejects(cooperate('resolve'), /响应格式/)
})
