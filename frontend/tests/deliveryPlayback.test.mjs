import assert from 'node:assert/strict'
import { test } from 'node:test'
import { deliveryPosition, deliveryState } from '../src/services/deliveryPlayback.ts'

test('delivery interpolation respects service stops and clamps beyond return', () => {
  const points = [{ time: 0, lon: 114, lat: 22, alt: 120 }, { time: 10, lon: 114.01, lat: 22, alt: 120 }, { time: 40, lon: 114.01, lat: 22, alt: 120 }]
  assert.equal(deliveryPosition(points, -1), points[0])
  assert.equal(deliveryPosition(points, 100), points[2])
  assert.equal(deliveryPosition(points, 25).lon, 114.01)
  assert.equal(deliveryPosition(points, 5).lon, 114.005)
})

test('delivery completion occurs after dropoff service rather than after dispatch or return', () => {
  const job = { start: 10, pickup_at: 20, depart_at: 50, delivered_at: 100, return_at: 130 }
  assert.equal(deliveryState(job, 0), '待执行')
  assert.equal(deliveryState(job, 10), '前往取货')
  assert.equal(deliveryState(job, 20), '取货中')
  assert.equal(deliveryState(job, 50), '配送中')
  assert.equal(deliveryState(job, 99), '配送中')
  assert.equal(deliveryState(job, 100), '已送达')
})
