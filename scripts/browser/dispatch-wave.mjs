import assert from 'node:assert/strict'

// The check-browser harness provides an isolated fulfillment database and
// simulation store. The earlier platform journey may have left unrelated orders.
export async function checkDispatchWave({ base, api, page, capture }) {
  const url = new URL(base)
  assert.equal(url.hostname, '127.0.0.1')
  assert.ok(url.port && !['18081', '18082'].includes(url.port), '请使用验收专用临时端口')
  const tab = await page()
  const client = api ?? tab.request
  const button = name => tab.getByRole('button', { name, exact: true })
  async function request(path, headers, data) {
    const response = data === undefined
      ? await client.get(base + '/api/' + path, { headers })
      : await client.post(base + '/api/' + path, { headers, data })
    assert.equal(response.status(), 200, path)
    return response.json()
  }
  async function session(name) {
    const result = name
      ? await request('local/session', { Origin: base }, { name })
      : await request('local/customer-session', { 'X-Mozi-Miniprogram': '1' }, {})
    return { Authorization: 'Bearer ' + result.session }
  }

  try {
    const customer = await session()
    const merchant = await session('禾田店员')
    const dispatch = await session('调度员')
    const carrier = await session('东区配送员')
    const { id } = await request('orders', customer, {
      product: 'rice', station: '海棠站', request_key: 'browser-dispatch-wave',
    })
    const change = (actor, version, action, extra = {}) =>
      request('orders/' + id + '/actions', actor, { version, action, ...extra })
    const report = data => request('devices/D-01/report', carrier, {
      action: 'telemetry', max_payload_g: 1200, charging: false, ...data,
    })
    const order = async () => (await request('platform/snapshot', dispatch)).orders.find(o => o.id === id)
    await change(merchant, 1, 'accept')
    await change(merchant, 2, 'ready')
    await report({ longitude: 114.0524, latitude: 22.5475, battery: 89 })
    await change(dispatch, 3, 'assign', { device: 'D-01' })
    await request('devices/D-02/report', await session('西区配送员'), {
      action: 'telemetry', max_payload_g: 1200, charging: false,
      longitude: 114.061, latitude: 22.544, battery: 77,
    })
    await tab.goto(base + '/dispatch?show=active#tasks')
    await tab.locator('#orders-table tr').filter({hasText:id}).getByText('三维推演',{exact:true}).click()
    const compare = tab.locator('#decision-panel')
    await compare.locator('summary').filter({hasText:'继续配送 D-01'}).waitFor()
    await compare.getByText('试选此设备').click()
    await compare.locator('summary').filter({hasText:'改派 D-02'}).waitFor()
    assert.equal((await order()).device, 'D-01')
    await capture(tab,'platform-reassign')
    await compare.getByText('恢复自动匹配').click()
    await compare.locator('summary').filter({hasText:'继续配送 D-01'}).waitFor()
    console.log('PASS  接货前试算换机后恢复自动匹配，原单仍绑定 D-01')
    await change(carrier, 4, 'load')
    const position = { longitude: 114.074, latitude: 22.545, battery: 67 }
    await report({ order_id: id, ...position })
    await request('orders/' + id + '/route', dispatch, { version: 5, goal: 'time', closed: 'express' })
    const before = await order()
    assert.equal(before.stage, 'transit')
    assert.equal(before.device, 'D-01')
    assert.equal(before.version, 6)

    await tab.goto(base + '/dispatch?show=active#tasks')
    const row = tab.locator('#orders-table tr').filter({ hasText: id })
    const preview = tab.waitForResponse(r => r.url() === base + '/api/platform/preview' && r.request().method() === 'POST')
    await row.getByText('三维推演', { exact: true }).click()
    const result = await (await preview).json()
    assert.equal(result.mode, 'snapshot')
    assert.deepEqual(result.routes.map(r => r.id), [id])
    const [task] = result.decision.tasks
    assert.equal(task.closed, 'express')
    assert.equal(task.stage, 'transit')
    assert.equal(task.candidates.length, 1)
    const [leg] = task.candidates
    assert.equal(leg.action, 'continue')
    assert.equal(leg.device, before.device)
    assert.equal(leg.lane, 'direct')
    assert.ok(leg.eligible)
    const panel = tab.locator('#decision-panel')
    await panel.filter({ hasText: before.device }).waitFor()
    assert.match(await panel.innerText(), /关闭快线/)
    assert.match(await panel.innerText(), /上报位置/)
    assert.match(await panel.innerText(), /67(?:\.0)?%/)
    await tab.locator('#save:not(:disabled)').waitFor()
    await tab.locator('#air-host .air-model-layer').waitFor()
    await capture(tab, 'platform-dispatch-wave')
    await tab.locator('#save').click()
    await tab.waitForURL(/\/sky#run=[a-f0-9]{32}$/)
    const run = new URL(tab.url()).hash.slice(5)
    await tab.locator('.platform-air .air-model-layer').waitFor()
    const brief = tab.locator('.dispatch-brief').filter({ hasText: before.device })
    await brief.waitFor()
    assert.match(await brief.innerText(), /67(?:\.0)?%/)
    const snapshot = await request('delivery/runs/' + run, dispatch)
    assert.equal(snapshot.dispatch_snapshot, true)
    assert.equal(snapshot.plan.optimized.jobs.length, 1)
    const [job] = snapshot.plan.optimized.jobs
    assert.equal(job.battery_before, position.battery)
    assert.equal(job.battery_after, leg.battery_after)
    assert.equal(job.depart_at, 0)
    assert.equal(job.delivered_at, leg.seconds)
    assert.equal(job.return_at, job.delivered_at)
    assert.equal(job.timeline.length, leg.path.length)
    for (const [i, point] of job.timeline.entries()) {
      assert.equal(point.time, leg.times[i])
      assert.ok(Math.abs(point.lon - leg.path[i].longitude) < 1e-6)
      assert.ok(Math.abs(point.lat - leg.path[i].latitude) < 1e-6)
    }
    assert.ok(Math.abs(job.timeline[0].lon - position.longitude) < 1e-6)
    assert.ok(Math.abs(job.timeline[0].lat - position.latitude) < 1e-6)
    assert.ok(!JSON.stringify(snapshot).includes(id))
    await capture(tab, 'platform-dispatch-replay')
    await button('返回原单').click()
    await tab.locator('.platform-review').filter({ hasText: '待启动' }).waitFor()
    await row.waitFor()
    assert.equal(await tab.locator('#orders-table tbody tr').count(), 1)
    assert.deepEqual(await order(), before)
    console.log('PASS  在途原单从最新遥测续算，沿用通道限制、电量与逐点时间，SkyMind 返回后原单未变')

    await row.getByText('三维推演', { exact: true }).click()
    await tab.locator('#decision-panel').filter({ hasText: before.device }).waitFor()
    const multi = tab.waitForResponse(r => r.url() === base + '/api/platform/preview'
      && r.request().method() === 'POST' && r.request().postDataJSON().mode === 'continuous')
    await tab.locator('#mode').selectOption('continuous')
    const cycle = await (await multi).json()
    const device = cycle.continuous.devices.find(d => d.device === before.device)
    assert.equal(device.battery, position.battery)
    assert.ok(cycle.plans.every(p => p.jobs[0].loaded && p.jobs[0].drone_id === device.alias))
    assert.ok(cycle.plans.every(p => p.jobs[0].lane !== 'express' && p.jobs[0].delivered_at === leg.seconds))
    await tab.locator('#rounds button.outbound').waitFor()
    await tab.locator('#save:not(:disabled)').click()
    await tab.waitForURL(/\/sky#run=[a-f0-9]{32}$/)
    const linkedId = new URL(tab.url()).hash.slice(5)
    const linked = (await request('platform/runs/' + linkedId, dispatch)).linked
    assert.equal(linked.mode, 'continuous')
    assert.equal(linked.sources[0].id, id)
    await tab.getByRole('region', { name: '连续调度进度' }).waitFor()
    await button('启动配送').click()
    await tab.locator('[aria-label="本次运行摘要"]').waitFor()
    const final = await request('delivery/runs/' + linkedId, dispatch)
    assert.equal(final.metrics.delivered, 1)
    assert.equal(final.continuous.returned, 1)
    assert.deepEqual(final.plan.optimized, cycle.plans.find(p => p.method === linked.method))
    await capture(tab, 'platform-continuous-business')
    await button('返回原单').click()
    await row.waitFor()
    assert.deepEqual(await order(), before)
    console.log('PASS  业务连续调度沿用在途设备和关闭通道，预演与实际运行一致，返站后原单未变')

    async function queued(station, key) {
      const parcel = await request('orders', customer, { product: 'rice', station, request_key: key })
      const path = 'orders/' + parcel.id + '/actions'
      await request(path, merchant, { version: 1, action: 'accept' })
      await request(path, merchant, { version: 2, action: 'ready' })
      return { id: parcel.id, version: 3 }
    }
    const first = await queued('南门站', 'browser-sync-initial')
    await request('devices/D-02/report', await session('西区配送员'), {
      action: 'telemetry', max_payload_g: 1500, charging: false,
      longitude: 114.061, latitude: 22.544, battery: 99,
    })
    const selection = { source: 'orders', mode: 'continuous', coordinated: true,
      items: [first], deadline_minutes: 90 }
    const assessment = await request('platform/preview', dispatch, selection)
    const trial = await request('platform/runs', dispatch, { ...selection, as_of: assessment.as_of,
      revision: assessment.revision, strategy: 'distance_eta', request_id: 'browser-sync' })
    const link = 'platform/runs/' + trial.id
    const path = 'delivery/runs/' + trial.id
    await tab.goto(base + '/sky#run=' + trial.id)
    const sync = button('同步待派单')
    await sync.waitFor()
    const next = await queued('海棠站', 'browser-sync-later')
    const original = (await request('platform/snapshot', dispatch)).orders
    const frozen = await request(path, dispatch)
    const importing = tab.waitForResponse(r => r.url() === base + '/api/' + link + '/sync')
    await sync.click()
    assert.deepEqual(await (await importing).json(), { added: 1, skipped: 0 })
    await tab.getByText('已同步 1 单 · 跳过 0 单', { exact: true }).waitFor()
    const linkedOrders = (await request(link, dispatch)).linked.sources
    assert.equal(linkedOrders.find(i => i.synced).id, next.id)
    const fresh = await request(path, dispatch)
    assert.equal(fresh.time, frozen.time)
    assert.equal(fresh.input_events.length, 2)
    await tab.locator('.platform-air .air-model-layer').waitFor()
    await tab.locator('.platform-air').filter({ hasText: '南门站' }).waitFor()
    await tab.locator('.platform-air').filter({ hasText: '海棠站' }).waitFor()
    await capture(tab, 'platform-coordination-sync')
    await sync.click()
    await tab.getByText('已同步 0 单 · 跳过 0 单', { exact: true }).waitFor()
    await tab.getByLabel('仿真运行倍速').selectOption('120')
    await button('启动配送').click()
    await tab.locator('[aria-label="本次运行摘要"]').waitFor({ timeout: 25000 })
    const completed = await request(path, dispatch)
    assert.equal(completed.metrics.delivered, 2)
    assert.equal(completed.coordination.pooled_trips, 1)
    assert.deepEqual((await request('platform/snapshot', dispatch)).orders, original)
    console.log('PASS  业务协同推演同步新单、重试去重，两单合送且业务队列保持原样')

    // This round trip used to exceed the 10 km business limit when closing
    // the direct corridor removed every east-west connection.
    await request('orders/' + next.id + '/route', dispatch, { version: next.version, goal: 'distance', closed: 'direct' })
    await request('devices/D-02/report', await session('西区配送员'), {
      action: 'telemetry', max_payload_g: 1500, charging: false,
      longitude: 114.0847, latitude: 22.5501, battery: 100,
    })
    const business = (await request('platform/snapshot', dispatch)).orders
    const current = business.find(o => o.id === next.id)
    assert.equal(current.stage, 'queued')
    const city = { ...selection, city_network: true, items: [{ id: next.id, version: current.version }] }
    const view = await request('platform/preview', dispatch, city)
    const lanes = new Map(view.network.edges.map(e => [e.id, e.lane]))
    for (const plan of view.plans) {
      assert.equal(plan.jobs.length, 1)
      const trip = plan.jobs[0]
      assert.ok(trip.delivery_distance_m <= 10000)
      assert.ok(trip.timeline.some(p => p.edge_id))
      for (const point of trip.timeline.filter(p => p.edge_id)) {
        assert.ok(lanes.has(point.edge_id))
        assert.notEqual(lanes.get(point.edge_id), 'direct')
      }
    }
    const live = await request('platform/runs', dispatch, { ...city, as_of: view.as_of,
      revision: view.revision, strategy: 'distance_eta', request_id: 'browser-business-airways' })
    await tab.goto(base + '/sky#run=' + live.id)
    await tab.getByRole('region', { name: '城市航路网络' }).waitFor()
    await tab.getByLabel('仿真运行倍速').selectOption('120')
    await button('启动配送').click()
    await tab.locator('[aria-label="本次运行摘要"]').waitFor({ timeout: 25000 })
    const flown = await request('delivery/runs/' + live.id, dispatch)
    assert.equal(flown.metrics.on_time, 1)
    assert.equal(flown.continuous.returned, 1)
    assert.deepEqual((await request('platform/snapshot', dispatch)).orders, business)
    await capture(tab, 'platform-city-business')
    console.log('PASS  业务单关闭直连通道，三种策略均满足取送里程限制，送达返站后原单未变')
  } finally {
    await tab.close()
  }
}
