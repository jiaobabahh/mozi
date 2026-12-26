import { simulationFetch } from '../services/platformTransport.ts'
import { useEffect, useState } from 'react'
import type { Obstacle } from '../types'

const INITIAL_RETRY_MS = 1000
const MAX_RETRY_MS = 10000

function isObstacle(value: unknown): value is Obstacle {
  if (typeof value !== 'object' || value === null) return false
  const obstacle = value as Record<string, unknown>
  const { lon, lat, radius, min_alt, max_alt } = obstacle
  return (
    typeof obstacle.id === 'string' &&
    typeof obstacle.name === 'string' &&
    typeof lon === 'number' &&
    Number.isFinite(lon) &&
    lon >= -180 &&
    lon <= 180 &&
    typeof lat === 'number' &&
    Number.isFinite(lat) &&
    lat >= -90 &&
    lat <= 90 &&
    typeof radius === 'number' &&
    Number.isFinite(radius) &&
    radius > 0 &&
    typeof min_alt === 'number' &&
    Number.isFinite(min_alt) &&
    min_alt >= 0 &&
    typeof max_alt === 'number' &&
    Number.isFinite(max_alt) &&
    max_alt > min_alt
  )
}

function parseObstacles(value: unknown): Obstacle[] {
  if (!Array.isArray(value) || !value.every(isObstacle)) {
    throw new TypeError('禁飞区列表包含无效数据')
  }
  return value
}

function getErrorMessage(error: unknown) {
  return error instanceof Error ? error.message : '未知错误'
}

export function useObstacles() {
  const [obstacles, setObstacles] = useState<Obstacle[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    let retryTimer: number | undefined
    let retryDelay = INITIAL_RETRY_MS
    let controller: AbortController | undefined

    const loadObstacles = async () => {
      controller = new AbortController()
      try {
        const response = await simulationFetch('/api/obstacles', { signal: controller.signal })
        if (!response.ok) {
          throw new Error(`服务器返回 ${response.status}`)
        }
        const data = parseObstacles(await response.json())
        if (active) {
          setObstacles(data)
          setError(null)
          retryDelay = INITIAL_RETRY_MS
        }
      } catch (loadError) {
        if (
          !active ||
          (loadError instanceof DOMException && loadError.name === 'AbortError')
        ) {
          return
        }
        setError(`禁飞区加载失败：${getErrorMessage(loadError)}`)
        retryTimer = window.setTimeout(loadObstacles, retryDelay)
        retryDelay = Math.min(retryDelay * 2, MAX_RETRY_MS)
      }
    }

    void loadObstacles()
    return () => {
      active = false
      if (retryTimer !== undefined) window.clearTimeout(retryTimer)
      controller?.abort()
    }
  }, [])

  return { obstacles, error }
}
