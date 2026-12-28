import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createDeliverySession } from '../src/services/deliverySession.ts'

const point = { lon: 114, lat: 22, alt: 0 }
const plan = {
  center: point, stations: [], drones: [], obstacles: [],
  optimized: { jobs: [] }, baseline: { jobs: [] },
}
function frame(id = 'A', changes = {}) {
  return { id, state: 'READY', time: 0, speed: 1, revision: 0, orders: [], drones: [], zones: [],
    events: [], faults: [], metrics: {}, blocked: false, plan, ...changes }
}
function fixture(id = 'A') {
  const requests = [], stored = [], timers = new Set()
  const session = createDeliverySession(id, {
    remember: value => stored.push(value),
    request(url, options) {
      const deferred = Promise.withResolvers()
      requests.push({ url, ...options, ...deferred })
      // Simulate a response that has been decoded before abort() is called.
      return deferred.promise
    },
    clock: {
      setTimeout(callback, delay) {
        assert.equal(delay, 500)
        timers.add(callback)
        return callback
      },
      clearTimeout(callback) { timers.delete(callback) },
    },
  })
  const stop = session.connect()
  function tick() {
    assert.equal(timers.size, 1)
    const callback = [...timers][0]
    timers.delete(callback)
    callback()
  }
  async function respond(payload, request = requests.at(-1)) {
    if (payload instanceof Error) request.reject(payload)
    else request.resolve(payload)
    await new Promise(resolve => setImmediate(resolve))
  }
  return { session, state: session.getState, stop, tick, timers, requests, stored, respond }
}

test('首次打开即记住实例，增量帧复用同一份地图方案，终态停止轮询', async () => {
  const { requests, state, tick, respond, stored, timers } = fixture()
  assert.equal(requests[0].url, '/api/delivery/runs/A?revision=-1')
  await respond(frame())
  assert.deepEqual(stored, ['A'])
  tick()
  assert.equal(requests[1].url, '/api/delivery/runs/A?revision=0')
  await respond(frame('A', { state: 'STOPPED', plan: undefined }))
  assert.equal(state().snapshot.plan, plan)
  assert.equal(state().snapshot.state, 'STOPPED')
  assert.equal(timers.size, 0)
})

test('调度快照只允许控制仿真，不发送改线、加单或故障请求，切回普通场景后可编辑', async () => {
  const { session, requests, state, respond, stop } = fixture()
  await respond(frame('A', { dispatch_snapshot: true }))
  for (const action of ['orders', 'zones', 'faults']) {
    await session.mutate(action, {})
    assert.match(state().actionError, /快照航线已固定/)
    assert.equal(requests.length, 1)
  }
  const started = session.mutate('control', { action: 'start' })
  assert.equal(requests.at(-1).url, '/api/delivery/runs/A/control')
  await respond(frame('A', { state: 'RUNNING', dispatch_snapshot: true }))
  await started
  const opened = session.open('B')
  await respond(frame('B'))
  await opened
  const edit = session.mutate('zones', { id: 'zone' })
  assert.equal(requests.at(-1).url, '/api/delivery/runs/B/zones')
  await respond(frame('B', { revision: 1 }))
  await edit
  stop()
})

test('连续调度暂停时允许加急插单，不发送禁飞区或故障修改', async () => {
  const { session, state, requests, respond, stop } = fixture()
  const pending = { state: 'PAUSED', dispatch_mode: 'rolling', continuous: {
    source: 'sample', rounds: 2, returned: 1, charging: 1, queued: 0, charge_seconds: 4, next_release_at: null,
  } }
  await respond(frame('A', pending))
  for (const action of ['zones', 'faults']) {
    await session.mutate(action, {})
    assert.match(state().actionError, /连续调度/)
    assert.equal(requests.length, 1)
  }
  const add = session.mutate('orders', { pickup: [1, 2], dropoff: [12, 34], payload_kg: 0.4, deadline_minutes: 30, priority: 2 })
  const req = requests.at(-1)
  assert.equal(req.url, '/api/delivery/runs/A/orders')
  assert.equal(JSON.parse(req.body).priority, 2)
  assert.ok(JSON.parse(req.body).request_id)
  await respond(frame('A', { ...pending, revision: 1, input_events: [
    { order_id: '新增单', request_id: JSON.parse(req.body).request_id }, { order_id: '另一笔订单', request_id: 'other' },
  ] }))
  assert.equal((await add).submitted.order_id, '新增单')
  assert.equal(state().snapshot.state, 'PAUSED')
  session.select('另一笔订单')
  const saved = session.mutate('save', {})
  await respond(frame('A', { ...pending, revision: 1, input_events: state().snapshot.input_events }))
  await saved
  assert.equal(state().selectedId, '另一笔订单')
  stop()
})

