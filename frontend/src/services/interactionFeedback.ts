export type FeedbackKind = 'tap' | 'success' | 'error'
export interface FeedbackSettings { sound: boolean; vibration: boolean }

const storageKey = 'mozi-interaction-feedback'
let settings: FeedbackSettings = { sound: true, vibration: true }
try {
  const stored = JSON.parse(localStorage.getItem(storageKey) ?? 'null')
  if (stored && typeof stored.sound === 'boolean' && typeof stored.vibration === 'boolean') {
    settings = stored
  }
} catch { /* Storage may be unavailable; use session defaults. */ }

let context: AudioContext | undefined
let lastTap = -Infinity

export function getFeedbackSettings(): FeedbackSettings {
  return { ...settings }
}

export function setFeedbackSettings(next: FeedbackSettings): void {
  settings = { ...next }
  try { localStorage.setItem(storageKey, JSON.stringify(settings)) } catch { /* Session only. */ }
  if (!settings.vibration) {
    try { navigator.vibrate?.(0) } catch { /* Unsupported device. */ }
  }
  if (!settings.sound && context?.state === 'running') {
    void context.suspend().catch(() => {})
  }
}

export function feedback(kind: FeedbackKind): void {
  if (typeof document === 'undefined' || document.hidden) return
  if (kind === 'tap') {
    const now = performance.now()
    if (now - lastTap < 70) return
    lastTap = now
  }
  if (settings.vibration) {
    try {
      navigator.vibrate?.(kind === 'tap' ? 12 : kind === 'success' ? [20, 40, 30] : [45, 50, 45])
    } catch { /* Vibration must never interrupt an operation. */ }
  }
  if (!settings.sound) return
  try {
    // Construct/resume from a user interaction to satisfy browser autoplay rules.
    context ??= new AudioContext()
    if (context.state === 'suspended') void context.resume().catch(() => {})
    const tones = kind === 'tap' ? [520] : kind === 'success' ? [660, 880] : [260, 180]
    const duration = kind === 'tap' ? .045 : .11
    const start = context.currentTime + .01
    tones.forEach((frequency, index) => {
      const oscillator = context!.createOscillator()
      const gain = context!.createGain()
      const at = start + index * .13
      oscillator.type = 'sine'
      oscillator.frequency.value = frequency
      gain.gain.setValueAtTime(0, at)
      gain.gain.linearRampToValueAtTime(.045, at + .008)
      gain.gain.exponentialRampToValueAtTime(.0001, at + duration)
      oscillator.connect(gain)
      gain.connect(context!.destination)
      oscillator.onended = () => { oscillator.disconnect(); gain.disconnect() }
      oscillator.start(at)
      oscillator.stop(at + duration + .01)
    })
  } catch { /* Audio support or device failure must not affect the application. */ }
}

export function installInteractionFeedback(): () => void {
  const click = (event: MouseEvent) => {
    if (!(event.target instanceof Element)) return
    const button = event.target.closest('button')
    if (!button || button.disabled || button.closest('[data-feedback-settings]')) return
    if (button.type === 'submit' && button.form) return // The submit event handles both mouse and Enter.
    feedback('tap')
  }
  const submit = () => feedback('tap')
  document.addEventListener('click', click, true)
  document.addEventListener('submit', submit, true)
  return () => {
    document.removeEventListener('click', click, true)
    document.removeEventListener('submit', submit, true)
  }
}
