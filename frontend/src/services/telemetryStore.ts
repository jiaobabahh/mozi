// 遥测数据总线：WebSocket 只建立一次连接，按"双轨"分发数据。
// - 直连通道 (subscribeDirect)：每条消息立即触发，供 Cesium 等 3D 渲染层直接读取，
//   完全跳过 React state/Diff，保证轨迹与姿态按后端实际推送频率平滑更新。
// - UI 通道 (subscribeUI)：按 UI_THROTTLE_MS 节流后再触发，驱动 React HUD 面板刷新，
//   避免整棵组件树跟随 WebSocket 全速重绘造成掉帧卡顿。
import type {
  AILog,
  AirGroundHandshake,
  AirspaceConflict,
  Px4BridgeStatus,
  TelemetryConnectionStatus,
  UavTelemetry,
  UgvTelemetry,
  WindHazard,
} from '../types'
// 显式带上 .ts 后缀：tests/telemetryReplay.test.mjs 会用 Node 原生类型剥离直接加载本模块，
// 而 Node ESM 不会为无后缀相对说明符补扩展名。tsconfig 已开启 allowImportingTsExtensions，Vite 同样支持。
import { resolveDisconnectedStatus, type TelemetryConnectionInfo } from './connectionStatus.ts'

const INITIAL_RETRY_MS = 1000
const MAX_RETRY_MS = 10000
const UI_THROTTLE_MS = 400

function isUavTelemetry(value: unknown): value is UavTelemetry {
  if (typeof value !== 'object' || value === null) return false

  const frame = value as Record<string, unknown>
  const attitude = frame.attitude
  const validAttitude =
    attitude === undefined ||
    attitude === null ||
    (typeof attitude === 'object' &&
      ['roll', 'pitch', 'yaw'].every((key) => {
        const value = (attitude as Record<string, unknown>)[key]
        return typeof value === 'number' && Number.isFinite(value)
      }))
  return (
    typeof frame.id === 'string' &&
    typeof frame.task_id === 'string' &&
    typeof frame.sector_id === 'string' &&
    typeof frame.flight_mode === 'string' &&
    (frame.leader_id === undefined ||
      frame.leader_id === null ||
      typeof frame.leader_id === 'string') &&
    ['lon', 'lat', 'alt', 'heading', 'speed', 'battery', 'target_wp_index', 'dist_to_wp', 'timestamp'].every(
      (key) => typeof frame[key] === 'number' && Number.isFinite(frame[key]),
    ) &&
    validAttitude &&
    (frame.telemetry_source === undefined ||
      frame.telemetry_source === 'KINEMATICS' ||
      frame.telemetry_source === 'PX4_SITL') &&
    (frame.px4_armed === undefined ||
      frame.px4_armed === null ||
      typeof frame.px4_armed === 'boolean') &&
    (frame.px4_satellites === undefined ||
      frame.px4_satellites === null ||
      (typeof frame.px4_satellites === 'number' &&
        Number.isInteger(frame.px4_satellites) &&
        frame.px4_satellites >= 0 &&
        frame.px4_satellites <= 254)) &&
    (frame.px4_battery_valid === undefined ||
      typeof frame.px4_battery_valid === 'boolean')
  )
}

function isPx4BridgeStatus(value: unknown): value is Px4BridgeStatus {
  if (typeof value !== 'object' || value === null) return false
  const status = value as Record<string, unknown>
  return (
    typeof status.enabled === 'boolean' &&
    ['DISABLED', 'LISTENING', 'ONLINE', 'STALE', 'ERROR'].includes(
      String(status.connection_state),
    ) &&
    typeof status.connection_url === 'string' &&
    (status.last_heartbeat === null ||
      (typeof status.last_heartbeat === 'number' &&
        Number.isFinite(status.last_heartbeat))) &&
    (status.error === null || typeof status.error === 'string') &&
    typeof status.position_valid === 'boolean'
  )
}

function isConflict(value: unknown): value is AirspaceConflict {
  if (typeof value !== 'object' || value === null) return false
  const conflict = value as Record<string, unknown>
  return (
    typeof conflict.uav_a === 'string' &&
    typeof conflict.uav_b === 'string' &&
    (conflict.severity === 'TA_ADVISORY' || conflict.severity === 'RA_CRITICAL') &&
    typeof conflict.suggested_action_a === 'string' &&
    typeof conflict.suggested_action_b === 'string' &&
    ['dist_3d', 'tcpa_seconds', 'min_sep_3d'].every(
      (key) => typeof conflict[key] === 'number' && Number.isFinite(conflict[key]),
    )
  )
}

