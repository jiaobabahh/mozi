import { useCallback, useEffect, useState } from 'react'
import { telemetryStore } from '../services/telemetryStore'
import type { TelemetryConnectionInfo } from '../services/connectionStatus'
import type {
  AirspaceConflict,
  AirGroundHandshake,
  AILog,
  Px4BridgeStatus,
  TelemetryConnectionStatus,
  UavTelemetry,
  UgvTelemetry,
  WindHazard,
} from '../types'

// WebSocket 连接与解析逻辑由 telemetryStore 单例承担（services/telemetryStore.ts）。
// 本 Hook 只订阅节流后的 UI 通道（默认 400ms），驱动 HUD 面板刷新；
// Cesium 等需要高频位姿更新的渲染层应改为直接订阅 telemetryStore.subscribeDirect，
// 以避免整棵组件树跟随 WebSocket 全速重绘造成掉帧卡顿。
export function useTelemetry() {
  const [lastReceivedAt, setLastReceivedAt] = useState<number | null>(null)
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  const [telemetry, setTelemetry] = useState<Record<string, UavTelemetry>>(
    () => telemetryStore.getSnapshot().telemetry,
  )
  const [conflicts, setConflicts] = useState<AirspaceConflict[]>(
    () => telemetryStore.getSnapshot().conflicts,
  )
  const [ugvs, setUgvs] = useState<UgvTelemetry[]>(() => telemetryStore.getSnapshot().ugvs)
  const [windHazards, setWindHazards] = useState<WindHazard[]>(
    () => telemetryStore.getSnapshot().windHazards,
  )
  const [aiLatestLog, setAiLatestLog] = useState<AILog | null>(
    () => telemetryStore.getSnapshot().aiLatestLog,
  )
  const [px4Status, setPx4Status] = useState<Px4BridgeStatus | undefined>(
    () => telemetryStore.getSnapshot().px4Status,
  )
  const [airGroundHandshake, setAirGroundHandshake] = useState<
    AirGroundHandshake | undefined
  >(() => telemetryStore.getSnapshot().airGroundHandshake)
  const [status, setStatus] = useState<TelemetryConnectionStatus>(() =>
    telemetryStore.getStatus(),
  )
  const [connection, setConnection] = useState<TelemetryConnectionInfo>(() =>
    telemetryStore.getConnectionInfo(),
  )

  useEffect(() => {
    telemetryStore.start()

    const unsubscribeUi = telemetryStore.subscribeUI((snapshot) => {
      setLastReceivedAt(Date.now())
      setTelemetry(snapshot.telemetry)
      setConflicts(snapshot.conflicts)
      setUgvs(snapshot.ugvs)
      setWindHazards(snapshot.windHazards)
      setAiLatestLog(snapshot.aiLatestLog)
      setPx4Status(snapshot.px4Status)
      setAirGroundHandshake(snapshot.airGroundHandshake)
    })
    // status 监听器在每次重连尝试时都会触发（即使状态字符串没变），
    // 因此这里同步读取重连次数与失败原因，供统一链路面板展示。
    const unsubscribeStatus = telemetryStore.subscribeStatus((next) => {
      setStatus(next)
      setConnection(telemetryStore.getConnectionInfo())
    })

    return () => {
      unsubscribeUi()
      unsubscribeStatus()
    }
  }, [])

  const reconnect = useCallback(() => telemetryStore.reconnect(), [])

  return {
    dataStale: status === 'connected' && (lastReceivedAt === null || now - lastReceivedAt > 5000),
    telemetry,
    conflicts,
    status,
    connection,
    reconnect,
    ugvs,
    airGroundHandshake,
    windHazards,
    aiLatestLog,
    px4Status,
  }
}
