import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

test('协同面板区分订单和趟次，按权限与运行状态限制同步和故障演练', async t => {
  const vite = await createServer({ configFile: false, server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true } })
  t.after(() => vite.close())
  const { LiveDeliveryControls } = await vite.ssrLoadModule('/src/components/LiveDeliveryControls.tsx')
  const orders = ['甲', '乙'].map((id, index) => ({ id, payload_kg: 0.5, state: index ? '配送中' : '已送达',
    candidates: [], drone_id: 'D', estimated_delivery_at: 12 + index * 10, created_at: 0, deadline_at: 120, accepted: true }))
  const job = { id: '甲', drone_id: 'D', start: 2, delivered_at: 22, return_at: 40, round: 1, payload_kg: 1,
    manifest: orders.map((o, index) => ({ ...o, delivered_at: o.estimated_delivery_at, battery_at_delivery: 80 - index * 7 })),
    battery_before: 89, battery_after: 70, battery_at_delivery: 73, separation_seconds: 2, distance_m: 174 }
  const run = { id: 'run', state: 'PAUSED', orders, time: 17, speed: 1, events: [], metrics: {}, faults: [], zones: [],
    input_events: [{ order_id: '丙', release_at: 17, deadline_at: 130, deadline_seconds: 113, dropoff: [2, 3], payload_kg: 1 }],
    continuous: { source: 'orders', coordinated: true, next_release_at: 17, rounds: 1, returned: 0, charge_seconds: 0, queued: 0 },
    plan: { optimized: { jobs: [job] } }, drones: [{ id: 'D', order_id: '乙', phase: '配送中', battery: 75 }],
    coordination: { trips: 1, pooled_trips: 1, pooled_orders: 2, saved_m: 24, staggered_trips: 1, delay_seconds: 2,
      reassigned: 0, manual: 0, flown_m: 128, empty_m: 27, energy_pct: 14, utilization_pct: 87 } }
  const link = { id: run.id, source: 'orders', sources: [{ task: '丙', synced: true, store: '南店', station: '南站' }] }
  const render = (snapshot, readOnly = false, linked = link) => renderToStaticMarkup(createElement(LiveDeliveryControls,
    { live: { state: { snapshot, selectedId: '甲' }, session: {} }, readOnly, linked, config: {} }))
  const html = render(run)
  for (const text of ['拼单 1 趟', '已送达', '配送中', '同趟订单', '本单送达 80.0%', '错峰起飞', '同步待派单',
    '模拟设备故障', '已同步 · 待释放', '南店 → 南站']) assert.ok(html.includes(text), text)
  assert.doesNotMatch(render(run, true), /模拟设备故障|同步待派单/)
  assert.doesNotMatch(render({ ...run, state: 'STOPPED' }), /模拟设备故障|同步待派单/)
  assert.doesNotMatch(render(run, false, { ...link, id: 'another' }), /同步待派单/)
  assert.doesNotMatch(render({ ...run, continuous: { ...run.continuous, source: 'sample' } }), /同步待派单/)
  assert.match(render({ ...run, state: 'RUNNING' }), /<button[^>]*disabled[^>]*>模拟设备故障/)
})