function isUgvTelemetry(value: unknown): value is UgvTelemetry {
  if (typeof value !== 'object' || value === null) return false
  const frame = value as Record<string, unknown>
  return (
    typeof frame.id === 'string' &&
    ['STANDBY', 'MOVING_TO_DOCK', 'DOCK_READY', 'DOCKING', 'DELIVERING', 'DELIVERY_COMPLETED']
      .includes(String(frame.status)) &&
    typeof frame.has_cargo === 'boolean' &&
    ['lon', 'lat', 'alt', 'heading', 'speed', 'battery', 'timestamp'].every(
      (key) => typeof frame[key] === 'number' && Number.isFinite(frame[key]),
    )
  )
}

function isAirGroundHandshake(value: unknown): value is AirGroundHandshake {
  if (typeof value !== 'object' || value === null) return false
  const handshake = value as Record<string, unknown>
  if (typeof handshake.vertiport !== 'object' || handshake.vertiport === null) {
    return false
  }
  const vertiport = handshake.vertiport as Record<string, unknown>
  return (
    ['IDLE', 'APPROACHING', 'TRANSFERRING', 'DELIVERING', 'FINISHED']
      .includes(String(handshake.mission_state)) &&
    typeof handshake.transfer_progress === 'number' &&
    Number.isFinite(handshake.transfer_progress) &&
    handshake.transfer_progress >= 0 &&
    handshake.transfer_progress <= 100 &&
    typeof vertiport.id === 'string' &&
    typeof vertiport.name === 'string' &&
    typeof vertiport.lon === 'number' &&
    Number.isFinite(vertiport.lon) &&
    typeof vertiport.lat === 'number' &&
    Number.isFinite(vertiport.lat) &&
    typeof vertiport.radius_m === 'number' &&
    Number.isFinite(vertiport.radius_m) &&
    (typeof handshake.active_uav === 'string' || handshake.active_uav === null) &&
    (typeof handshake.active_ugv === 'string' || handshake.active_ugv === null)
  )
}

function isWindHazard(value: unknown): value is WindHazard {
  if (typeof value !== 'object' || value === null) return false
  const hazard = value as Record<string, unknown>
  const { lon, lat, radius_m, wind_speed_mps, direction_deg } = hazard
  return (
    typeof hazard.id === 'string' &&
    typeof hazard.name === 'string' &&
    typeof lon === 'number' &&
    Number.isFinite(lon) &&
    -180 <= lon &&
    lon <= 180 &&
    typeof lat === 'number' &&
    Number.isFinite(lat) &&
    -90 <= lat &&
    lat <= 90 &&
    typeof radius_m === 'number' &&
    Number.isFinite(radius_m) &&
    radius_m > 0 &&
    typeof wind_speed_mps === 'number' &&
    Number.isFinite(wind_speed_mps) &&
    wind_speed_mps >= 0 &&
    typeof direction_deg === 'number' &&
    Number.isFinite(direction_deg) &&
    direction_deg >= 0 &&
    direction_deg <= 360
  )
}

function isAILog(value: unknown): value is AILog {
  if (typeof value !== 'object' || value === null) return false
  const log = value as Record<string, unknown>
  return (
    typeof log.time === 'string' &&
    ['INFO', 'WARNING', 'EMERGENCY'].includes(String(log.level)) &&
    typeof log.title === 'string' &&
    typeof log.detail === 'string'
  )
}

interface ParsedFrame {
  fleet: UavTelemetry[]
  conflicts: AirspaceConflict[]
  ugvs: UgvTelemetry[]
  windHazards: WindHazard[]
  aiLatestLog: AILog | null
  px4Status?: Px4BridgeStatus
  airGroundHandshake?: AirGroundHandshake
}