const coordinated = { source: 'orders', coordinated: true, rounds: 1, returned: 0, charging: 0,
  queued: 0, charge_seconds: 0, next_release_at: null }

test('仅在明确点击后导入业务待派单，超时重试复用请求标识并刷新来源和完整计划', async () => {
  const { session, requests, respond, tick, state, stop } = fixture()
  const current = frame('A', { state: 'PAUSED', continuous: coordinated })
  await respond(current)
  tick()
  await respond(current)
  assert.equal(requests.some(r => r.method === 'POST'), false)
  const first = session.syncWaiting()
  const post = requests.at(-1)
  assert.equal(post.url, '/api/platform/runs/A/sync')
  assert.equal(post.method, 'POST')
  assert.deepEqual(Object.keys(JSON.parse(post.body)), ['request_id'])
  assert.ok(JSON.parse(post.body).request_id)
  assert.equal(await session.syncWaiting(), undefined)
  await respond(new Error('timeout'))
  await first
  assert.match(state().actionError, /timeout/)
  tick()
  assert.equal(requests.at(-1).url, '/api/delivery/runs/A?revision=-1')
  await respond(current)
  const retry = session.syncWaiting()
  assert.equal(requests.at(-1).body, post.body)
  await respond({ added: 1, skipped: 2 })
  assert.deepEqual(await retry, { added: 1, skipped: 2 })
  assert.equal(state().sourceRefresh, 1)
  assert.equal(requests.at(-1).url, '/api/delivery/runs/A?revision=-1')
  await respond({ ...current, revision: 1, orders: [{ id: 'new' }] })
  assert.equal(state().snapshot.orders[0].id, 'new')
  const next = session.syncWaiting()
  assert.notEqual(requests.at(-1).body, post.body)
  await respond({ added: 0, skipped: 2 })
  await next
  await respond({ ...current, state: 'STOPPED', revision: 2 })
  const count = requests.length
  assert.equal(await session.syncWaiting(), undefined)
  assert.equal(requests.length, count)
  stop()
})

test('协同故障只允许暂停后对同趟在役设备发起，保留故障后选中订单并拒绝损坏的双单航线', async () => {
  const { session, requests, state, respond, tick, stop } = fixture()
  const manifest = ['A', 'B'].map((id, i) => ({ id, delivered_at: 20 + i, dropoff: point, battery_at_delivery: 95 - i }))
  const job = { id: 'A', drone_id: 'D', manifest, pickup: point, dropoff: point, return_at: 25, timeline: [point] }
  const run = frame('A', { state: 'RUNNING', time: 20, continuous: { ...coordinated, source: 'sample' },
    orders: [{ id: 'A' }, { id: 'B' }], drones: [{ id: 'D', order_id: 'B', position: point }],
    plan: { ...plan, optimized: { jobs: [job] } } })
  const fault = { kind: 'DRONE_FAILURE', drone_id: 'D', order_id: null, at: 20 }
  await respond(run)
  await session.syncWaiting()
  await session.mutate('faults', fault)
  assert.equal(requests.length, 1)
  tick()
  await respond({ ...run, state: 'PAUSED' })
  session.select('B')
  for (const changes of [{ kind: 'ROUTE_UNREACHABLE' }, { drone_id: 'other' }, { at: 19 }]) {
    await session.mutate('faults', { ...fault, ...changes })
  }
  await session.mutate('zones', {})
  assert.equal(requests.length, 2)
  const request = session.mutate('faults', fault)
  assert.equal(requests.at(-1).url, '/api/delivery/runs/A/faults')
  const submitted = JSON.parse(requests.at(-1).body)
  assert.ok(submitted.id)
  await respond({ ...run, state: 'PAUSED', faults: [{ ...submitted, status: 'PENDING' }] })
  await request
  await session.mutate('faults', fault)
  assert.equal(requests.length, 3)
  tick()
  await respond({ ...run, revision: 1, plan, orders: [{ id: 'A', state: '已送达' }, { id: 'B', outcome: 'FAILED', manual_review: true }] })
  assert.equal(state().selectedId, 'B')
  assert.equal(state().snapshot.orders[1].manual_review, true)
  tick()
  const broken = { ...job, manifest: [manifest[0], { ...manifest[1], dropoff: null }] }
  await respond({ ...run, revision: 2, plan: { ...plan, optimized: { jobs: [broken] } } })
  assert.match(state().syncError, /完整航线/)
  assert.equal(state().snapshot.revision, 1)
  stop()
})

