import assert from 'node:assert/strict'

// Only the isolated platform harness may run the fault-and-reassignment journey.
export async function checkCoordination({ base, api, page, capture }) {
  const url = new URL(base)
  assert.equal(url.hostname, '127.0.0.1')
  assert.ok(url.port && !['18081', '18082', '18083'].includes(url.port), '请使用验收专用临时端口')
  const tab = await page()
  const button = name => tab.getByRole('button', { name, exact: true })
  const post = path => tab.waitForResponse(r => r.url() === base + path && r.request().method() === 'POST')
  try {
    const auth = await api.post(base + '/api/local/session', { headers: { Origin: base }, data: { name: '调度员' } })
    assert.ok(auth.ok())
    const headers = { Authorization: 'Bearer ' + (await auth.json()).session }
    async function read(path) {
      const res = await api.get(base + path, { headers })
      assert.equal(res.status(), 200, path)
      return res.json()
    }
    const orders = snapshot => snapshot.orders.map(({ id, version, stage, device }) => ({ id, version, stage, device }))
    const before = await read('/api/platform/snapshot')
    await tab.goto(base)
    const preview = tab.waitForResponse(r => r.url() === base + '/api/platform/preview'
      && r.request().method() === 'POST' && r.request().postDataJSON().coordinated === true)
    await tab.locator('#coordinated-demo').click()
    const report = await (await preview).json()
    assert.equal(report.source, 'sample')
    assert.equal(report.continuous.coordinated, true)
    const stats = report.plans.find(p => p.method === 'distance_eta').coordination
    assert.equal(stats.trips, 2)
    assert.equal(stats.pooled_orders, 2)
    assert.equal(stats.pooled_trips, 1)
    assert.equal(stats.staggered_trips, 1)
    assert.ok(stats.saved_m > 0 && stats.delay_seconds > 0)
    await tab.locator('#coord-summary').filter({ hasText: '2 趟 · 合送 2 单' }).waitFor()
    assert.equal(await tab.locator('#coordinated').isChecked(), true)
    assert.equal(await tab.locator('#choices .pooled').count(), 2)
    await tab.locator('#rounds button.stagger').click()
    await tab.locator('#frame-info').filter({ hasText: '错峰待飞' }).waitFor()
    await tab.locator('#rounds button.joint').click()
    await tab.locator('#frame-info').filter({ hasText: '合送' }).waitFor()
    await tab.locator('#air-host .air-model-layer').waitFor()
    await capture(tab, 'platform-coordination-preview')
    console.log('PASS  两架设备三单两趟，拼单与错峰起飞在排班和地图中联动')

    await tab.locator('#save:not(:disabled)').click()
    await tab.waitForURL(/\/sky#run=[a-f0-9]{32}$/)
    const id = new URL(tab.url()).hash.slice(5)
    const path = '/api/delivery/runs/' + id
    const panel = tab.getByRole('region', { name: '协同调度', exact: true })
    await panel.waitFor()
    await tab.locator('.platform-air .air-model-layer').waitFor()
    async function speed(value) {
      const control = tab.getByLabel('仿真运行倍速')
      if (await control.inputValue() === value) return
      const changing = post(path + '/control')
      await control.selectOption(value)
      assert.ok((await changing).ok())
    }
    // Use a slow clock for the fault, so a busy CI host cannot accidentally
    // cross the custody boundary between the start and pause gestures.
    await speed('1')
    await button('启动配送').click()
    await button('暂停运行').click()
    await tab.locator('[aria-label="配送运行状态"] .workspace-state.is-paused').waitFor()
    const paused = await read(path)
    assert.equal(paused.state, 'PAUSED')
    const plan = paused.plan.optimized
    assert.equal(plan.jobs.length, 2)
    assert.equal(plan.completed_count, 3)
    assert.equal(plan.coordination.saved_m, stats.saved_m)
    const pooled = plan.jobs.find(j => j.manifest?.length === 2)
    assert.ok(pooled && paused.time < pooled.pickup_at)
    assert.equal(new Set(pooled.manifest.map(p => p.id)).size, 2)
    assert.ok(pooled.manifest.every(p => p.delivered_at <= p.deadline_at))
    const drills = panel.locator('details').filter({ has: tab.locator('summary').filter({ hasText: '故障演练' }) })
    if (!await drills.evaluate(el => el.open)) await drills.locator('summary').click()
    await panel.getByLabel('故障设备').selectOption(pooled.drone_id)
    const failure = post(path + '/faults')
    await panel.getByRole('button', { name: '模拟设备故障' }).click()
    assert.ok((await failure).ok())
    const frozen = await read(path)
    assert.equal(frozen.time, paused.time)
    assert.deepEqual(frozen.drones, paused.drones)
    const fault = frozen.faults.find(f => f.drone_id === pooled.drone_id)
    assert.equal(fault.status, 'PENDING')
    assert.equal(fault.at, frozen.time)
    await capture(tab, 'platform-coordination-drill')
    await speed('120')
    await button('继续运行').click()
    await tab.locator('[aria-label="本次运行摘要"]').waitFor({ timeout: 25000 })
    const done = await read(path)
    assert.equal(done.end_reason, 'COMPLETED')
    assert.equal(done.metrics.delivered, 3)
    assert.equal(done.metrics.failed, 0)
    assert.equal(done.coordination.reassigned, 2)
    assert.equal(done.coordination.manual, 0)
    assert.ok(done.coordination.flown_m > 0 && done.coordination.energy_pct > 0)
    assert.ok(done.drones.find(d => d.id === pooled.drone_id).faulted)
    for (const parcel of pooled.manifest) {
      const order = done.orders.find(o => o.id === parcel.id)
      assert.equal(order.reassigned_from, pooled.drone_id)
      assert.notEqual(order.drone_id, pooled.drone_id)
      assert.equal(order.state, '已送达')
    }
    await capture(tab, 'platform-coordination-complete')
    const after = await read('/api/platform/snapshot')
    assert.deepEqual(orders(after), orders(before))
    assert.equal(after.active, before.active)
    const receipt = after.history.find(entry => entry.id === id)
    assert.equal(receipt.coordinated, true)
    assert.equal(receipt.delivered, 3)
    console.log('PASS  取货前拼单机故障，另一架接替两笔订单并完成三单，业务订单保持不变')
  } finally {
    await tab.close()
  }
}
