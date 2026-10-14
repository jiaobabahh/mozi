import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { transformWithOxc } from 'vite'

const componentUrl = new URL('../src/components/ScenarioPlayDock.tsx', import.meta.url)

function count(html, needle) {
  return html.split(needle).length - 1
}

async function loadScenarioDock() {
  const source = await readFile(componentUrl, 'utf8')
  const { code, errors } = await transformWithOxc(source, 'ScenarioPlayDock.tsx', { lang: 'tsx' })
  assert.deepEqual(errors ?? [], [], 'ScenarioPlayDock.tsx 应能被无错误编译')
  const root = path.dirname(fileURLToPath(new URL('../package.json', import.meta.url)))
  const dir = await mkdtemp(path.join(root, '.scenario-dock-test-'))
  const file = path.join(dir, 'ScenarioPlayDock.mjs')
  await writeFile(file, code)
  const { ScenarioPlayDock } = await import(pathToFileURL(file).href)
  return { ScenarioPlayDock, source, cleanup: () => rm(dir, { recursive: true, force: true }) }
}

function renderDock(ScenarioPlayDock, props) {
  return renderToStaticMarkup(
    createElement(ScenarioPlayDock, {
      onPlayScenario: () => {},
      onToggleCollapsed: () => {},
      isRunning: false,
      ...props,
    }),
  )
}

test('业务场景入口可收起展开并保留原有连接状态逻辑', async (t) => {
  const { ScenarioPlayDock, source, cleanup } = await loadScenarioDock()
  t.after(cleanup)

  // 遥测未连接 · 展开：保留“等待遥测连接后体验”提示，场景入口保持禁用。
  const waiting = renderDock(ScenarioPlayDock, { connected: false, collapsed: false })
  assert.ok(waiting.startsWith('<nav class="scenario-dock" aria-label="一键业务场景演示">'))
  assert.ok(waiting.includes('<span>等待遥测连接后体验</span>'))
  assert.equal(count(waiting, 'class="scenario-card'), 3)
  assert.equal(count(waiting, 'disabled=""'), 3, '未连接时三个场景入口都应禁用')
  assert.ok(waiting.includes('class="scenario-dock-toggle" type="button" aria-expanded="true" aria-label="收起业务场景入口"'))
  assert.ok(waiting.includes('<span>收起</span>'))
  assert.ok(waiting.includes('lucide-chevron-down'), '展开态按钮显示收起箭头')

  // 收起：移除遮挡地图的场景卡片，仅保留提示条与展开按钮。
  const collapsed = renderDock(ScenarioPlayDock, { connected: false, collapsed: true })
  assert.ok(collapsed.startsWith('<nav class="scenario-dock is-collapsed" aria-label="一键业务场景演示">'))
  assert.equal(count(collapsed, 'class="scenario-card'), 0, '收起后不再渲染遮挡地图的场景卡片')
  assert.ok(collapsed.includes('aria-expanded="false" aria-label="展开业务场景入口，等待遥测连接后体验"'))
  assert.ok(collapsed.includes('class="scenario-dock-status"'), '收起后仍显示遥测连接状态')
  assert.ok(collapsed.includes('<span class="scenario-dock-collapsed-label">场景</span>'))
  assert.equal(count(collapsed, 'class="scenario-dock-toggle"'), 1, '收起后只保留一个紧凑入口')
  assert.ok(collapsed.length < waiting.length, '收起后地图遮挡面积明显减小')

  // 遥测连接后 · 展开：恢复一键体验入口且可以点击。
  const ready = renderDock(ScenarioPlayDock, { connected: true, collapsed: false })
  assert.ok(ready.includes('<span>一键体验业务场景</span>'))
  assert.equal(count(ready, 'class="scenario-card'), 3)
  assert.equal(count(ready, 'disabled=""'), 0, '连接后场景入口应可点击')

  // 演示运行期间仍保持禁用，原有逻辑不变。
  const running = renderDock(ScenarioPlayDock, { connected: true, isRunning: true })
  assert.equal(count(running, 'disabled=""'), 3, '演示运行期间场景入口仍禁用')

  assert.match(source, /onClick=\{onToggleCollapsed\}/, '收起按钮应连接到父级折叠状态')
})
