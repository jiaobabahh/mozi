import assert from 'node:assert/strict'

async function confirm(tab, path, status = 200) {
  const result = tab.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/api/' + path))
  await tab.locator('#confirm').click()
  const response = await result
  assert.equal(response.status(), status)
  if (status === 200) await tab.locator('dialog').waitFor({ state: 'hidden' })
  return response.request().postDataJSON()
}

export async function checkDesks(base, { page, capture }) {
  async function signIn(name) {
    const tab = await page()
    await tab.goto(base + '/?roles')
    await tab.locator('#roles button').filter({ hasText: name }).click()
    await tab.locator('#workspace').waitFor()
    return tab
  }
  const merchant = await signIn('禾田店员')
  const api = merchant.request
  const session = await api.post(base + '/api/local/customer-session', {
    headers: { 'X-Mozi-Miniprogram': '1' }, data: {},
  })
  assert.equal(session.status(), 200)
  const headers = { Authorization: 'Bearer ' + (await session.json()).session }
  const purchase = await api.post(base + '/api/orders', {
    headers, data: { product: 'rice', station: '海棠站', request_key: 'browser-trial' },
  })
  assert.equal(purchase.status(), 200)
  const { id } = await purchase.json()
  const action = `orders/${id}/actions`
  const order = async () => {
    const response = await api.get(base + `/api/orders/${id}/progress`, { headers })
    assert.equal(response.status(), 200)
    return (await response.json()).order
  }
  async function ticket(tab, name) {
    await tab.locator('#tickets').getByRole('button', { name, exact: true }).click()
    await confirm(tab, action)
  }
  await merchant.locator('#refresh').click()
  await ticket(merchant, '接单')
  await merchant.locator('#tabs button').filter({ hasText: '备餐中' }).click()
  await ticket(merchant, '确认备餐完成')
  assert.equal((await order()).stage, 'queued')

  const carrier = await signIn('东区配送员')
  await carrier.locator('#devices').getByRole('button', { name: '上报状态', exact: true }).click()
  for (const [key, value] of Object.entries({ longitude: '114.0524', latitude: '22.5475', battery: '86', max_payload_g: '1200' })) {
    await carrier.locator(`#fields input[name="${key}"]`).fill(value)
  }
  await carrier.locator('select[name=charging]').selectOption('no')
  await confirm(carrier, 'devices/D-01/report')

  const desk = await page()
  const glb = desk.waitForResponse(r => r.url().endsWith('/models/mozi-haitang.glb'))
  await desk.goto(base)
  await desk.locator('#workspace').waitFor()
  await desk.locator('#air-example').click()
  await desk.locator('#air-play').click()
  await desk.locator('#air-play').filter({ hasText: '暂停' }).click()
  assert.ok((await glb).ok())
  await desk.locator('[data-map="network"]').click()
  await desk.locator('[data-map="air"]').click()
  await capture(desk, 'dispatch')
  const tasks = tab => tab.locator('[data-view="tasks"]').click()
  const row = tab => tab.locator('#orders-table').getByText(id, { exact: false }).first()
  await tasks(desk)
  await desk.locator('#order-query').fill('irrelevant')
  await desk.locator('#order-query').fill(id)
  await desk.locator('#order-filter').selectOption('queued')
  await row(desk).waitFor()
  await desk.locator('[data-view="resources"]').click()
  await desk.locator('#devices-table').waitFor()
  await tasks(desk)
  await row(desk).waitFor()
  assert.equal(await desk.locator('#order-query').inputValue(), id)
  assert.equal(await desk.locator('#order-filter').inputValue(), 'queued')

  const observer = await signIn('运维观察员')
  await tasks(observer)
  await row(observer).waitFor()
  assert.equal(await observer.locator('#orders-table').getByRole('button', { name: /分配运力|人工接管/ }).count(), 0)
  await observer.close()
  await desk.locator('#orders-table').getByRole('button', { name: '分配运力' }).click()
  await desk.locator('#confirm').filter({ hasText: '采纳推荐 · D-01' }).waitFor()
  await capture(desk, 'candidate')
  const choice = await confirm(desk, action)
  assert.equal(choice.recommended, true)
  assert.equal(choice.device, 'D-01')
  async function load() {
    const response = desk.waitForResponse(r => r.url().includes('/api/workspace/dispatch?'))
    await desk.locator('#refresh').click()
    const snapshot = await (await response).json()
    return snapshot.stations.find(station => station.id === '海棠站').load
  }
  assert.equal(await load(), 1)
  await carrier.locator('#refresh').click()
  await ticket(carrier, '确认接货')
  await ticket(carrier, '确认到站')
  await carrier.close()
  console.log('PASS  顾客下单、商家备餐、设备上报、三维地图、筛选、观察员权限、派单及到站')

  const station = await signIn('海棠站员')
  await ticket(station, '确认交接')
  await station.locator('#tabs button').filter({ hasText: '待核验' }).click()
  const ready = await order()
  assert.equal(ready.stage, 'ready')
  assert.ok(!ready.device && !ready.plan && !ready.flight)
  assert.equal(ready.pickup_code.length, 6)
  const report = await api.post(base + '/api/' + action, { headers, data: { version: ready.version, action: 'collect' } })
  assert.equal(report.status(), 200)
  assert.equal(await load(), 1)
  await station.locator('#refresh').click()
  await station.locator('#tickets').getByText(/已反馈领取/).first().waitFor()
  await capture(station, 'handover')
  await station.locator('#tickets').getByRole('button', { name: '核验取餐码', exact: true }).click()
  const input = station.locator('#fields input')
  await input.fill(ready.pickup_code === '000000' ? '111111' : '000000')
  await confirm(station, action, 422)
  await station.locator('#dialog-error').getByText(/取餐码不匹配/).waitFor()
  assert.equal((await order()).stage, 'ready')
  assert.equal(await load(), 1)
  await input.fill(ready.pickup_code)
  await confirm(station, action)
  const collected = await order()
  assert.equal(collected.stage, 'collected')
  assert.ok(!collected.pickup_code)
  assert.equal(await load(), 0)
  await station.locator('#tabs button').filter({ hasText: '历史' }).click()
  await station.locator('#tickets').getByText(id, { exact: false }).first().waitFor()
  await capture(station, 'verified')
  await Promise.all([station.close(), merchant.close(), desk.close()])
  console.log('PASS  反馈领取、错误码拒绝、同窗重试、取餐位释放及历史归档')
  return id
}
