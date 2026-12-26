import test from 'node:test'
import assert from 'node:assert/strict'
import { EntityCollection, Cartographic, Math as GeoMath } from 'cesium'
import { previewCenter, showCenter } from '../src/services/cityPreview.ts'

const first = {id: 'shenzhen', name: '深圳', lon: 114.0579, lat: 22.5431}
const second = {id: 'beijing', name: '北京', lon: 116.4074, lat: 39.9042}

test('preview uses the selected city, never a stale initial city while the catalog loads', () => {
  assert.equal(previewCenter(first.id, [], first), first)
  assert.equal(previewCenter(second.id, [], first), null)
  assert.equal(previewCenter(second.id, [first,second], first), second)
})
test('preview ignores incomplete and out-of-range coordinates in the custom city form', () => {
  for (const [x,y] of [[0,22],[114,0],[136,23],[100,55],[NaN,23],[114,Infinity]]) {
    assert.equal(previewCenter('custom', [], first, x, y), null)
  }
  assert.equal(previewCenter('custom', [], first, 105, 24).lon, 105)
})
test('preview attaches just a location marker, resets the camera and removes only its own entity', () => {
  const entities = new EntityCollection()
  const existing = entities.add({id:'kept'})
  let pose, cancelled = false, rendered = false
  const viewer = {
    entities, trackedEntity: existing, isDestroyed:()=>false,
    camera:{setView:view=>{pose=view}, cancelFlight:()=>{cancelled=true}},
    scene:{requestRender:()=>{rendered=true}},
  }
  const clear = showCenter(viewer,first)
  assert.equal(entities.values.length,2)
  const coords=Cartographic.fromCartesian(pose.destination)
  assert.ok(Math.abs(GeoMath.toDegrees(coords.longitude)-first.lon) < 1e-6)
  assert.ok(Math.abs(GeoMath.toDegrees(coords.latitude)-first.lat) < 1e-6)
  assert.equal(viewer.trackedEntity,undefined)
  assert.ok(cancelled && rendered)
  clear()
  assert.deepEqual(entities.values,[existing])
  const dispose = showCenter(viewer,second)
  viewer.isDestroyed=()=>true
  assert.doesNotThrow(dispose)
})
