import type { TelemetryConnectionInfo } from './connectionStatus'
import { describeConnection } from './connectionStatus.ts'
import type { AirspaceConflict, UavCertificate, UavTelemetry } from '../types'

const safetyMessages = {
  replay: { safetyLabel: '回放', safetyTone: 'pending', footerStatusLabel: '适航核验中' },
  offline: { safetyLabel: '待连接', safetyTone: 'pending', footerStatusLabel: '系统连接待确认' },
  alert: { safetyLabel: '需关注', safetyTone: 'alert', footerStatusLabel: '空域安全需关注' },
  error: { safetyLabel: '核验异常', safetyTone: 'alert', footerStatusLabel: '适航核验异常' },
  pending: { safetyLabel: '核验中', safetyTone: 'pending', footerStatusLabel: '适航核验中' },
  safe: { safetyLabel: '运行正常', safetyTone: 'safe', footerStatusLabel: '系统运行正常' },
} as const

interface OverviewInput {
  connection: TelemetryConnectionInfo
  isReplaying: boolean
  dataStale: boolean
  telemetry: Record<string, UavTelemetry>
  certificates: Record<string, UavCertificate>
  certificateError: string | null
  conflicts: AirspaceConflict[]
}

export function overviewStatus({
  connection, isReplaying, dataStale, telemetry, certificates, certificateError, conflicts,
}: OverviewInput) {
  const { status } = connection
  const baseConnectionInfo = describeConnection(
    connection.status,
    connection.retryAttempt,
    connection.lastError,
  )
  const connectionInfo = !isReplaying && dataStale && status === 'connected'
    ? { ...baseConnectionInfo, detail: '连接仍在，但实时数据已超过 5 秒未更新，请重新连接。', tone: 'alert' as const, canReconnect: true }
    : baseConnectionInfo
  const connectionLabel = isReplaying ? '历史遥测回放' : connectionInfo.detail
  const hasBatteryReserveAlert = Object.values(telemetry).some((aircraft) => aircraft.battery < 25)
  const hasInvalidAirworthinessCertificate = Object.values(certificates).some(
    (certificate) => !certificate.airworthiness_cert_valid,
  )
  const hasUnverifiedAirworthinessCertificate = Object.keys(telemetry).some(
    (aircraftId) => !certificates[aircraftId],
  )
  const safety = isReplaying ? 'replay'
    : status !== 'connected' ? 'offline'
      : dataStale || conflicts.length > 0 || hasBatteryReserveAlert || hasInvalidAirworthinessCertificate ? 'alert'
        : certificateError ? 'error'
          : hasUnverifiedAirworthinessCertificate ? 'pending'
            : 'safe'

  return { connectionInfo, connectionLabel, ...safetyMessages[safety] }
}
