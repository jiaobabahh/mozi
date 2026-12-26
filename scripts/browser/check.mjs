import assert from 'node:assert/strict'
import { join } from 'node:path'
import { chromium } from 'playwright-core'
import { checkDesks } from './desks.mjs'
import { checkSimulation } from './simulation.mjs'
import { checkPlatform } from './platform.mjs'
import { checkShell } from './platform-shell.mjs'
import { checkMapTiles } from './map-tiles.mjs'

const [, , deskUrl, skyUrl, output] = process.argv
const executablePath = process.env.MOZI_BROWSER_PATH
const browser = await chromium.launch({
  ...(executablePath ? { executablePath } : { channel: 'chrome' }),
  headless: true,
  args: ['--enable-unsafe-swiftshader', '--disable-background-timer-throttling'],
})

const failures = []
const origins = new Set([deskUrl, skyUrl])
async function page() {
  const tab = await browser.newPage({ viewport: { width: 1536, height: 960 }, locale: 'zh-CN' })
  tab.setDefaultTimeout(15000)
  tab.on('pageerror', error => failures.push(error.message))
  tab.on('response', response => {
    const url = new URL(response.url())
    if (origins.has(url.origin) && response.status() >= 400 && url.pathname !== '/favicon.ico') {
      failures.push([url.pathname, response.status()])
    }
  })
  await tab.route('**/*', route => {
    const url = new URL(route.request().url())
    if (url.protocol.startsWith('http') && !origins.has(url.origin)) return route.abort()
    return route.continue()
  })
  return tab
}

async function capture(tab, name) {
  if (!output) return
  // Let the camera finish its flight before capturing the requested evidence.
  if (['delivery', 'replay', 'ui-simulation', 'ui-overview', 'ui-experiment', 'ui-expert', 'ui-cities'].includes(name)) await tab.waitForTimeout(1000)
  await tab.screenshot({ path: join(output, name + '.png'), fullPage: name === 'platform-mobile' })
}

try {
  const fixture = { page, capture }
  if (deskUrl === '--platform') {
    await checkMapTiles(skyUrl, fixture)
    await checkShell(skyUrl, fixture)
    await checkPlatform(skyUrl, fixture)
  } else {
    const order = await checkDesks(deskUrl, fixture)
    // Exactly one intentionally incorrect pickup code is part of the journey.
    assert.deepEqual(failures, [[`/api/orders/${order}/actions`, 422]])
    failures.length = 0
    await checkSimulation(skyUrl, fixture)
  }
  assert.deepEqual(failures, [])
  console.log('PASS  本机浏览器验收完成，未出现未预期的页面错误或 HTTP 错误')
} finally {
  await browser.close()
}
