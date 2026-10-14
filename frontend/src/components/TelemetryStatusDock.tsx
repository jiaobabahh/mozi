import { ChevronDown, ChevronUp, RadioTower, RefreshCw } from 'lucide-react'
import type { ConnectionDescriptor } from '../services/connectionStatus'
import type { Px4BridgeStatus } from '../types'

interface TelemetryStatusDockProps {
  /** 链路状态文案由 App 统一计算（services/connectionStatus.ts），本组件只负责展示。 */
  connection: ConnectionDescriptor
  /** 当前遥测 WebSocket 地址，用于排查“连不上”时确认通道是否指向后端。 */
  telemetryUrl: string
  aircraftCount: number
  groundVehicleCount: number
  px4Status?: Px4BridgeStatus
  replaying: boolean
  open: boolean
  onToggle: () => void
  onReconnect: () => void
}

/**
 * 地图右上角“连接状态”面板（默认收起）。
 *
 * 收起时只剩一个靠边的小按钮，不占用任何版面；展开后集中展示链路状态、
 * 在线机队规模、遥测通道与 PX4 物理桥，并提供手动重连入口，
 * 从而把原先分散在顶栏 / 底部状态条 / 客户模式概览条上的重复状态合并到一处。
 */
export function TelemetryStatusDock({
  connection,
  telemetryUrl,
  aircraftCount,
  groundVehicleCount,
  px4Status,
  replaying,
  open,
  onToggle,
  onReconnect,
}: TelemetryStatusDockProps) {
  return (
    <div className="connection-dock">
      <button
        className={`connection-dock-trigger is-${connection.tone} ${open ? 'is-active' : ''}`}
        type="button"
        aria-expanded={open}
        aria-controls="connection-dock-panel"
        aria-label={`连接状态：${connection.label}`}
        title={`连接状态：${connection.label} · ${connection.detail}`}
        onClick={onToggle}
      >
        <i className={`connection-dock-dot is-${connection.tone}`} />
        <RadioTower size={14} />
        <span>{connection.label}</span>
        {open ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
      </button>
      {open && (
        <div
          className="connection-dock-panel"
          id="connection-dock-panel"
          role="dialog"
          aria-label="连接状态与在线机队"
        >
          <div className="connection-dock-heading">
            <strong>连接状态</strong>
            <span className={`connection-dock-badge is-${connection.tone}`}>
              {connection.label}
            </span>
          </div>
          <p className="connection-dock-detail" role="status">{connection.detail}</p>
          <dl className="connection-dock-rows">
            <div>
              <dt>在空飞行器</dt>
              <dd>{aircraftCount} 架</dd>
            </div>
            <div>
              <dt>地面接驳车</dt>
              <dd>{groundVehicleCount} 辆</dd>
            </div>
            <div>
              <dt>遥测通道</dt>
              <dd className="is-mono">{telemetryUrl}</dd>
            </div>
            <div>
              <dt>PX4 物理桥</dt>
              <dd>
                {px4Status
                  ? `${px4Status.enabled ? '已启用' : '未启用'} · ${px4Status.connection_state}`
                  : '未上报'}
              </dd>
            </div>
          </dl>
          {px4Status?.error && (
            <p className="connection-dock-alert" role="alert">PX4 桥：{px4Status.error}</p>
          )}
          {connection.canReconnect ? (
            <>
              <button className="connection-dock-action" type="button" onClick={onReconnect}>
                <RefreshCw size={13} /> 立即重连
              </button>
              <p className="connection-dock-note">
                若重连仍失败，请确认后端已启动并监听 127.0.0.1:8001。
              </p>
            </>
          ) : connection.status === 'connected' ? (
            <p className="connection-dock-note">链路正常，无需操作。</p>
          ) : (
            <>
              <p className="connection-dock-note">正在自动重连，请稍候…</p>
              <p className="connection-dock-note">
                若长时间未恢复，请确认后端已启动并监听 127.0.0.1:8001。
              </p>
            </>
          )}
          {replaying && (
            <p className="connection-dock-note">当前为历史遥测回放，链路状态仅作参考。</p>
          )}
        </div>
      )}
    </div>
  )
}
