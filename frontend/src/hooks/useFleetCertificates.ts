import { simulationFetch } from '../services/platformTransport.ts'
import { useEffect, useState } from 'react'
import type { UavCertificate } from '../types'

const INITIAL_RETRY_MS = 1000
const MAX_RETRY_MS = 10000

function isCertificate(value: unknown): value is UavCertificate {
  if (typeof value !== 'object' || value === null) return false
  const certificate = value as Record<string, unknown>
  return (
    typeof certificate.uom_registration_id === 'string' &&
    certificate.uom_registration_id.length > 0 &&
    typeof certificate.airworthiness_cert_valid === 'boolean' &&
    typeof certificate.category === 'string' &&
    typeof certificate.payload_capacity_kg === 'number' &&
    Number.isFinite(certificate.payload_capacity_kg) &&
    certificate.payload_capacity_kg >= 0
  )
}

function parseCertificates(value: unknown): Record<string, UavCertificate> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new TypeError('适航证照列表格式不正确')
  }

  const certificates: Record<string, UavCertificate> = {}
  for (const [uavId, certificate] of Object.entries(value)) {
    if (!isCertificate(certificate)) {
      throw new TypeError(`无人机 ${uavId} 的适航证照数据无效`)
    }
    certificates[uavId] = certificate
  }
  return certificates
}

function getErrorMessage(error: unknown) {
  return error instanceof Error ? error.message : '未知错误'
}

export function useFleetCertificates() {
  const [certificates, setCertificates] = useState<Record<string, UavCertificate>>({})
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    let retryTimer: number | undefined
    let retryDelay = INITIAL_RETRY_MS
    let controller: AbortController | undefined

    const loadCertificates = async () => {
      controller = new AbortController()
      try {
        const response = await simulationFetch('/api/fleet/certificates', {
          signal: controller.signal,
        })
        if (!response.ok) {
          throw new Error(`服务器返回 ${response.status}`)
        }
        const data = parseCertificates(await response.json())
        if (!active) return

        setCertificates(data)
        setError(null)
        retryDelay = INITIAL_RETRY_MS
      } catch (loadError) {
        if (
          !active ||
          (loadError instanceof DOMException && loadError.name === 'AbortError')
        ) {
          return
        }
        setError(`适航证照加载失败：${getErrorMessage(loadError)}`)
        retryTimer = window.setTimeout(loadCertificates, retryDelay)
        retryDelay = Math.min(retryDelay * 2, MAX_RETRY_MS)
      }
    }

    void loadCertificates()
    return () => {
      active = false
      if (retryTimer !== undefined) window.clearTimeout(retryTimer)
      controller?.abort()
    }
  }, [])

  return { certificates, error }
}
