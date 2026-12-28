import assert from 'node:assert/strict'

// The harness owns both SQLite stores and allocates a fresh loopback port.
export async function checkCityAirways({ base, api, page, capture }) {
  const url = new URL(base)
  assert.equal(url.hostname, '127.0.0.1')
  assert.ok(url.port && !['18081','18082','18083','18084','18085'].includes(url.port))
  const tab = await page()
  const button = name => tab.getByRole('button', { name, exact: true })
  const post = path => tab.waitForResponse(r => r.url() === base+path && r.request().method() === 'POST')
  try {
    const auth = await api.post(base+'/api/local/session', { headers: { Origin: base }, data: { name: '调度员' } })
    assert.ok(auth.ok())
    const headers = { Authorization: 'Bearer '+(await auth.json()).session }
    async function read(path) {
      const result = await api.get(base+path,{ headers })
      assert.equal(result.status(),200)
      return result.json()
    }
    const orders = async () => (await read('/api/platform/snapshot')).orders.map(o => [o.id,o.stage,o.version,o.device])
    const before = await orders()
    await tab.goto(base)
    const preview = tab.waitForResponse(r => r.url() === base+'/api/platform/preview'
      && r.request().method()==='POST' && r.request().postDataJSON().city_network)
    await tab.locator('#city-demo').click()
    const report = await (await preview).json()
    assert.ok(report.network.edges.length>report.network.nodes.length)
    assert.equal(report.continuous.city_network,true)
    for (const p of report.plans) {
      assert.equal(p.optimization.assigned,6)
      assert.equal(p.optimization.greedy_assigned,5)
      assert.equal(p.optimization.limited,false)
      assert.equal(p.jobs.length,3)
    }
    await tab.locator('#network-summary').waitFor()
    const manifest = tab.locator('#choices.city-manifest .route-choice')
    assert.equal(await manifest.count(),6)
    const fits = await tab.locator('#choices').evaluate(box => box.scrollHeight <= box.clientHeight + 1)
    assert.ok(fits,'桌面航网示例应能同时显示六单')
    for (const [i,route] of report.routes.entries()) {
      assert.ok((await manifest.nth(i).innerText()).includes(route.grams+' g'))
    }
    await tab.locator('#air-host .air-model-layer').waitFor()
    const layer = tab.locator('#air-host .air-network-toggle')
    assert.equal(await layer.getAttribute('aria-pressed'),'true')
    await layer.click()
    assert.equal(await layer.getAttribute('aria-pressed'),'false')
    await layer.click()
    await capture(tab,'platform-city-preview')
    console.log('PASS  城市航网三种策略联算，首轮 6 单对 5 单，三维图层可切换')
    await tab.locator('#save:not(:disabled)').click()
    await tab.waitForURL(/\/sky#run=[a-f0-9]{32}$/)
    const id = new URL(tab.url()).hash.slice(5)
    const path = '/api/delivery/runs/'+id
    const panel = tab.getByRole('region',{name:'城市航路网络',exact:true})
    await panel.waitFor()
    await tab.getByRole('heading',{name:'城市航网调度推演',exact:true}).waitFor()
    await tab.locator('.platform-air .air-model-layer').waitFor()
    const speed = tab.getByLabel('仿真运行倍速')
    await speed.selectOption('1')
    await button('启动配送').click()
    await button('暂停运行').click()
    await tab.locator('[aria-label="配送运行状态"] .workspace-state.is-paused').waitFor()
    const frozen = await read(path)
    const edge = frozen.plan.optimized.jobs[0].timeline.find(p=>p.edge_id && p.time>frozen.time).edge_id
    await panel.getByLabel('航段选择').selectOption(edge)
    await panel.getByRole('group',{name:'全局优化与贪心对比'}).waitFor()
    const closing = post(path+'/airways')
    await button('封闭航段').click()
    const response = await closing
    assert.equal(response.status(),200)
    const updated = await response.json()
    assert.equal(updated.time,frozen.time)
    assert.deepEqual(updated.drones,frozen.drones)
    assert.deepEqual(updated.plan.network.closed,[edge])
    assert.ok(updated.plan.network.reroutes>=1)
    for (const job of updated.plan.optimized.jobs) {
      assert.ok(job.timeline.every(p=>p.time<=updated.time || p.edge_id!==edge))
    }
    await button('恢复航段').waitFor()
    await panel.getByRole('status',{name:'航段调整结果'}).filter({hasText:edge}).waitFor()
    await capture(tab,'platform-city-reroute')
    const reopening = post(path+'/airways')
    await button('恢复航段').click()
    const restored = await (await reopening).json()
    assert.deepEqual(restored.plan.network.closed,[])
    assert.equal(restored.plan.network.revision,2)
    await speed.selectOption('120')
    await button('继续运行').click()
    await tab.locator('[aria-label="本次运行摘要"]').waitFor({timeout:25000})
    const done = await read(path)
    assert.equal(done.metrics.on_time,6)
    assert.equal(done.end_reason,'COMPLETED')
    const linked = (await read('/api/platform/runs/'+id)).linked
    assert.equal(linked.city_network,true)
    assert.equal(linked.labels.length,6)
    assert.deepEqual(await orders(),before)
    await capture(tab,'platform-city-complete')
    console.log('PASS  途中封闭航段、保持位置和电量、动态改线、恢复通行、六单按时送达且原单未变')
  } finally {
    await tab.close()
  }
}
