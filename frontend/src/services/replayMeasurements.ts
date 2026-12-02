/** Bounded diagnostics: one latest measurement per phase, never per frame. */
export function replayMeasure(name: string, start: number) {
  if (typeof window === 'undefined') return
  const key = `mozi.replay.${name}`
  performance.clearMeasures(key)
  performance.measure(key, { start, end: performance.now() })
}
