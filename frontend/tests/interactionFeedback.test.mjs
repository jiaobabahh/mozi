import assert from 'node:assert/strict'
import { test } from 'node:test'
import { feedback, getFeedbackSettings, setFeedbackSettings } from '../src/services/interactionFeedback.ts'

test('feedback respects preferences and never propagates device failures', () => {
  const originalDocument = Object.getOwnPropertyDescriptor(globalThis, 'document')
  const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  const originalAudio = Object.getOwnPropertyDescriptor(globalThis, 'AudioContext')
  const vibrations = []
  try {
    Object.defineProperty(globalThis, 'document', { configurable: true, value: { hidden: false } })
    Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { vibrate: pattern => vibrations.push(pattern) } })
    Object.defineProperty(globalThis, 'AudioContext', { configurable: true, value: class { constructor() { throw new Error('Device unavailable') } } })
    setFeedbackSettings({ sound: true, vibration: true })
    assert.doesNotThrow(() => feedback('success'))
    assert.deepEqual(vibrations.pop(), [20, 40, 30])
    feedback('error')
    assert.deepEqual(vibrations.pop(), [45, 50, 45])
    setFeedbackSettings({ sound: false, vibration: false })
    vibrations.length = 0
    feedback('success')
    assert.equal(vibrations.length, 0)
    assert.deepEqual(getFeedbackSettings(), { sound: false, vibration: false })
    setFeedbackSettings({ sound: true, vibration: true })
    globalThis.document.hidden = true
    feedback('success')
    assert.equal(vibrations.length, 0)
    globalThis.document.hidden = false
    globalThis.navigator.vibrate = () => { throw new Error('Vibration blocked') }
    assert.doesNotThrow(() => feedback('error'))
  } finally {
    for (const [key, descriptor] of [['document', originalDocument], ['navigator', originalNavigator], ['AudioContext', originalAudio]]) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor)
      else delete globalThis[key]
    }
  }
})
