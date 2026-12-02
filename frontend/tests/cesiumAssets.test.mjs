import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import config from '../vite.config.ts'

test('Cesium serves real assets when Vite starts from the repository root', async t => {
  const previousDirectory = process.cwd()
  process.chdir(fileURLToPath(new URL('../../', import.meta.url)))
  t.after(() => process.chdir(previousDirectory))
  const plugin = config.plugins.flat().find(plugin => plugin.name === 'vite-plugin-cesium')
  assert.ok(plugin)
  const mounts = []
  plugin.configureServer({ middlewares: { use: (path, handler) => mounts.push({ path, handler }) } })
  const mount = mounts.find(mount => mount.path === '/cesium/')
  assert.ok(mount)
  const server = createServer((req, res) => {
    req.url = req.url.slice('/cesium'.length)
    mount.handler(req, res, () => { res.statusCode = 404; res.end('Missing Cesium asset') })
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise(resolve => { server.closeAllConnections(); server.close(resolve) }))
  const base = `http://127.0.0.1:${server.address().port}/cesium/`
  for (const [path, type, signature] of [
    ['Assets/Images/ion-credit.png', 'image/png', [137, 80, 78, 71]],
    ['Assets/Textures/NaturalEarthII/0/0/0.jpg', 'image/jpeg', [255, 216, 255]],
    ['Assets/Textures/SkyBox/tycho2t3_80_px.jpg', 'image/jpeg', [255, 216, 255]],
    ['Widgets/widgets.css', 'text/css'],
    ['Workers/createBoxGeometry.js', /javascript/],
    ['Assets/approximateTerrainHeights.json', 'application/json'],
  ]) {
    const response = await fetch(base + path)
    assert.equal(response.status, 200, path)
    assert.match(response.headers.get('content-type'), type instanceof RegExp ? type : new RegExp(`^${type}`), path)
    const bytes = new Uint8Array(await response.arrayBuffer())
    if (signature) assert.deepEqual([...bytes.slice(0, signature.length)], signature, path)
    if (path.endsWith('.json')) assert.equal(typeof JSON.parse(new TextDecoder().decode(bytes)), 'object')
    assert.notEqual(new TextDecoder().decode(bytes.slice(0, 15)).toLowerCase(), '<!doctype html>', path)
  }
})
