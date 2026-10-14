import { useCallback, useEffect, useState } from 'react'
import type { Mission, MissionState, Waypoint } from '../types'
import { requestJson } from '../services/api'

const INITIAL_RETRY_MS = 1000
const MAX_RETRY_MS = 10000
const REFRESH_MS = 3000

const MISSION_STATES: MissionState[] = ['RUNNING', 'QUEUEING', 'COMPLETED']

function isWaypoint(value: unknown): value is Waypoint {
  if (typeof value !== 'object' || value === null) return false
  const waypoint = value as Record<string, unknown>
  return ['lon', 'lat', 'alt'].every(
    (key) => typeof waypoint[key] === 'number' && Number.isFinite(waypoint[key]),
  )
}

function isMission(value: unknown): value is Mission {
  if (typeof value !== 'object' || value === null) return false
  const mission = value as Record<string, unknown>
  return (
    typeof mission.id === 'string' &&
    typeof mission.name === 'string' &&
    typeof mission.assigned_uav === 'string' &&
    typeof mission.sector_id === 'string' &&
    typeof mission.state === 'string' &&
    MISSION_STATES.some((state) => state === mission.state) &&
    Array.isArray(mission.waypoints) &&
    mission.waypoints.length > 0 &&
    mission.waypoints.every(isWaypoint)
  )
}

export function parseMissions(value: unknown): Record<string, Mission> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new TypeError('任务列表格式不正确')
  }

  const entries = Object.entries(value)
  const missions: Record<string, Mission> = {}
  for (const [id, value] of entries) {
    if (!isMission(value) || value.id !== id) {
      throw new TypeError(`任务列表包含无效数据（任务 ${id} 的字段缺失或格式不正确）`)
    }
    missions[id] = value
  }
  return missions
}

function getErrorMessage(error: unknown) {
  return error instanceof Error ? error.message : '未知错误'
}

export function useMissions() {
  const [missions, setMissions] = useState<Record<string, Mission>>({})
  const [error, setError] = useState<string | null>(null)
  const [hasLoadedOnce, setHasLoadedOnce] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const refreshMissions = useCallback(
    () => setRefreshKey((current) => current + 1),
    [],
  )

  useEffect(() => {
    let active = true
    let retryTimer: number | undefined
    let retryDelay = INITIAL_RETRY_MS
    let controller: AbortController | undefined

    const loadMissions = async () => {
      controller = new AbortController()
      try {
        const data = parseMissions(await requestJson('/api/missions', { signal: controller.signal }))
        if (!active) return

        setMissions(data)
        setError(null)
        setHasLoadedOnce(true)
        retryDelay = INITIAL_RETRY_MS
        retryTimer = window.setTimeout(loadMissions, REFRESH_MS)
      } catch (loadError) {
        if (
          !active ||
          (loadError instanceof DOMException && loadError.name === 'AbortError')
        ) {
          return
        }

        setError(`任务列表加载失败：${getErrorMessage(loadError)}`)
        setHasLoadedOnce(true)
        retryTimer = window.setTimeout(loadMissions, retryDelay)
        retryDelay = Math.min(retryDelay * 2, MAX_RETRY_MS)
      }
    }

    void loadMissions()

    return () => {
      active = false
      if (retryTimer !== undefined) window.clearTimeout(retryTimer)
      controller?.abort()
    }
  }, [refreshKey])

  return {
    missions,
    error,
    loading: !hasLoadedOnce,
    refreshMissions,
  }
}
