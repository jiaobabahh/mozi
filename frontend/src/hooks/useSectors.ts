import { simulationFetch } from '../services/platformTransport.ts'
import { useEffect, useState } from 'react'
import type { Sector } from '../types'

const INITIAL_RETRY_MS = 1000
const MAX_RETRY_MS = 10000

function isSector(value: unknown): value is Sector {
  if (typeof value !== 'object' || value === null) return false
  const sector = value as Record<string, unknown>
  if (typeof sector.center !== 'object' || sector.center === null) return false

  const center = sector.center as Record<string, unknown>
  return (
    typeof sector.id === 'string' &&
    typeof sector.name === 'string' &&
    typeof sector.description === 'string' &&
    typeof sector.color === 'string' &&
    /^#[\da-f]{6}$/i.test(sector.color) &&
    typeof sector.radius === 'number' &&
    Number.isFinite(sector.radius) &&
    sector.radius > 0 &&
    ['lon', 'lat', 'alt'].every(
      (key) => typeof center[key] === 'number' && Number.isFinite(center[key]),
    )
  )
}

function parseSectors(value: unknown): Record<string, Sector> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new TypeError('空域列表格式不正确')
  }

  const sectors: Record<string, Sector> = {}
  for (const [id, sector] of Object.entries(value)) {
    if (!isSector(sector) || sector.id !== id) {
      throw new TypeError('空域列表包含无效数据')
    }
    sectors[id] = sector
  }
  if (Object.keys(sectors).length === 0) {
    throw new TypeError('空域列表不能为空')
  }
  return sectors
}

function getErrorMessage(error: unknown) {
  return error instanceof Error ? error.message : '未知错误'
}

export function useSectors() {
  const [sectors, setSectors] = useState<Record<string, Sector>>({})
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    let retryTimer: number | undefined
    let retryDelay = INITIAL_RETRY_MS
    let controller: AbortController | undefined

    const loadSectors = async () => {
      controller = new AbortController()
      try {
        const response = await simulationFetch('/api/sectors', { signal: controller.signal })
        if (!response.ok) {
          throw new Error(`服务器返回 ${response.status}`)
        }
        const data = parseSectors(await response.json())
        if (!active) return

        setSectors(data)
        setError(null)
        retryDelay = INITIAL_RETRY_MS
      } catch (loadError) {
        if (
          !active ||
          (loadError instanceof DOMException && loadError.name === 'AbortError')
        ) {
          return
        }

        setError(`空域列表加载失败：${getErrorMessage(loadError)}`)
        retryTimer = window.setTimeout(loadSectors, retryDelay)
        retryDelay = Math.min(retryDelay * 2, MAX_RETRY_MS)
      }
    }

    void loadSectors()

    return () => {
      active = false
      if (retryTimer !== undefined) window.clearTimeout(retryTimer)
      controller?.abort()
    }
  }, [])

  return { sectors, error }
}
