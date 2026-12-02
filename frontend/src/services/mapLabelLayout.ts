export type MapLabelKind = 'conflict' | 'uav' | 'ugv' | 'obstacle' | 'wind' | 'sector' | 'site' | 'waypoint'
export interface LabelRect { left: number; top: number; right: number; bottom: number }
export interface MapLabelCandidate { id: string; priority: number; rect: LabelRect }

/** Keep complete detail/risk text readable on narrow viewports instead of dropping an oversized label. */
export function wrapLabelText(text: string, maxWidth: number, measure: (text: string) => number) {
  return text.split('\n').flatMap(line => {
    const lines: string[] = []
    let current = ''
    for (const char of line) {
      if (current && measure(current + char) > maxWidth) { lines.push(current); current = '' }
      current += char
    }
    lines.push(current)
    return lines
  }).join('\n')
}

export function labelPresentation({ kind, height, shortText, fullText, focused = false, related = false, critical = false }: {
  kind: MapLabelKind; height: number; shortText: string; fullText: string
  focused?: boolean; related?: boolean; critical?: boolean
}) {
  const detail = height < 5000 || focused || related
  const visible = detail || height < 20000 && !['site', 'waypoint'].includes(kind) ||
    ['sector', 'obstacle', 'wind', 'conflict'].includes(kind)
  const priority = critical ? 100 : focused ? 90 : kind === 'conflict' ? 85 :
    ({ obstacle: 80, wind: 70, sector: 60, uav: 40, ugv: 30, site: 20, waypoint: 10 }[kind])
  return { visible, text: detail ? fullText : shortText, priority }
}

export function rectanglesOverlap(a: LabelRect, b: LabelRect, gap = 0) {
  return a.left < b.right + gap && a.right + gap > b.left && a.top < b.bottom + gap && a.bottom + gap > b.top
}

/** Deterministic greedy placement: priority first, stable IDs break ties. */
export function selectMapLabels(candidates: MapLabelCandidate[], viewport: LabelRect, blockers: LabelRect[], gap = 6) {
  const accepted: MapLabelCandidate[] = []
  const ordered = [...candidates].sort((a, b) => b.priority - a.priority || a.id.localeCompare(b.id, 'en'))
  for (const candidate of ordered) {
    const r = candidate.rect
    if (![r.left, r.top, r.right, r.bottom].every(Number.isFinite) || r.right <= r.left || r.bottom <= r.top) continue
    if (r.left < viewport.left || r.top < viewport.top || r.right > viewport.right || r.bottom > viewport.bottom) continue
    if (blockers.some(block => rectanglesOverlap(r, block, gap))) continue
    if (accepted.some(other => rectanglesOverlap(r, other.rect, gap))) continue
    accepted.push(candidate)
  }
  return new Set(accepted.map(candidate => candidate.id))
}
