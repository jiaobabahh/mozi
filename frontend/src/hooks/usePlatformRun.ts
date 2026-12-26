import { useEffect, useState } from 'react'
import { onPlatform } from '../services/platformTransport'
import { requestJson } from '../services/api'

interface RouteName { task: string; store: string; station: string }
export interface Link {
  id: string
  source: 'orders' | 'sample' | 'route'
  sources: (RouteName & { id: string; changed: boolean })[]
  labels?: RouteName[]
  method: 'shortest' | 'nearest' | 'distance_eta'
  fleet_size: number
  speed_mps: number
  deadline_minutes: number
}

interface Result { id: string; linked: Link | null; readOnly: boolean; failed?: boolean }

function announce(linked: Link | null) {
  window.dispatchEvent(new CustomEvent('mozi:source', { detail: linked }))
}

// The simulation snapshot contains only anonymous tasks. Load the display names
// separately with the current work identity, and discard them on every switch.
export function usePlatformRun(runId: string | null) {
  const [result, setResult] = useState<Result | null>(null)
  const id = onPlatform() ? runId ?? '' : null
  useEffect(() => {
    if (id === null) return
    const controller = new AbortController()
    let timer: number
    const sync = async () => {
      try {
        const data = await requestJson(id ? '/api/platform/runs/' + encodeURIComponent(id) : '/api/platform/session',
          {signal: controller.signal, cache: 'no-store'}) as { linked?: Link | null; role: string }
        if (controller.signal.aborted) return
        setResult({ id, linked: data.linked ?? null, readOnly: data.role !== 'dispatch' })
        announce(data.linked ?? null)
        if (data.linked?.source === 'orders') timer = window.setTimeout(sync, 12000)
      } catch {
        if (controller.signal.aborted) return
        setResult({ id, linked: null, failed: true, readOnly: true })
        announce(null)
        timer = window.setTimeout(sync, 12000)
      }
    }
    void sync()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
      announce(null)
    }
  }, [id])
  return { waiting: Boolean(id && id !== result?.id), link: id && result?.id === id ? result.linked : null,
    readOnly: id !== null && (result?.id !== id || result.readOnly),
    failed: id !== null && result?.id === id && result.failed }
}