function parseFrame(data: string): ParsedFrame {
  const payload: unknown = JSON.parse(data)
  if (Array.isArray(payload) && payload.every(isUavTelemetry)) {
    return {
      fleet: payload,
      conflicts: [],
      ugvs: [],
      windHazards: [],
      aiLatestLog: null,
    }
  }
  if (typeof payload !== 'object' || payload === null) {
    throw new TypeError('遥测数据格式不正确')
  }
  const structured = payload as Record<string, unknown>
  const ugvs = structured.ugvs ?? []
  const windHazards = structured.wind_hazards ?? []
  const aiLatestLog = structured.ai_latest_log ?? null
  const px4Status = structured.px4_status
  if (
    !Array.isArray(structured.fleet) ||
    !structured.fleet.every(isUavTelemetry) ||
    !Array.isArray(structured.conflicts) ||
    !structured.conflicts.every(isConflict) ||
    !Array.isArray(ugvs) ||
    !ugvs.every(isUgvTelemetry) ||
    !Array.isArray(windHazards) ||
    !windHazards.every(isWindHazard) ||
    (aiLatestLog !== null && !isAILog(aiLatestLog)) ||
    (px4Status !== undefined && !isPx4BridgeStatus(px4Status)) ||
    (structured.air_ground_handshake !== undefined &&
      !isAirGroundHandshake(structured.air_ground_handshake))
  ) {
    throw new TypeError('机群协同遥测数据格式不正确')
  }
  return {
    fleet: structured.fleet,
    conflicts: structured.conflicts,
    ugvs,
    windHazards,
    aiLatestLog,
    px4Status: px4Status as Px4BridgeStatus | undefined,
    airGroundHandshake:
      structured.air_ground_handshake === undefined
        ? undefined
        : structured.air_ground_handshake,
  }
}

import { platformSession } from './platformTransport.ts'

export function getTelemetryUrl() {
  const url = new URL('/ws/telemetry', window.location.href)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.toString()
}

export interface TelemetrySnapshot {
  telemetry: Record<string, UavTelemetry>
  conflicts: AirspaceConflict[]
  ugvs: UgvTelemetry[]
  windHazards: WindHazard[]
  aiLatestLog: AILog | null
  px4Status?: Px4BridgeStatus
  airGroundHandshake?: AirGroundHandshake
}

type SnapshotListener = (snapshot: TelemetrySnapshot) => void
type StatusListener = (status: TelemetryConnectionStatus) => void

interface RecordedFrame { at: number; data: string }
export interface PlaybackState {
  mode: 'live' | 'recording' | 'replay'
  position: number
  count: number
  playing: boolean
}

const MAX_RECORDING_FRAMES = 4500
const MAX_IMPORT_BYTES = 20 * 1024 * 1024

const EMPTY_SNAPSHOT: TelemetrySnapshot = {
  telemetry: {},
  conflicts: [],
  ugvs: [],
  windHazards: [],
  aiLatestLog: null,
}

class TelemetryStore {
  private socket: WebSocket | null = null
  private retryTimer: number | undefined
  private retryDelay = INITIAL_RETRY_MS
  private started = false

  private status: TelemetryConnectionStatus = 'connecting'
  private retryAttempt = 0
  private lastError: string | null = null
  private snapshot: TelemetrySnapshot = EMPTY_SNAPSHOT

  private directListeners = new Set<SnapshotListener>()
  private uiListeners = new Set<SnapshotListener>()
  private statusListeners = new Set<StatusListener>()
  private playbackListeners = new Set<(state: PlaybackState) => void>()
  private playbackState: PlaybackState = { mode: 'live', position: 0, count: 0, playing: false }
  private recordedFrames: RecordedFrame[] = []
  private recordStartedAt = 0
  private replayTimer: number | undefined

  private lastUiEmitAt = 0
  private pendingUiFlushTimer: number | undefined

  /** 建立底层 WebSocket 连接；多次调用是幂等的（单例连接）。 */
  start() {
    if (this.started) return
    this.started = true
    this.connect()
  }

  /** 主动断开连接并停止自动重连（目前仅供测试/热重载清理使用）。 */
  stop() {
    this.started = false
    if (this.retryTimer !== undefined) {
      window.clearTimeout(this.retryTimer)
      this.retryTimer = undefined
    }
    this.socket?.close()
    this.socket = null
  }

