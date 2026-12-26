import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

export async function checkSimulation(base, { page, capture }) {
  const sky = await page()
  const remembered = () => sky.evaluate(() => sessionStorage.getItem('mozi-delivery-run'))
  const button = name => sky.getByRole('button', { name, exact: true })
  const nav = name => sky.locator('.workspace-navigation:visible').getByRole('button', { name, exact: true }).click()
  async function checkOfflineLegend(container, legend) {
    const map = sky.locator(container)
    const status = map.locator('.map-basemap-status[data-state="offline"]')
    await status.waitFor()
    const [key, notice, bounds] = await Promise.all([map.locator(legend).boundingBox(), status.boundingBox(), map.boundingBox()])
    assert.ok(key && notice && bounds)
    const gap = notice.y - key.y - key.height
    assert.ok(gap >= 4, `${legend} 与离线提示的间距只有 ${gap}px`)
    assert.ok(key.y >= bounds.y && notice.y + notice.height <= bounds.y + bounds.height)
    console.log(`PASS  ${legend} 与离线提示间距 ${gap}px`)
  }
  let received = false
  sky.on('websocket', socket => {
    if (socket.url() === base.replace('http:', 'ws:') + '/ws/telemetry') {
      socket.on('framereceived', () => { received = true })
    }
  })
  await sky.addInitScript(origin => {
    if (location.origin !== origin) return
    localStorage.setItem('mozi-client-guide-complete', 'true')
    localStorage.setItem('mozi-home-entry-dismissed', 'true')
  }, base)
  await sky.goto(base)
  await sky.locator('.china-city-grid').getByRole('button', { name: '深圳' }).click()
  await button('进入深圳仿真').click()
  await button('创建运行实例').waitFor()
  await nav('算法实验')
  await sky.locator('.scenario-workbench').waitFor()
  await nav('指挥总览')
  await sky.getByLabel('切换到专家模式').click()
  await sky.locator('.expert-actions-toggle').click()
  await sky.getByLabel('打开 AI 意图派单').click()
  await sky.getByText('南山急送除颤仪', { exact: true }).click()
  const intent = sky.waitForResponse(r => r.url().endsWith('/api/ai/natural-dispatch'))
  await button('解析并派单').click()
  const dispatch = await intent
  assert.equal(dispatch.status(), 200)
  const { task_id } = await dispatch.json()
  assert.ok(task_id && received)
  await sky.locator('.ai-dispatch-result').getByText(task_id, { exact: false }).waitFor()
  await capture(sky, 'sky')
  await sky.getByLabel('关闭 AI 意图派单', { exact: true }).click()
  await nav('算法评估')
  await sky.locator('.workspace-navigation button[aria-current="page"]').filter({ hasText: '算法评估' }).waitFor()
  await nav('实时配送')
  await sky.getByRole('heading', { name: '实时配送运行', exact: true }).waitFor()
  console.log('PASS  城市入口、算法实验、实时连接、指挥总览、本地规则派单和算法评估')

  async function submit(path, act) {
    const result = sky.waitForResponse(r => r.url().endsWith('/api/delivery/' + path) && r.request().method() === 'POST')
    await act()
    const response = await result
    assert.equal(response.status(), 200)
    return [response.request().postDataJSON(), await response.json()]
  }
  async function control(run, name, state) {
    const [, result] = await submit(`runs/${run.id}/control`, () => button(name).click())
    assert.equal(result.id, run.id)
    assert.equal(result.state, state)
    return result
  }
  const setFile = (name, buffer) => sky.locator('.delivery-run-setup input[type=file]').setInputFiles({
    name, buffer, mimeType: 'application/json',
  })
  await sky.getByLabel('订单数量', { exact: true }).fill('3')
  await sky.getByLabel('运行调度方式').selectOption('rolling')
  const [payload, created] = await submit('runs', () => button('创建运行实例').click())
  assert.equal(created.state, 'READY')
  await control(created, '启动配送', 'RUNNING')
  const paused = await control(created, '暂停运行', 'PAUSED')
  const download = sky.waitForEvent('download')
  await button('导出场景文件').click()
  const file = await download
  const content = await readFile(await file.path())
  const { checkpoint } = JSON.parse(content)
  assert.equal(checkpoint.elapsed, paused.time)
  assert.equal(checkpoint.state, 'PAUSED')
  await sky.locator('.delivery-detail-tabs').getByRole('button', { name: '设置' }).click()
  // A successful periodic read must not erase a failed user action.
  await setFile('broken.json', Buffer.from('{'))
  const alert = sky.getByRole('alert').filter({ hasText: '场景文件不是有效的 JSON' })
  await alert.waitFor()
  const poll = () => sky.waitForResponse(r => r.url().includes(`/runs/${created.id}?revision=`))
  for (let i = 0; i < 2; i++) {
    const response = await poll()
    assert.deepEqual((await response.json()).persistence, paused.persistence)
  }
  assert.ok(await alert.isVisible(), '后台轮询不应清除导入错误')
  // Let the service commit, then drop only the response to the first import.
  const importUrl = base + '/api/delivery/scenes/import'
  const submissions = []
  sky.on('request', r => {
    if (r.url() === importUrl && r.method() === 'POST') submissions.push(r.postDataJSON().request_id)
  })
  let committed
  await sky.route(importUrl, async route => {
    const response = await route.fetch()
    committed = await response.json()
    await route.abort('connectionreset')
  }, { times: 1 })
  await setFile(file.suggestedFilename(), content)
  const uncertain = sky.getByRole('alert').filter({ hasText: '操作结果尚未确认' })
  await uncertain.waitFor()
  assert.ok(committed.id)
  assert.equal(await remembered(), created.id)
  await poll()
  assert.ok(await uncertain.isVisible())
  assert.equal(submissions.length, 1)
  await uncertain.scrollIntoViewIfNeeded()
  await capture(sky, 'unconfirmed')
  const [importBody, imported] = await submit('scenes/import', () => setFile(file.suggestedFilename(), content))
  await uncertain.waitFor({ state: 'hidden' })
  assert.ok(importBody.request_id)
  assert.deepEqual(submissions, [importBody.request_id, importBody.request_id])
  assert.equal(imported.id, committed.id)
  assert.deepEqual(imported.persistence, committed.persistence)
  console.log('PASS  导入已落盘但回执丢失，未自动重发，手动重试取回原实例与存档时间')
  assert.notEqual(imported.id, created.id)
  assert.equal(imported.time, paused.time)
  assert.equal(imported.state, 'PAUSED')
  const [, faster] = await submit(`runs/${imported.id}/control`,
    () => sky.getByLabel('仿真运行倍速').selectOption('120'))
  assert.equal(faster.speed, 120)
  assert.equal(faster.state, 'PAUSED')
  await control(imported, '继续运行', 'RUNNING')
  const summary = sky.getByLabel('本次运行摘要')
  await summary.waitFor({ timeout: 45000 })
  assert.match(await summary.innerText(), /自然结束[\s\S]*已送达 3 单/)
  const stopped = await (await sky.request.get(`${base}/api/delivery/runs/${imported.id}`)).json()
  assert.equal(stopped.state, 'STOPPED')
  assert.equal(stopped.end_reason, 'COMPLETED')
  assert.equal(stopped.metrics.delivered, 3)
  assert.equal(stopped.events.filter(e => e.kind === 'RETURNED').length, 3)
  assert.equal(stopped.events.filter(e => e.kind === 'COMPLETED').length, 1)
  assert.ok(stopped.drones.length && stopped.drones.every(d => d.phase === '站内待命' && d.order_id === null))
  await button('定位机队').click()
  await button('全城视角').click()
  await summary.scrollIntoViewIfNeeded()
  await checkOfflineLegend('.delivery-map-stage', '.delivery-map-key')
  await capture(sky, 'delivery')
  async function post(path, data) {
    const response = await sky.request.post(base + '/api/delivery/' + path, { data })
    assert.equal(response.status(), 200)
    return response.json()
  }
  const stopAgain = await post(`runs/${imported.id}/control`, { action: 'stop' })
  assert.deepEqual(stopAgain.persistence, stopped.persistence)
  const retry = await post('scenes/import', importBody)
  assert.equal(retry.id, imported.id)
  assert.deepEqual(retry.persistence, stopped.persistence)
  console.log('PASS  创建、暂停、只读轮询、下载、导入纠错、恢复、三单送达、返站、自然结束与重试一致性')

  // Reopen the paused run, then view a different archive without switching the live owner.
  assert.equal(await remembered(), imported.id)
  await sky.locator('.delivery-run-history > summary').click()
  await button('查看实验 ' + created.id).click()
  const opened = sky.waitForResponse(r => r.url().endsWith('/api/delivery/runs/' + created.id))
  await button('进入该运行的实时控制').click()
  const restored = await (await opened).json()
  assert.ok(restored.plan)
  assert.deepEqual(restored.persistence, paused.persistence)
  await button('继续运行').waitFor()
  assert.equal(await remembered(), created.id)
  await button('查看实验 ' + imported.id).click()
  await button('查看回放').click()
  const dialog = sky.getByRole('dialog', { name: '三维历史实验回放' })
  await dialog.getByText(imported.id, { exact: true }).waitFor()
  await dialog.getByLabel('历史回放播放器').waitFor()
  const timeline = dialog.getByLabel('历史回放时间轴')
  // Chrome rounds the decimal representation of range input values.
  const atEdge = async edge => Math.abs(Number(await timeline.inputValue()) - Number(await timeline.getAttribute(edge))) < 1e-6
  await timeline.press('End')
  assert.ok(await atEdge('max'))
  await button('回到实验起点').click()
  assert.ok(await atEdge('min'))
  await timeline.click()
  assert.ok(!await atEdge('min') && !await atEdge('max'))
  await checkOfflineLegend('.history-replay-map-stage', '.history-replay-map-key')
  await capture(sky, 'replay')
  assert.equal(await remembered(), created.id)
  const resumedPoll = poll()
  await button('退出回放').click()
  const afterReplay = await (await resumedPoll).json()
  assert.equal(afterReplay.id, created.id)
  assert.deepEqual(afterReplay.persistence, paused.persistence)
  const originalStop = await control(created, '结束运行', 'STOPPED')
  assert.equal(originalStop.end_reason, 'MANUAL')
  assert.equal(originalStop.metrics.delivered, 0)
  await summary.filter({ hasText: '手动结束' }).waitFor()
  await summary.scrollIntoViewIfNeeded()
  await capture(sky, 'manual')
  const duplicate = await post('runs', payload)
  assert.equal(duplicate.id, created.id)
  assert.equal(duplicate.state, 'STOPPED')
  assert.deepEqual(duplicate.persistence, originalStop.persistence)
  const list = await sky.request.get(base + '/api/delivery/runs')
  assert.equal((await list.json()).runs.length, 2)
  await sky.goto('about:blank')
  await sky.close()
  console.log('PASS  从历史切回暂停实例、独立回放另一份存档、退出恢复与重新结束')
}
