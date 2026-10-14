import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { transformWithOxc } from 'vite'

const componentUrl = new URL('../src/components/HomeEntry.tsx', import.meta.url)

function count(html, needle) {
  return html.split(needle).length - 1
}

async function loadHomeEntry() {
  const source = await readFile(componentUrl, 'utf8')
  const { code, errors } = await transformWithOxc(source, 'HomeEntry.tsx', { lang: 'tsx' })
  assert.deepEqual(errors ?? [], [], 'HomeEntry.tsx 应能被无错误编译')
  const root = path.dirname(fileURLToPath(new URL('../package.json', import.meta.url)))
  const dir = await mkdtemp(path.join(root, '.home-entry-test-'))
  const file = path.join(dir, 'HomeEntry.mjs')
  await writeFile(file, code)
  const { HomeEntry } = await import(pathToFileURL(file).href)
  return { HomeEntry, source, cleanup: () => rm(dir, { recursive: true, force: true }) }
}

function renderHomeEntry(HomeEntry, props) {
  return renderToStaticMarkup(
    createElement(HomeEntry, {
      open: true,
      aircraftCount: 4,
      missionCount: 2,
      connectionLabel: '连接失败',
      connectionDetail: '后端服务不可达（网关 502）',
      onEnterMap: () => {},
      onOpenTasks: () => {},
      onOpenDevices: () => {},
      onClose: () => {},
      ...props,
    }),
  )
}

test('首页入口提供进入地图 / 查看任务 / 连接设备三个真实入口', async (t) => {
  const { HomeEntry, source, cleanup } = await loadHomeEntry()
  t.after(cleanup)

  // 关闭后不渲染任何遮挡层，用户可以直接用地图。
  assert.equal(renderHomeEntry(HomeEntry, { open: false }), '')

  const html = renderHomeEntry(HomeEntry)
  assert.ok(html.includes('role="dialog"'))
  assert.ok(html.includes('aria-modal="true"'))
  assert.ok(html.includes('请选择要进入的功能'))
  assert.equal(count(html, 'class="home-entry-card"'), 3, '三个入口都是可点击的真实功能')
  assert.ok(html.includes('进入指挥地图'))
  assert.ok(html.includes('查看任务进度'))
  assert.ok(html.includes('当前 2 项任务'))
  assert.ok(html.includes('连接设备状态'))
  assert.ok(html.includes('连接失败 · 后端服务不可达（网关 502）'), '首页直接暴露链路状态，避免进去才发现连不上')
  assert.ok(html.includes('<strong>4</strong> 架飞行器在空'))
  assert.equal(count(html, 'disabled=""'), 0, '首页入口不应有占位/禁用按钮')
  assert.ok(html.includes('aria-label="关闭首页入口"'))

  assert.match(source, /onClick=\{onEnterMap\}/, '进入地图入口应连接镜头复位逻辑')
  assert.match(source, /onClick=\{onOpenTasks\}/, '任务入口应连接任务面板展开逻辑')
  assert.match(source, /onClick=\{onOpenDevices\}/, '设备入口应连接连接状态面板展开逻辑')
  assert.match(source, /onClick=\{onClose\}/, '关闭按钮应连接首页关闭逻辑')
})
