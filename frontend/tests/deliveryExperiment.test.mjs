import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { transformWithOxc } from 'vite'

test('experiment view reports planned work rather than completed deliveries, including empty results', async t => {
  const root = path.dirname(fileURLToPath(new URL('../package.json', import.meta.url)))
  const directory = await mkdtemp(path.join(root, '.delivery-experiment-test-'))
  assert.equal(path.dirname(path.resolve(directory)), path.resolve(root))
  t.after(() => rm(directory, { recursive: true, force: true }))
  const source = await readFile(new URL('../src/components/DeliveryExperiment.tsx', import.meta.url), 'utf8')
  const { code } = await transformWithOxc(source, 'DeliveryExperiment.tsx', { lang: 'tsx' })
  const file = path.join(directory, 'DeliveryExperiment.mjs')
  await writeFile(file, code)
  const { DeliveryExperiment } = await import(pathToFileURL(file).href)
  const strategy = { jobs: [{ id: 'first' }], rejected: [], total_distance_m: 12500, average_delivery_seconds: 720 }
  const html = renderToStaticMarkup(createElement(DeliveryExperiment, { plan: {
    city_name: '测试城市', optimized: strategy, baseline: { ...strategy, total_distance_m: 18000 },
  } }))
  assert.ok(html.includes('尚未代表实际配送完成'))
  assert.ok(html.includes('可执行订单'))
  assert.ok(html.includes('12.50 公里'))
  assert.ok(html.includes('18.00 公里'))
  assert.ok(html.includes('12.00 分钟'))
  assert.ok(html.includes('柱状图从零开始'))
  const empty = { jobs: [], rejected: [{ id: 'rejected' }], total_distance_m: 0, average_delivery_seconds: null }
  const emptyHtml = renderToStaticMarkup(createElement(DeliveryExperiment, { plan: { city_name: '无可行方案', optimized: empty, baseline: empty } }))
  assert.ok(!emptyHtml.includes('NaN') && !emptyHtml.includes('Infinity'))
  assert.ok(emptyHtml.includes('未派出'))
})