test('城市航网独立版本、调整失败、同键重试、封闭后选中恢复及终态保护', async () => {
  const { requests, session, state, respond, tick, stop } = fixture()
  const job = { id: 'O', drone_id: 'D', pickup: point, dropoff: point, depart_at: 0, delivered_at: 30,
    timeline: [{ ...point, time: 0 }, { ...point, time: 10, edge_id: 'E1' }, { ...point, time: 20, edge_id: 'E2' }] }
  const graph = { revision: 4, reroutes: 0, layers: [120], closed: [],
    nodes: ['a', 'b', 'c'].map(id => ({ ...point, id, kind: 'junction' })),
    edges: [{ id: 'E1', a: 'a', b: 'b', closed: false, distance_m: 52 },
      { id: 'E2', a: 'b', b: 'c', closed: false, distance_m: 56 }] }
  const initial = frame('A', { revision: 19, state: 'PAUSED', time: 5,
    continuous: { ...coordinated, city_network: true },
    plan: { ...plan, network: graph, optimized: { jobs: [job] } } })
  await respond(initial)
  assert.equal(state().selectedEdge, 'E2')
  const choices = state().airwayChoices
  tick()
  await respond({ ...initial, plan: undefined })
  assert.equal(state().airwayChoices, choices)
  session.selectEdge('E1')
  assert.equal(state().selectedEdge, 'E1')
  session.selectEdge('E2')
  const body = { edge_id: 'E2', closed: true, revision: 4 }
  for (const invalid of [{ revision: 19 }, { edge_id: 'E1' }, { closed: false }]) {
    await session.mutate('airways', { ...body, ...invalid })
  }
  assert.equal(requests.length, 2)
  const first = session.mutate('airways', body)
  const request = requests.at(-1)
  assert.equal(request.url, '/api/delivery/runs/A/airways')
  const { request_id, ...payload } = JSON.parse(request.body)
  assert.ok(request_id)
  assert.deepEqual(payload, body)
  await respond(new Error('没有可用的替代航段'))
  await first
  assert.equal(state().actionError, '没有可用的替代航段')
  assert.equal(state().snapshot.plan.network, graph)
  const retry = session.mutate('airways', body)
  assert.equal(requests.at(-1).body, request.body)
  const nextGraph = { ...graph, revision: 5, closed: ['E2'], reroutes: 1,
    edges: [graph.edges[0], { ...graph.edges[1], closed: true }] }
  const changed = { ...initial, revision: 20, state: 'RUNNING', plan: { ...plan, network: nextGraph } }
  await respond(changed)
  await retry
  assert.equal(state().actionError, null)
  assert.equal(state().selectedEdge, 'E2')
  assert.equal(state().airwayChoices[0].edge.closed, true)
  const restore = session.mutate('airways', { edge_id: 'E2', revision: 5, closed: false })
  assert.notEqual(JSON.parse(requests.at(-1).body).request_id, request_id)
  await respond({ ...changed, revision: 21, plan: { ...plan, network: { ...graph, revision: 6 } } })
  await restore
  assert.equal(state().snapshot.plan.network.closed.length, 0)
  tick()
  await respond({ ...changed, revision: 22 })
  assert.match(state().syncError, /旧版本/)
  assert.equal(state().snapshot.plan.network.revision, 6)
  tick()
  await respond({ ...changed, revision: 23, state: 'STOPPED', plan: { ...plan, network: { ...graph, revision: 6 } } })
  assert.equal(state().selectedEdge, null)
  const count = requests.length
  await session.mutate('airways', { ...body, revision: 6 })
  assert.equal(requests.length, count)
  stop()
})