  private connect() {
    this.setStatus('connecting')

    const session = platformSession()
    const socket = session
      ? new WebSocket(getTelemetryUrl(), ['mozi.local', session])
      : new WebSocket(getTelemetryUrl())
    this.socket = socket

    socket.onopen = () => {
      this.retryDelay = INITIAL_RETRY_MS
      this.retryAttempt = 0
      this.lastError = null
      this.setStatus('connected')
    }

    socket.onmessage = (event) => {
      if (typeof event.data !== 'string') {
        console.error('收到非文本格式的遥测数据')
        return
      }

      try {
        const frame = parseFrame(event.data)
        if (this.playbackState.mode === 'replay') return
        if (this.playbackState.mode === 'recording') {
          if (this.recordedFrames.length >= MAX_RECORDING_FRAMES) {
            this.stopRecording()
          } else {
            this.recordedFrames.push({ at: Date.now() - this.recordStartedAt, data: event.data })
            this.emitPlaybackState()
          }
        }
        this.applyFrame(frame)
      } catch (error) {
        console.error('无法解析遥测数据帧', error)
      }
    }

    socket.onerror = () => socket.close()

    socket.onclose = () => {
      if (!this.started) return
      this.retryAttempt += 1
      this.lastError =
        `连续 ${this.retryAttempt} 次重连失败：请确认 backend 已启动（默认 ws://127.0.0.1:8001）`
      this.setStatus(resolveDisconnectedStatus(this.retryAttempt))
      this.retryTimer = window.setTimeout(() => this.connect(), this.retryDelay)
      this.retryDelay = Math.min(this.retryDelay * 2, MAX_RETRY_MS)
    }
  }

  /**
   * 用户手动重连：清掉退避定时器并立即重建连接。
   * 先摘掉旧 socket 的事件回调，否则 close() 触发的 onclose 会再排一次自动重连。
   */
  reconnect() {
    this.started = true
    if (this.retryTimer !== undefined) {
      window.clearTimeout(this.retryTimer)
      this.retryTimer = undefined
    }
    this.retryDelay = INITIAL_RETRY_MS
    this.retryAttempt = 0
    this.lastError = null

    const socket = this.socket
    this.socket = null
    if (socket) {
      socket.onopen = null
      socket.onmessage = null
      socket.onerror = null
      socket.onclose = null
      try {
        socket.close()
      } catch {
        // 已经关闭的 socket 再次 close 会抛异常，忽略即可。
      }
    }

    this.connect()
  }

  private applyFrame(frame: ParsedFrame) {
    const replayTime = Date.now() / 1000
    const replay = this.playbackState.mode === 'replay'
    this.snapshot = {
      telemetry: Object.fromEntries(frame.fleet.map((uav) => [uav.id,
        replay ? { ...uav, timestamp: replayTime } : uav])),
      conflicts: frame.conflicts,
      ugvs: replay ? frame.ugvs.map((ugv) => ({ ...ugv, timestamp: replayTime })) : frame.ugvs,
      windHazards: frame.windHazards,
      aiLatestLog: frame.aiLatestLog,
      px4Status: frame.px4Status,
      airGroundHandshake: frame.airGroundHandshake,
    }
    this.directListeners.forEach((listener) => listener(this.snapshot))
    this.scheduleUiEmit()
  }

  private emitPlaybackState() {
    this.playbackState = { ...this.playbackState, count: this.recordedFrames.length }
    this.playbackListeners.forEach((listener) => listener(this.playbackState))
  }

  getPlaybackState() { return this.playbackState }

  subscribePlayback(listener: (state: PlaybackState) => void) {
    this.playbackListeners.add(listener)
    return () => { this.playbackListeners.delete(listener) }
  }

  startRecording() {
    this.exitReplay()
    this.recordedFrames = []
    this.recordStartedAt = Date.now()
    this.playbackState = { mode: 'recording', position: 0, count: 0, playing: false }
    this.emitPlaybackState()
  }

  stopRecording() {
    if (this.playbackState.mode !== 'recording') return
    this.playbackState = { ...this.playbackState, mode: 'live' }
    this.emitPlaybackState()
  }

  exportRecording(): string {
    if (!this.recordedFrames.length) throw new Error('暂无录制的遥测帧')
    return JSON.stringify({ format: 'mozi-telemetry-v1', frames: this.recordedFrames })
  }

