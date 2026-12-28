import { useEffect, useState } from 'react'
import { onPlatform } from '../services/platformTransport'
import { requestJson } from '../services/api'

interface RouteName {
  task: string
  synced?: boolean
  store: string
  station: string
  goal?: 'time' | 'distance' | 'energy'
  closed?: 'express' | 'direct' | 'eco' | ''
}
interface RouteSource extends RouteName {
  id: string
  changed: boolean
  snapshot_stage?: string
  device?: string | null
  assigned_device?: string | null
  action?: 'continue' | 'assign' | 'reassign' | null
  remaining_seconds?: number
}
export interface Link {
  id: string
  source: 'orders' | 'sample' | 'route'
  mode?: 'snapshot' | 'sandbox' | 'continuous'
  coordinated?: boolean
  city_network?: boolean
  devices?: { alias: string; device: string; battery: number; base: string }[]
  as_of?: number | null
  sources: RouteSource[]
  labels?: RouteName[]
  method: 'shortest' | 'nearest' | 'distance_eta'
  fleet_size: number
  speed_mps: number
  deadline_minutes: number
}

export type MapTiles = 'osm' | 'dispatch' | { url: string; credit: string } | null
interface Result { id: string; linked: Link | null; tiles?: MapTiles; readOnly: boolean; failed?: boolean }

function announce(linked: Link | null) {
  window.dispatchEvent(new CustomEvent('mozi:source', { detail: linked }))
}

// Only the current run and task cross this boundary. The shell maps them
// to a business order using its own authorized source list.
export function usePlatformTask(link: Link | null, selected: string | null, select: (task: string) => void) {
  useEffect(() => {
    if (!link || link.source !== 'orders' || link.sources.length < 2) return
    const onSelect = (event: Event) => {
      const detail = (event as CustomEvent).detail
      if (detail?.runId === link.id && link.sources.some(source => source.task === detail.task)) select(detail.task)
    }
    window.addEventListener('mozi:select', onSelect)
    window.dispatchEvent(new CustomEvent('mozi:task', { detail: { runId: link.id, task: selected } }))
    return () => window.removeEventListener('mozi:select', onSelect)
  }, [link, selected, select])
}

// The simulation snapshot contains only anonymous tasks. Load the display names
// separately with the current work identity, and discard them on every switch.
export function usePlatformRun(runId: string | null, sourceRefresh = 0) {
  const [result, setResult] = useState<Result | null>(null)
  const id = onPlatform() ? runId ?? '' : null
  useEffect(() => {
    if (id === null) return
    const controller = new AbortController()
    let timer: number
    const sync = async () => {
      try {
        const data = await requestJson(id ? '/api/platform/runs/' + encodeURIComponent(id) : '/api/platform/session',
          {signal: controller.signal, cache: 'no-store'}) as { linked?: Link | null; role: string; map_tiles?: MapTiles }
        if (controller.signal.aborted) return
        setResult({ id, linked: data.linked ?? null, readOnly: data.role !== 'dispatch',
          tiles: data.map_tiles === undefined ? 'dispatch' : data.map_tiles })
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
  }, [id, sourceRefresh])
  return { waiting: Boolean(id && id !== result?.id), link: id && result?.id === id ? result.linked : null,
    tiles: id && result?.id === id ? result.tiles ?? null : null,
    readOnly: id !== null && (result?.id !== id || result.readOnly),
    failed: id !== null && result?.id === id && result.failed }
}