test('读取新版本缺少方案时保留已知画面并主动重取全量帧', async () => {
  const { state, tick, respond, requests } = fixture()
  await respond(frame())
  tick()
  await respond(frame('A', { revision: 1, plan: undefined }))
  assert.equal(state().snapshot.revision, 0)
  assert.match(state().syncError, /航线/)
  tick()
  assert.match(requests.at(-1).url, /revision=-1$/)
  await respond(frame('A', { revision: 1, plan: { ...plan, seed: 19 } }))
  assert.equal(state().snapshot.plan.seed, 19)
  assert.equal(state().syncError, null)
})

test('错实例、无效版本、空航线和首次缺失方案不能成为当前快照', async () => {
  for (const invalid of [frame('B'), frame('A', { revision: '2' }), frame('A', { plan: {} }), frame('A', { plan: undefined })]) {
    const { state, respond, stored, stop } = fixture()
    await respond(invalid)
    assert.equal(state().snapshot, null)
    assert.ok(state().syncError)
    assert.deepEqual(stored, [])
    stop()
  }
})

test('切换运行取消旧轮询，晚到的旧结果不允许换回原实例', async () => {
  const { session, state, requests, stored, respond, timers } = fixture()
  const prior = requests[0]
  const opened = session.open('other/id')
  assert.equal(prior.signal.aborted, true)
  assert.equal(requests[1].url, '/api/delivery/runs/other%2Fid')
  await respond(frame('other/id'))
  await opened
  await respond(frame(), prior)
  assert.equal(state().runId, 'other/id')
  assert.deepEqual(stored, ['other/id'])
  assert.equal(timers.size, 1)
})

test('连点控制只发送一次，错误实例的响应不能替换运行，失败后只读回查', async () => {
  const { session, state, requests, respond, tick } = fixture()
  await respond(frame())
  const result = session.mutate('control', { action: 'start' })
  assert.equal(await session.mutate('control', { action: 'start' }), undefined)
  assert.equal(requests.length, 2)
  await respond(frame('B'))
  assert.equal(await result, undefined)
  assert.equal(state().runId, 'A')
  assert.match(state().actionError, /实例/)
  tick()
  await respond(frame())
  assert.match(state().actionError, /实例/)
  assert.equal(requests.filter(r => r.method === 'POST').length, 1)
})

test('操作失败与网络恢复分别处理，用户刷新或重试成功才能清除操作错误', async () => {
  const { session, state, respond, tick } = fixture()
  await respond(frame())
  session.fail('文件损坏')
  tick()
  await respond(new Error('连接中断'))
  assert.equal(state().syncError, '连接中断')
  tick()
  await respond(frame())
  assert.equal(state().syncError, null)
  assert.equal(state().actionError, '文件损坏')
  session.refresh()
  await respond(frame())
  assert.equal(state().actionError, null)
})

test('回放阻止实时操作，退出后重新读取，卸载后不接受晚到的写入回执', async () => {
  const { session, state, stop, requests, respond, timers } = fixture()
  await respond(frame())
  session.setReplay(true)
  assert.equal(timers.size, 0)
  assert.equal(await session.mutate('save', {}), undefined)
  assert.equal(requests.length, 1)
  session.setReplay(false)
  assert.equal(requests.length, 2)
  await respond(frame())
  const pending = session.mutate('control', { action: 'start' })
  stop()
  assert.ok(requests.at(-1).signal.aborted)
  await respond(frame('A', { state: 'RUNNING' }))
  assert.equal(await pending, undefined)
  assert.equal(state().snapshot.state, 'READY')
  assert.equal(timers.size, 0)
})