  loadRecording(json: string) {
    if (new Blob([json]).size > MAX_IMPORT_BYTES) throw new Error('录制文件不能超过 20 MB')
    const value: unknown = JSON.parse(json)
    if (typeof value !== 'object' || value === null || !('format' in value) ||
      value.format !== 'mozi-telemetry-v1' || !('frames' in value) ||
      !Array.isArray(value.frames) || value.frames.length === 0 ||
      value.frames.length > MAX_RECORDING_FRAMES) {
      throw new Error('录制文件格式不正确')
    }
    const sourceFrames: unknown[] = value.frames
    let previousAt = -1
    const frames: RecordedFrame[] = sourceFrames.map((frame: unknown, index: number) => {
      if (typeof frame !== 'object' || frame === null || !('at' in frame) ||
        typeof frame.at !== 'number' || !Number.isFinite(frame.at) || frame.at < 0 ||
        frame.at < previousAt ||
        !('data' in frame) || typeof frame.data !== 'string') {
        throw new Error(`第 ${index + 1} 帧格式不正确`)
      }
      parseFrame(frame.data)
      previousAt = frame.at
      return { at: frame.at, data: frame.data }
    })
    this.exitReplay()
    this.recordedFrames = frames
    this.playbackState = { mode: 'replay', position: 0, count: frames.length, playing: false }
    this.emitPlaybackState()
    this.applyFrame(parseFrame(frames[0].data))
  }

  playReplay() {
    if (this.playbackState.mode !== 'replay' || this.playbackState.playing) return
    if (this.playbackState.position >= this.recordedFrames.length - 1) this.seekReplay(0)
    this.playbackState = { ...this.playbackState, playing: true }
    this.emitPlaybackState()
    this.scheduleReplayFrame()
  }

  pauseReplay() {
    if (this.replayTimer !== undefined) window.clearTimeout(this.replayTimer)
    this.replayTimer = undefined
    this.playbackState = { ...this.playbackState, playing: false }
    this.emitPlaybackState()
  }

  seekReplay(position: number) {
    if (this.playbackState.mode !== 'replay') return
    this.pauseReplay()
    const index = Math.max(0, Math.min(Math.floor(position), this.recordedFrames.length - 1))
    this.playbackState = { ...this.playbackState, position: index }
    this.emitPlaybackState()
    this.applyFrame(parseFrame(this.recordedFrames[index].data))
  }

  exitReplay() {
    if (this.playbackState.mode === 'replay') this.pauseReplay()
    this.playbackState = { ...this.playbackState, mode: 'live', playing: false }
    this.emitPlaybackState()
  }

  private scheduleReplayFrame() {
    const next = this.playbackState.position + 1
    if (next >= this.recordedFrames.length) { this.pauseReplay(); return }
    const delay = Math.max(20, Math.min(2000,
      this.recordedFrames[next].at - this.recordedFrames[next - 1].at))
    this.replayTimer = window.setTimeout(() => {
      this.playbackState = { ...this.playbackState, position: next }
      this.applyFrame(parseFrame(this.recordedFrames[next].data))
      this.emitPlaybackState()
      this.scheduleReplayFrame()
    }, delay)
  }

  private scheduleUiEmit() {
    const now = performance.now()
    const elapsed = now - this.lastUiEmitAt

    if (elapsed >= UI_THROTTLE_MS) {
      this.lastUiEmitAt = now
      this.flushUi()
      return
    }

    if (this.pendingUiFlushTimer !== undefined) return
    this.pendingUiFlushTimer = window.setTimeout(() => {
      this.pendingUiFlushTimer = undefined
      this.lastUiEmitAt = performance.now()
      this.flushUi()
    }, UI_THROTTLE_MS - elapsed)
  }

  private flushUi() {
    this.uiListeners.forEach((listener) => listener(this.snapshot))
  }

  private setStatus(status: TelemetryConnectionStatus) {
    this.status = status
    this.statusListeners.forEach((listener) => listener(status))
  }

  getSnapshot() {
    return this.snapshot
  }

  getStatus() {
    return this.status
  }

  /** 链路状态 + 重连次数 + 最近一次失败原因，供统一状态面板展示。 */
  getConnectionInfo(): TelemetryConnectionInfo {
    return {
      status: this.status,
      retryAttempt: this.retryAttempt,
      lastError: this.lastError,
    }
  }

  /** 高频订阅：每条 WebSocket 消息都会触发，用于 3D 位姿等零延迟场景。 */
  subscribeDirect(listener: SnapshotListener) {
    this.directListeners.add(listener)
    return () => {
      this.directListeners.delete(listener)
    }
  }

  /** 低频订阅：节流后触发（默认 400ms），用于驱动 React HUD 面板刷新。 */
  subscribeUI(listener: SnapshotListener) {
    this.uiListeners.add(listener)
    return () => {
      this.uiListeners.delete(listener)
    }
  }

  subscribeStatus(listener: StatusListener) {
    this.statusListeners.add(listener)
    return () => {
      this.statusListeners.delete(listener)
    }
  }
}

export const telemetryStore = new TelemetryStore()
