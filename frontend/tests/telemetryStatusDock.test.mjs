import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { transformWithOxc } from 'vite'
import { describeConnection } from '../src/services/connectionStatus.ts'

const componentUrl = new URL('../src/components/TelemetryStatusDock.tsx', import.meta.url)

function count(html, needle) {
  return html.split(needle).length - 1
}

async function loadDock() {
  const source = await readFile(componentUrl, 'utf8')
  const { code, errors } = await transformWithOxc(source, 'TelemetryStatusDock.tsx', { lang: 'tsx' })
  assert.deepEqual(errors ?? [], [], 'TelemetryStatusDock.tsx 应能被无错误编译')
  const root = path.dirname(fileURLToPath(new URL('../package.json', import.meta.url)))
  const dir = await mkdtemp(path.join(root, '.telemetry-dock-test-'))
  const file = path.join(dir, 'TelemetryStatusDock.mjs')
  await writeFile(file, code)
  const { TelemetryStatusDock } = await import(pathToFileURL(file).href)
  return { TelemetryStatusDock, source, cleanup: () => rm(dir, { recursive: true, force: true }) }
}

function renderDock(TelemetryStatusDock, props) {
  return renderToStaticMarkup(
    createElement(TelemetryStatusDock, {
      connection: describeConnection('connected'),
      telemetryUrl: 'ws://localhost:5173/ws/telemetry',
      aircraftCount: 4,
      groundVehicleCount: 1,
      replaying: false,
      open: false,
      onToggle: () => {},
      onReconnect: () => {},
      ...props,
    }),
  )
}

test('地图连接状态面板默认收起，展开后才占用地图版面', async (t) => {
  const { TelemetryStatusDock, source, cleanup } = await loadDock()
  t.after(cleanup)

  // 默认收起：只剩一个靠边小按钮，不渲染任何面板内容。
  const collapsed = renderDock(TelemetryStatusDock, {})
  assert.equal(count(collapsed, 'class="connection-dock-panel"'), 0, '收起时不应渲染遮挡地图的面板')
  assert.ok(collapsed.includes('aria-expanded="false"'))
  assert.ok(collapsed.includes('aria-label="连接状态：已连接"'))
  assert.ok(collapsed.includes('<span>已连接</span>'), '收起时仍能看到链路标签')
  assert.ok(collapsed.includes('lucide-chevron-down'), '收起态显示展开箭头')
  assert.equal(count(collapsed, 'disabled=""'), 0)

  // 展开 · 已连接：展示机队规模、遥测通道与 PX4 桥，但不出重连按钮。
  const connected = renderDock(TelemetryStatusDock, { open: true })
  assert.ok(connected.includes('aria-expanded="true"'))
  assert.ok(connected.includes('id="connection-dock-panel"'))
  assert.ok(connected.includes('实时遥测已连接'))
  assert.ok(connected.includes('<dt>在空飞行器</dt><dd>4 架</dd>'))
  assert.ok(connected.includes('<dt>地面接驳车</dt><dd>1 辆</dd>'))
  assert.ok(connected.includes('ws://localhost:5173/ws/telemetry'), '展示遥测通道便于排查连不上问题')
  assert.ok(connected.includes('<dt>PX4 物理桥</dt><dd>未上报</dd>'))
  assert.equal(count(connected, 'class="connection-dock-action"'), 0, '链路正常时不应出现重连按钮')
  assert.ok(connected.includes('链路正常，无需操作。'))
  assert.ok(connected.includes('lucide-chevron-up'), '展开态显示收起箭头')
  assert.ok(connected.length > collapsed.length, '展开后信息量应大于收起态')

  // 展开 · 502 网关失败：给出后端错误详情与手动重连入口。
  const failed = renderDock(TelemetryStatusDock, {
    open: true,
    connection: describeConnection('disconnected', 5, '后端服务不可达（网关 502）'),
  })
  assert.ok(failed.includes('连接失败'))
  assert.ok(failed.includes('后端服务不可达（网关 502）'), '应直接展示后端/网关原因')
  assert.ok(failed.includes('立即重连'))
  assert.equal(count(failed, 'class="connection-dock-action"'), 1)
  assert.ok(
    failed.includes('请确认后端已启动并监听 127.0.0.1:8001'),
    '失败时给出可执行的排查提示',
  )

  // 展开 · 连接中：只提示进度，不出现手动重连按钮。
  const connecting = renderDock(TelemetryStatusDock, {
    open: true,
    connection: describeConnection('connecting', 2),
  })
  assert.ok(connecting.includes('第 2 次重连中…'))
  assert.equal(count(connecting, 'class="connection-dock-action"'), 0)
  assert.ok(connecting.includes('正在自动重连，请稍候…'))

  // PX4 桥异常与回放提示沿用原有信息，不因收纳而丢失。
  const px4Alert = renderDock(TelemetryStatusDock, {
    open: true,
    px4Status: {
      enabled: true,
      connection_state: 'ERROR',
      connection_url: 'udpin:0.0.0.0:14550',
      last_heartbeat: null,
      error: '串口读取超时',
      position_valid: false,
    },
    replaying: true,
  })
  assert.ok(px4Alert.includes('PX4 桥：串口读取超时'))
  assert.ok(px4Alert.includes('历史遥测回放'))

  assert.match(source, /onClick=\{onToggle\}/, '按钮应连接父级折叠状态')
  assert.match(source, /onClick=\{onReconnect\}/, '重连按钮应连接父级重连逻辑')
  assert.doesNotMatch(source, /telemetryStore/, '组件应通过 props 接收链路信息，保持可测试且不直连浏览器 API')
})
