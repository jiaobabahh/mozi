import assert from 'node:assert/strict'
import { test } from 'node:test'
import { labelPresentation, selectMapLabels, rectanglesOverlap, wrapLabelText } from '../src/services/mapLabelLayout.ts'

const viewport = { left: 0, top: 0, right: 400, bottom: 300 }
const box = (id, priority, left = 50, top = 50, width = 80) => ({ id, priority, rect: { left, top, right: left + width, bottom: top + 20 } })
const label = (kind, height, extra = {}) => labelPresentation({ kind, height, shortText: '简称', fullText: '完整名称\n详细参数', ...extra })

test('zoom tiers hide ordinary overview labels and reveal details only when close or relevant', () => {
  assert.equal(label('uav', 20000).visible, false)
  assert.equal(label('ugv', 45000).visible, false)
  assert.equal(label('sector', 45000).text, '简称')
  assert.equal(label('wind', 45000).visible, true)
  assert.equal(label('obstacle', 45000).visible, true)
  assert.equal(label('uav', 19999).text, '简称')
  assert.equal(label('uav', 5000).text, '简称')
  assert.equal(label('uav', 4999).text, '完整名称\n详细参数')
  assert.equal(label('uav', 45000, { focused: true }).visible, true)
  assert.equal(label('sector', 45000, { related: true }).text, '完整名称\n详细参数')
  assert.equal(label('waypoint', 10000).visible, false)
})

test('critical conflicts beat focused devices, which beat other hazards and ordinary devices', () => {
  const kinds = [label('conflict', 45000, { critical: true }), label('uav', 45000, { focused: true }),
    label('obstacle', 45000), label('wind', 45000), label('sector', 45000), label('uav', 10000)]
  for (let i = 1; i < kinds.length; i++) assert.ok(kinds[i - 1].priority > kinds[i].priority)
  const candidates = kinds.map((entry, i) => box(String(i), entry.priority))
  assert.deepEqual([...selectMapLabels(candidates.reverse(), viewport, [])], ['0'])
})

test('labels preserve six-pixel clearance, stay on screen, and avoid HUD rectangles', () => {
  assert.equal(rectanglesOverlap(box('a', 1).rect, box('b', 1, 135).rect, 6), true)
  const candidates = [box('edge', 10, -1), box('hud', 10, 310), box('a', 10), box('too-close', 9, 135), box('b', 8, 136)]
  const hud = { left: 300, top: 40, right: 390, bottom: 90 }
  assert.deepEqual([...selectMapLabels(candidates, viewport, [hud])], ['a', 'b'])
})

test('ties are stable, input is not mutated, and invalid or oversized rectangles are ignored', () => {
  const input = [box('b', 5), box('a', 5), box('large', 20, 0, 0, 500), box('invalid', 99, NaN)]
  const original = [...input]
  assert.deepEqual([...selectMapLabels(input, viewport, [])], ['a'])
  assert.deepEqual(input, original)
})

test('long risk labels wrap without dropping information or breaking unicode characters', () => {
  const text = '紧急避让 · 当前间距 123 米\n预计最近接近 5 秒 🚁'
  const wrapped = wrapLabelText(text, 8, value => [...value].length)
  assert.equal(wrapped.replaceAll('\n', ''), text.replaceAll('\n', ''))
  assert.ok(wrapped.split('\n').every(line => [...line].length <= 8))
  assert.equal(wrapLabelText('', 10, value => value.length), '')
})
