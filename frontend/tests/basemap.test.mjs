import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Cesium from 'cesium'
import { configureMap } from '../src/services/basemap.ts'

Cesium.buildModuleUrl.setBaseUrl('http://localhost/cesium/')

function mapFixture() {
  const layers = [], notices = []
  const scene = { globe: { tileLoadProgressEvent: new Cesium.Event(), tilesLoaded: false },
    screenSpaceCameraController: { enableInputs: true }, requestRender() {} }
  const viewer = {
    scene,
    entities: { unchanged: true },
    camera: { unchanged: true, moveStart: new Cesium.Event(), moveEnd: new Cesium.Event(),
      positionCartographic: Cesium.Cartographic.fromDegrees(114, 22, 17000) },
    isDestroyed: () => false,
    imageryLayers: {
      addImageryProvider(provider) {
        const layer = { imageryProvider: provider }
        layers.push(layer)
        return layer
      },
      remove(layer) {
        const index = layers.indexOf(layer)
        if (index < 0) return false
        layers.splice(index, 1)
        return true
      },
    },
    container: {
      dataset: {},
      setAttribute(name, value) { if (name === 'data-basemap') this.dataset.basemap = value },
      removeAttribute(name) { if (name === 'data-basemap') delete this.dataset.basemap },
      ownerDocument: {
        createElement() {
          return { setAttribute() {}, append(child) { this.child = child }, remove() { notices.splice(notices.indexOf(this), 1) } }
        },
      },
      appendChild(node) { notices.push(node) },
    },
  }
  return { viewer, layers, notices }
}

function fail(provider, count = 3) {
  for (let x = 0; x < count; x++) {
    provider.errorEvent.raiseEvent(new Cesium.TileProviderError(provider, 'tile unavailable', x, 0, 0))
  }
}

test('failed Tianditu tiles switch to the same backup across pages without changing missions or camera', async () => {
  const first = mapFixture()
  const camera = first.viewer.camera, entities = first.viewer.entities
  const remove = configureMap(first.viewer, 'test-token-fallback')
  const providers = first.layers.slice(1).map(layer => layer.imageryProvider)
  assert.equal(first.viewer.container.dataset.basemap, 'tianditu')
  fail(providers[0], 2)
  await Promise.resolve()
  assert.equal(first.viewer.container.dataset.basemap, 'tianditu')
  fail(providers[1], 1)
  await Promise.resolve()

  assert.equal(first.viewer.container.dataset.basemap, 'openstreetmap')
  assert.equal(first.layers.length, 2)
  assert.match(first.layers[0].imageryProvider.url, /NaturalEarthII/)
  assert.equal(new URL(first.layers[1].imageryProvider.url).hostname, 'tile.openstreetmap.org')
  assert.equal(first.viewer.camera, camera)
  assert.equal(first.viewer.entities, entities)
  assert.equal(first.notices[0].hidden, false)
  assert.ok(providers.every(provider => provider.errorEvent.numberOfListeners === 0))

  const next = mapFixture()
  const removeNext = configureMap(next.viewer, 'test-token-fallback')
  assert.equal(next.viewer.container.dataset.basemap, 'openstreetmap')
  assert.equal(next.layers[1].imageryProvider.url, first.layers[1].imageryProvider.url)
  remove()
  removeNext()
})

test('backup failure retains local map and clearly reports its lack of street details', async () => {
  const { viewer, layers, notices } = mapFixture()
  const remove = configureMap(viewer)
  fail(layers[1].imageryProvider)
  await Promise.resolve()
  assert.equal(viewer.container.dataset.basemap, 'offline')
  assert.equal(layers.length, 1)
  assert.match(layers[0].imageryProvider.url, /^http:\/\/localhost\/cesium\/Assets\/Textures\/NaturalEarthII/)
  assert.equal(notices[0].hidden, false)
  assert.match(notices[0].textContent, /暂无街道细节/)
  notices[0].child.onclick()
  assert.equal(viewer.container.dataset.basemap, 'openstreetmap')
  assert.equal(layers.length, 2)
  assert.ok(viewer.camera.unchanged && viewer.entities.unchanged)
  remove()
})

test('loading follows tile progress and releasing a map removes its loading and camera listeners', () => {
  const { viewer, notices } = mapFixture()
  const remove = configureMap(viewer)
  assert.equal(notices[0].hidden, false)
  assert.match(notices[0].textContent, /正在加载/)
  viewer.scene.globe.tileLoadProgressEvent.raiseEvent(0)
  assert.equal(notices[0].hidden, true)
  assert.equal(viewer.camera.moveStart.numberOfListeners, 1)
  assert.equal(viewer.camera.moveEnd.numberOfListeners, 2)
  remove()
  assert.equal(viewer.scene.globe.tileLoadProgressEvent.numberOfListeners, 0)
  assert.equal(viewer.camera.moveEnd.numberOfListeners, 0)
  assert.equal(viewer.camera.moveStart.numberOfListeners, 0)
})

test('street requests wait for the zoom to settle and share one limit across layers', async t => {
  const { viewer, layers } = mapFixture()
  const request = t.mock.method(Cesium.UrlTemplateImageryProvider.prototype, 'requestImage', async () => ({}))
  const remove = configureMap(viewer, 'test-street-zoom')
  const map = layers[1].imageryProvider, labels = layers[2].imageryProvider
  viewer.camera.moveStart.raiseEvent()
  assert.equal(map.requestImage(1, 1, 15), undefined)
  assert.equal(labels.requestImage(1, 1, 15), undefined)
  assert.equal(request.mock.callCount(), 0)
  viewer.camera.moveEnd.raiseEvent()
  const results = Array.from({ length: 15 }, (_, i) => (i % 2 ? labels : map).requestImage(i, 1, 16))
  assert.equal(request.mock.callCount(), 6)
  await Promise.all(results)
  await map.requestImage(1, 1, 17)
  assert.equal(request.mock.callCount(), 7)
  remove()
})

test('an online timeout falls back even when a stalled request never raises a tile error', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { viewer, layers } = mapFixture()
  const remove = configureMap(viewer, 'test-stalled-source')
  t.mock.timers.tick(20000)
  await Promise.resolve()
  assert.equal(viewer.container.dataset.basemap, 'openstreetmap')
  t.mock.timers.tick(20000)
  await Promise.resolve()
  assert.equal(viewer.container.dataset.basemap, 'offline')
  assert.equal(layers.length, 1)
  remove()
})

test('leaving a map cancels a pending fallback and releases its layers, status and listeners', async () => {
  const { viewer, layers, notices } = mapFixture()
  const remove = configureMap(viewer, 'test-token-dispose')
  const providers = layers.slice(1).map(layer => layer.imageryProvider)
  fail(providers[0])
  remove()
  viewer.isDestroyed = () => true
  await Promise.resolve()
  remove()
  assert.equal(layers.length, 0)
  assert.equal(notices.length, 0)
  assert.equal(viewer.container.dataset.basemap, undefined)
  assert.ok(providers.every(provider => provider.errorEvent.numberOfListeners === 0))
})

test('missing local map resources remain visible after online fallback and later tile progress', async () => {
  const { viewer, layers, notices } = mapFixture()
  const remove = configureMap(viewer)
  fail(layers[0].imageryProvider, 1)
  fail(layers[1].imageryProvider)
  await Promise.resolve()
  viewer.scene.globe.tileLoadProgressEvent.raiseEvent(0)
  assert.equal(viewer.container.dataset.basemap, 'offline')
  assert.match(notices[0].textContent, /基础地图资源加载失败/)
  assert.equal(notices[0].hidden, false)
  remove()
})
