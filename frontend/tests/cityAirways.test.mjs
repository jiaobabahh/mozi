import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'
import { indexAirways, validNetwork, validOptimization } from '../src/services/cityAirways.ts'

const network = {
  revision: 2, layers: [120, 160, 200], closed: ['E4'], reroutes: 1,
  nodes: ['A', 'B', 'C', 'D', 'E'].map((id, i) => ({ id, lon: 114 + i / 100, lat: 22, kind: 'junction' })),
  edges: ['E1', 'E2', 'E3', 'E4'].map((id, i) => ({
    id, a: 'ABCD'[i], b: 'BCDE'[i], distance_m: 800 + i * 120, closed: i === 3,
  })),
  last_change: { edge_id: 'E4', closed: true, at: 3,
    changes: [{ drone_id: 'D1', delta_m: 360, delta_seconds: -2.5 }] },
}
const stats = { waves: 2, evaluated: 40, limited: true, assigned: 5, greedy_assigned: 4,
  distance_m: 5670, greedy_distance_m: 5200 }
const job = { drone_id: 'D1', depart_at: 30, delivered_at: 60, timeline: [
  { time: 0 }, { time: 10, edge_id: 'E1' }, { time: 30 }, { time: 40, edge_id: 'E2' },
  { time: 45, edge_id: 'E1' }, { time: 60 }, { time: 70, edge_id: 'E3' },
] }

test('城市航网拒绝缺失节点、错误的封闭标记和损坏的改线或优化数据', () => {
  assert.equal(validNetwork(network), true)
  assert.equal(validOptimization(stats), true)
  for (const change of [{ nodes: network.nodes.slice(1) }, { closed: [] }, { closed: ['E4', 'E5'] },
    { layers: [NaN] }, { revision: -1 }, { last_change: { ...network.last_change, changes: [null] } }]) {
    assert.equal(validNetwork({ ...network, ...change }), false)
  }
  assert.equal(validOptimization({ ...stats, limited: 'true' }), false)
  assert.equal(validOptimization({ ...stats, greedy_distance_m: Infinity }), false)
})

test('按到达点标注前一段，默认未来航段，去重但保留后续再次经过与已封闭航段', () => {
  const choices = indexAirways(network, [job])
  const ids = time => choices(time).map(option => option.edge.id)
  assert.deepEqual(ids(1), ['E2', 'E3', 'E1', 'E4'])
  assert.equal(choices(2), choices(9))
  assert.equal(choices(9)[2].passage.phase, '取货')
  assert.equal(choices(9)[2].flying, true)
  assert.deepEqual(ids(10), ['E2', 'E1', 'E3', 'E4'])
  assert.equal(choices(10)[1].passage.phase, '配送')
  assert.deepEqual(ids(30), ['E1', 'E3', 'E2', 'E4'])
  assert.deepEqual(ids(45), ['E3', 'E4'])
  assert.equal(choices(60)[0].passage.phase, '返站')
  assert.deepEqual(ids(70), ['E4'])
  assert.deepEqual(ids(1), ['E2', 'E3', 'E1', 'E4'])
  assert.deepEqual(indexAirways(network, [{ ...job, cancelled_at: 0 }])(2).map(o => o.edge.id), ['E4'])
})

test('航路面板展示同轮对比、封闭和改线效果，仅可写运行与暂停状态可调整', async t => {
  const vite = await createServer({ configFile: false, server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true } })
  t.after(() => vite.close())
  const { CityAirwaysPanel } = await vite.ssrLoadModule('/src/components/CityAirwaysPanel.tsx')
  const run = { id: 'R', state: 'RUNNING', continuous: { city_network: true, coordinated: true },
    plan: { network, optimized: { optimization: stats } } }
  const render = (snapshot, readOnly, selectedEdge = 'E2') => renderToStaticMarkup(createElement(CityAirwaysPanel, {
    live: { state: { snapshot, selectedEdge, airwayChoices: indexAirways(network, [job])(3) }, session: {} },
    readOnly, linked: { devices: [{ alias: 'D1', device: '城市一号' }] },
  }))
  const html = render(run, false)
  for (const phrase of ['城市航路网络', '120 / 160 / 200 米', '已封闭 · E4', '封闭航段', 'E2 · 城市一号 · 配送待飞',
    '全局优化', '贪心策略', '5.67 公里', '搜索受限', '里程 +360 米', '用时 -2.5 秒']) assert.ok(html.includes(phrase), phrase)
  assert.match(render({ ...run, state: 'PAUSED' }, false, 'E4'), /恢复航段/)
  assert.doesNotMatch(render(run, true), /航段选择|封闭航段|恢复航段/)
  assert.doesNotMatch(render({ ...run, state: 'STOPPED' }, false), /航段选择|封闭航段|恢复航段/)
  assert.doesNotMatch(render({ ...run, state: 'READY' }, false), /航段选择|封闭航段|恢复航段/)
  assert.equal(render({ ...run, continuous: { coordinated: true } }, false), '')
})
