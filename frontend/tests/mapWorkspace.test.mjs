import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Cesium from 'cesium'
import { chinaCameraView, constrainChinaPosition, installChinaCamera, returnToChina } from '../src/services/mapWorkspace.ts'

test('national camera frames the China region without changing its data bounds', () => {
  const rectangle = chinaCameraView().destination
  assert.equal(Cesium.Math.toDegrees(rectangle.west), 72)
  assert.ok(Math.abs(Cesium.Math.toDegrees(rectangle.south) - 15) < 1e-9)
  assert.equal(Cesium.Math.toDegrees(rectangle.east), 136)
  assert.equal(Cesium.Math.toDegrees(rectangle.north), 54)
  assert.deepEqual(constrainChinaPosition(114.05, 22.54), { lon: 114.05, lat: 22.54 })
  assert.deepEqual(constrainChinaPosition(-100, -50), { lon: 65, lat: -5 })
})

test('browsing limits preserve height and orientation, skip tracked aircraft, and release the listener', () => {
  const commands = []
  const viewer = {
    trackedEntity: undefined,
    isDestroyed: () => false,
    camera: { moveEnd: new Cesium.Event(), positionCartographic: Cesium.Cartographic.fromDegrees(160, 70, 5000),
      heading: .1, pitch: -.8, roll: 0, setView: command => commands.push(command) },
    scene: { screenSpaceCameraController: { enableInputs: true }, requestRender() {} },
  }
  const remove = installChinaCamera(viewer)
  viewer.trackedEntity = { id: 'in-flight' }
  viewer.camera.moveEnd.raiseEvent()
  assert.equal(commands.length, 0)
  viewer.trackedEntity = undefined
  viewer.scene.screenSpaceCameraController.enableInputs = false
  viewer.camera.moveEnd.raiseEvent()
  assert.equal(commands.length, 0)
  viewer.scene.screenSpaceCameraController.enableInputs = true
  viewer.camera.moveEnd.raiseEvent()
  const fixed = Cesium.Cartographic.fromCartesian(commands[0].destination)
  assert.ok(Math.abs(fixed.height - 5000) < 1e-5)
  assert.ok(Math.abs(Cesium.Math.toDegrees(fixed.longitude) - 145) < 1e-6)
  assert.deepEqual(commands[0].orientation, { heading: .1, pitch: -.8, roll: 0 })
  remove()
  assert.equal(viewer.camera.moveEnd.numberOfListeners, 0)
})

test('global reset cancels flight and clears tracking before moving the camera', t => {
  const originalWindow = Object.getOwnPropertyDescriptor(globalThis, 'window')
  Object.defineProperty(globalThis, 'window', { configurable: true, value: { matchMedia: () => ({ matches: true }) } })
  t.after(() => {
    if (originalWindow) Object.defineProperty(globalThis, 'window', originalWindow)
    else delete globalThis.window
  })
  const commands = []
  const viewer = { trackedEntity: { id: 'drone' }, isDestroyed: () => false,
    camera: { cancelFlight: () => commands.push('cancel'), flyTo: command => commands.push(command) } }
  returnToChina(viewer)
  assert.equal(viewer.trackedEntity, undefined)
  assert.equal(commands[0], 'cancel')
  assert.equal(commands[1].duration, 0)
  assert.ok(commands[1].destination instanceof Cesium.Rectangle)
})