test('清除失效引用和首次创建都不留下重复定时器', async () => {
  const { session, stored, requests, state, respond, timers } = fixture()
  await respond(new Error('实例不存在'))
  session.clear()
  assert.equal(state().runId, null)
  assert.equal(timers.size, 0)
  const result = session.mutate('create', { request_id: 'stable' })
  assert.equal(requests.at(-1).url, '/api/delivery/runs')
  assert.equal(JSON.parse(requests.at(-1).body).request_id, 'stable')
  await respond(frame('C'))
  assert.equal((await result).id, 'C')
  assert.deepEqual(stored, [null, 'C'])
  assert.equal(timers.size, 1)
})

test('拒绝回退版本与损坏的航线，同版本控制回执保持地图对象和所选订单', async () => {
  const { session, state, respond, tick } = fixture()
  const orders = [{ id: 'one' }, { id: 'two' }]
  await respond(frame('A', { revision: 3, orders }))
  session.select('two')
  tick()
  await respond(frame('A', { revision: 2 }))
  assert.match(state().syncError, /旧版本/)
  tick()
  await respond(frame('A', { revision: 4, plan: { ...plan, drones: [{ home: null }] } }))
  assert.match(state().syncError, /航线/)
  assert.equal(state().snapshot.revision, 3)
  const saved = session.mutate('save', {})
  await respond(frame('A', { revision: 3, plan: structuredClone(plan), orders }))
  assert.equal((await saved).plan, plan)
  assert.equal(state().snapshot.plan, plan)
  assert.equal(state().selectedId, 'two')
  const other = session.open('B')
  await respond(frame('B', { revision: 0, orders }))
  await other
  assert.equal(state().selectedId, null)
  assert.equal(state().snapshot.revision, 0)
})

test('写入超时只发起读取，用户重试沿用请求号，确认成功后才换号', async () => {
  const { session, requests, respond, tick } = fixture()
  const submit = () => session.mutate('orders', { payload_kg: 1 })
  const body = () => JSON.parse(requests.at(-1).body)
  await respond(frame())
  const first = submit()
  const id = body().request_id
  assert.ok(id)
  await respond(new Error('请求超时'))
  await first
  tick()
  assert.match(requests.at(-1).url, /revision=-1$/)
  assert.equal(requests.filter(r => r.method === 'POST').length, 1)
  await respond(frame())
  const retry = submit()
  assert.equal(body().request_id, id)
  await respond(frame())
  await retry
  const next = submit()
  assert.ok(body().request_id)
  assert.notEqual(body().request_id, id)
  await respond(frame())
  await next
})

test('跨实例的区域和故障不会复用请求号，删除区域保留原编号', async () => {
  const { session, requests, respond } = fixture()
  await respond(frame())
  const submit = async (action, payload, result) => {
    const work = session.mutate(action, payload)
    const id = JSON.parse(requests.at(-1).body).id
    await respond(result)
    await work
    assert.ok(id)
    return id
  }
  const old = await submit('zones', { x: 8 }, new Error('超时'))
  const opened = session.open('B')
  await respond(frame('B'))
  await opened
  const added = await submit('zones', { x: 8 }, frame('B'))
  assert.notEqual(added, old)
  assert.equal(await submit('zones', { id: added, remove: true }, frame('B')), added)
  assert.notEqual(await submit('faults', { at: 8 }, frame('B')), added)
})

test('重连不会接受上一连接的响应，失败的导出保留当前实例并恢复轮询', async () => {
  const { session, requests, stop, state, respond, timers } = fixture()
  const first = requests[0]
  stop()
  const disconnect = session.connect()
  await respond(frame('A', { revision: 2 }))
  await respond(frame('A', { revision: 1 }), first)
  assert.equal(state().syncError, null)
  assert.equal(state().snapshot.revision, 2)
  const download = session.exportScene()
  assert.equal(timers.size, 0)
  await respond(new Error('导出失败'))
  assert.equal(await download, undefined)
  assert.equal(state().actionError, '导出失败')
  assert.equal(state().runId, 'A')
  assert.equal(timers.size, 1)
  disconnect()
  assert.equal(timers.size, 0)
})
