import {
  Activity,
  AlertTriangle,
  BatteryFull,
  BadgeCheck,
  ChevronDown,
  ChevronUp,
  Compass,
  Navigation,
  Radio,
  RefreshCw,
  Route,
  Satellite,
  ShieldCheck,
  Truck,
  Users,
  Zap,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { describeConnection } from '../services/connectionStatus'
import { describeMissionProgress } from '../services/missionProgress'
import type {
  AirspaceConflict,
  AirGroundHandshake,
  AILog,
  Mission,
  Px4BridgeStatus,
  Sector,
  TelemetryConnectionStatus,
  UavCertificate,
  UavTelemetry,
  UgvTelemetry,
} from '../types'

const uavs = [
  { id: 'UAV-001', type: '垂直起降复合翼轻型 · 海岸巡查', color: 'cyan' },
  { id: 'UAV-002', type: '复合翼中型 · 楼宇物流', color: 'green' },
  { id: 'UAV-003', type: '重载六旋翼 · 港区物流', color: 'amber' },
  { id: 'UAV-004', type: '长航时干线机 · 跨区转运', color: 'rose' },
]

function flightModeLabel(mode: string) {
  const labels: Record<string, string> = {
    EN_ROUTE: '自主航线飞行',
    AVOIDING_OBSTACLE: '正在避障',
    RTH_EMERGENCY: '紧急返航',
    RTH_PLANNING: '正在规划返航',
    RTH_HOLD: '返航等待处置',
    RTH_LANDED: '已返航着陆',
    FORMATION_LEADER: '编队领航',
    FORMATION_FOLLOWER: '编队跟随',
    AI_DISPATCHED: '智能任务执行中',
    DISPATCHED_CONTRACT: '派单任务执行中',
    DESCENT_TO_VERTIPORT: '正在下降至接驳机坪',
    HOVER_TRANSFER: '悬停转运中',
    RETURNING_TO_BASE: '正在返回基地',
    RETURNED_TO_BASE: '已返回基地',
    MANUAL: '手动控制',
    ALTCTL: '高度控制',
    POSCTL: '位置控制',
    AUTO_MISSION: '自动任务',
    AUTO_LOITER: '自动悬停',
    AUTO_RTL: '自动返航',
    AUTO_LAND: '自动着陆',
    AUTO_TAKEOFF: '自动起飞',
    OFFBOARD: '外部控制',
    STABILIZED: '自稳飞行',
  }
  return labels[mode.replace(/^PX4_/, '')] ?? '其他飞行模式'
}

interface UavStatusPanelProps {
  telemetry: Record<string, UavTelemetry>
  sectors: Record<string, Sector>
  certificates: Record<string, UavCertificate>
  certificateError: string | null
}

export function UavStatusPanel({
  telemetry,
  sectors,
  certificates,
  certificateError,
}: UavStatusPanelProps) {
  const onlineCount = uavs.filter((uav) => telemetry[uav.id]).length

  return (
    <section className="glass-panel fleet-panel">
      <div className="panel-heading">
        <span className="heading-icon"><Radio size={15} /></span>
        <span>分布式无人机机队</span>
        <span className="panel-count">在线 {onlineCount.toString().padStart(2, '0')} / 04</span>
      </div>
      <div className="fleet-list">
        {uavs.map((uav) => {
          const current = telemetry[uav.id]
          const status = current ? '实时' : '等待数据'
          const sectorName = current
            ? sectors[current.sector_id]?.name ?? current.sector_id
            : '空域数据待接入'
          const certificate = certificates[uav.id]
          const compliant = Boolean(
            current &&
            certificate?.airworthiness_cert_valid &&
            certificate.uom_registration_id &&
            current.battery >= 25,
          )

          return (
            <article className="fleet-item" key={uav.id}>
              <span className={`fleet-indicator ${current ? uav.color : 'muted'}`} />
              <div className="fleet-main">
                <div className="fleet-title">
                  <strong>{uav.id}</strong>
                  <span className={`status-pill status-${current ? uav.color : 'muted'}`}>{status}</span>
                </div>
                <span className="fleet-type">{uav.type}</span>
                <span className="fleet-sector">{sectorName}</span>
                <span className={`fleet-certificate ${compliant ? 'compliant' : 'unverified'}`}>
                  <BadgeCheck size={10} />
                  {certificateError
                    ? '证照校验服务异常'
                    : !certificate
                      ? 'UOM 证照校验中'
                      : !certificate.airworthiness_cert_valid
                        ? '适航证书无效'
                        : !current || current.battery < 25
                          ? '备降储备电量不足'
                          : `${certificate.uom_registration_id} · 储备合规`}
                </span>
                <div className="fleet-stats">
                  <span><Activity size={11} /> {current ? `${current.speed.toFixed(1)} 米/秒` : '速度 --'}</span>
                  <span><BatteryFull size={12} /> {current ? `${current.battery.toFixed(1)}%` : '电量 --'}</span>
                </div>
                <span className="fleet-details">
                  高度 {current ? `${current.alt.toFixed(0)} 米` : '--'} <i />
                  航向 {current ? `${current.heading.toFixed(0)}°` : '--'}
                  {certificate && ` · 载荷 ${certificate.payload_capacity_kg} 千克`}
                </span>
              </div>
            </article>
          )
        })}
      </div>
    </section>
  )
}

const px4ConnectionLabels: Record<Px4BridgeStatus['connection_state'], string> = {
  DISABLED: '桥接已关闭',
  LISTENING: '监听 UDP',
  ONLINE: '心跳在线',
  STALE: '心跳超时',
  ERROR: '链路异常',
}

export function Px4PhysicalTelemetryCard({
  telemetry,
  status,
}: {
  telemetry?: UavTelemetry
  status?: Px4BridgeStatus
}) {
  const isPx4 = telemetry?.telemetry_source === 'PX4_SITL'
  const attitude = telemetry?.attitude
  const connectionState = status?.connection_state ?? 'DISABLED'

  return (
    <section className={`glass-panel px4-panel ${isPx4 ? 'px4-panel-active' : ''}`}>
      <div className="panel-heading">
        <span className="heading-icon"><Compass size={14} /></span>
        <span>PX4 SITL · MAVLink 只读遥测</span>
        <span className={`status-pill ${isPx4 ? 'status-safe' : connectionState === 'ERROR' ? 'status-rose' : 'status-muted'}`}>
          {px4ConnectionLabels[connectionState]}
        </span>
      </div>
      {isPx4 ? (
        <div className="px4-readouts">
          <div><span>横滚 Roll</span><strong>{attitude ? `${attitude.roll.toFixed(1)}°` : '--'}</strong></div>
          <div><span>俯仰 Pitch</span><strong>{attitude ? `${attitude.pitch.toFixed(1)}°` : '--'}</strong></div>
          <div><span>偏航 Yaw</span><strong>{attitude ? `${attitude.yaw.toFixed(1)}°` : '--'}</strong></div>
          <div className="px4-readouts-meta">
            <span><Satellite size={11} /> GPS 星数 {telemetry.px4_satellites ?? '--'}</span>
            <span>电量 {telemetry.px4_battery_valid ? `${telemetry.battery.toFixed(0)}%` : '--'}</span>
            <span>
              解锁 {telemetry.px4_armed === null || telemetry.px4_armed === undefined
                ? '--'
                : telemetry.px4_armed
                  ? '是'
                  : '否'}
            </span>
            <span title={telemetry.flight_mode}>模式 {flightModeLabel(telemetry.flight_mode)}</span>
          </div>
        </div>
      ) : (
        <div className="px4-panel-message">
          {status?.connection_state === 'ERROR'
            ? status.error ?? 'MAVLink UDP 监听失败，请检查端口占用。'
            : status?.connection_state === 'ONLINE' && !status.position_valid
              ? '已收到 PX4 心跳，等待有效定位后接管 UAV-001 显示。'
              : '未接管：UAV-001 使用运动学仿真。启用 MOZI_PX4_ENABLED 后启动 PX4 SITL。'}
        </div>
      )}
      {isPx4 && (
        <div className="px4-readonly-note">只镜像遥测，不向飞控发送控制指令。</div>
      )}
    </section>
  )
}

const ugvStatusLabels: Record<UgvTelemetry['status'], string> = {
  STANDBY: '泊车待命',
  MOVING_TO_DOCK: '驶向接驳机坪',
  DOCK_READY: '车位对准就绪',
  DOCKING: '货箱转运中',
  DELIVERING: '末端配送中',
  DELIVERY_COMPLETED: '配送完成',
}

export function UgvStatusPanel({ ugvs }: { ugvs: UgvTelemetry[] }) {
  return (
    <section className="glass-panel ugv-panel">
      <div className="panel-heading">
        <span className="heading-icon"><Truck size={15} /></span>
        <span>地面机器人车队</span>
        <span className="panel-count">在线 {ugvs.length.toString().padStart(2, '0')}</span>
      </div>
      {ugvs.length === 0 ? (
        <p className="ugv-empty">等待地面机器人遥测接入…</p>
      ) : (
        <div className="ugv-list">
          {ugvs.map((ugv) => (
            <article className="ugv-item" key={ugv.id}>
              <div className="ugv-item-heading">
                <strong><Truck size={12} /> {ugv.id}</strong>
                <span>{ugvStatusLabels[ugv.status]}</span>
              </div>
              <div className="ugv-item-details">
                <span>{ugv.speed.toFixed(1)} 米/秒</span>
                <span>电量 {ugv.battery.toFixed(1)}%</span>
                <span className={ugv.has_cargo ? 'ugv-cargo-loaded' : ''}>
                  {ugv.has_cargo ? '货箱已装载' : '空载'}
                </span>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  )
}

const handshakeStages = [
  { state: 'APPROACHING', label: '空地会合' },
  { state: 'TRANSFERRING', label: '货物交接' },
  { state: 'DELIVERING', label: '末端配送' },
  { state: 'FINISHED', label: '流程完成' },
] as const

const handshakeStateLabels: Record<AirGroundHandshake['mission_state'], string> = {
  IDLE: '等待接驳',
  APPROACHING: '正在会合',
  TRANSFERRING: '正在交接',
  DELIVERING: '末端配送中',
  FINISHED: '配送完成',
}

export function AirGroundHandshakePanel({
  handshake,
  error,
}: {
  handshake: AirGroundHandshake | undefined
  error: string | null
}) {
  if ((!handshake || handshake.mission_state === 'IDLE') && !error) return null
  const missionState = handshake?.mission_state ?? 'IDLE'
  const activeIndex = handshakeStages.findIndex((stage) => stage.state === missionState)

  return (
    <section className="glass-panel air-ground-panel" aria-live="polite">
      <div className="air-ground-heading">
        <div>
          <span className="dispatch-kicker">协同配送进度</span>
          <h2><Truck size={14} /> 空地一体无缝接驳</h2>
        </div>
        <span className={`air-ground-state ${missionState.toLowerCase()}`}>
          {handshakeStateLabels[missionState]}
        </span>
      </div>
      {handshake && (
        <>
          <p className="air-ground-pair">
            {handshake.active_uav ?? '待命'} <span>空中</span>
            <i>↔</i>
            {handshake.active_ugv ?? '待命'} <span>地面</span>
          </p>
          {missionState === 'TRANSFERRING' ? (
            <div className="handoff-progress">
              <div>
                <span>货箱自动转运</span>
                <strong>{handshake.transfer_progress.toFixed(0)}%</strong>
              </div>
              <progress max={100} value={handshake.transfer_progress} />
            </div>
          ) : (
            <div className="handshake-stages">
              {handshakeStages.map((stage, index) => (
                <span
                  className={index < activeIndex ? 'completed' : index === activeIndex ? 'active' : ''}
                  key={stage.state}
                >
                  <i />{stage.label}
                </span>
              ))}
            </div>
          )}
        </>
      )}
      {error && <p className="air-ground-error" role="alert">{error}</p>}
    </section>
  )
}

interface TaskCenterPanelProps {
  telemetry?: Record<string, UavTelemetry>
  handshake?: AirGroundHandshake
  telemetryStale?: boolean
  onReconnect?: () => void
  onViewDetails?: () => void
  missions: Record<string, Mission>
  sectors: Record<string, Sector>
  activeTaskId: string | null
  error: string | null
  loading?: boolean
  onSelectTask: (mission: Mission) => void
  onRetry?: () => void
  expanded: boolean
  onToggleExpanded: () => void
  clientMode?: boolean
}

export function TaskCenterPanel({
  telemetry = {},
  handshake,
  telemetryStale = false,
  onReconnect,
  onViewDetails,
  missions,
  sectors,
  activeTaskId,
  error,
  loading = false,
  onSelectTask,
  onRetry,
  expanded,
  onToggleExpanded,
  clientMode = false,
}: TaskCenterPanelProps) {
  const missionList = Object.values(missions)
  const runningCount = missionList.filter((mission) => mission.state === 'RUNNING').length
  const queuedCount = missionList.filter((mission) => mission.state === 'QUEUEING').length
  const selectedMission = missionList.find((mission) => mission.id === activeTaskId) ?? (clientMode ? missionList[0] : undefined)
  const hasError = Boolean(error)
  const hasStaleList = hasError && missionList.length > 0
  const selectedProgress = selectedMission
    ? describeMissionProgress(selectedMission, telemetry[selectedMission.assigned_uav], handshake, telemetryStale)
    : null

  return (
    <section className={`glass-panel task-panel ${expanded ? 'expanded' : 'collapsed'}`}>
      <div className="panel-heading">
        <span className="heading-icon"><Activity size={15} /></span>
        <span>{clientMode ? '任务详情' : '任务调度中心'}</span>
        <span className="panel-count">任务数 <b>{missionList.length.toString().padStart(2, '0')}</b></span>
        {clientMode && !expanded && hasError && (
          <button
            className="task-panel-error-indicator"
            type="button"
            onClick={onRetry}
            disabled={!onRetry}
            title={onRetry ? `${error}，点击重试` : error ?? undefined}
          >
            {hasStaleList ? '数据可能已过期' : '加载失败'}{onRetry ? ' · 重试' : ''}
          </button>
        )}
        <button
          className="task-panel-toggle"
          type="button"
          onClick={onToggleExpanded}
          aria-expanded={expanded}
          aria-label={expanded ? '收起任务列表' : '展开任务列表'}
          title={expanded ? '收起任务列表' : '展开任务列表'}
        >
          {expanded ? <ChevronDown size={14} /> : <ChevronUp size={14} />}
          <span>{expanded ? '收起' : '展开任务'}</span>
        </button>
      </div>
      {(hasError || telemetryStale) && (
        <div className="task-recovery" role="status">
          <span>{hasError ? '任务更新失败，当前进度待确认。' : '实时数据不可用，进度可能已过期。'}</span>
          {onRetry && <button type="button" onClick={onRetry}>刷新任务</button>}
          {telemetryStale && onReconnect && <button type="button" onClick={onReconnect}>重新连接</button>}
          {onViewDetails && <button type="button" onClick={onViewDetails}>查看连接详情</button>}
        </div>
      )}
      {!expanded && selectedProgress && (
        <div className="task-progress-summary overview-task-detail" role="status">
          <span className="overview-mission-id">{selectedMission?.id}</span>
          <strong>{selectedMission?.name}</strong>
          <span className="overview-mission-status">{selectedProgress.label}</span>
          <div className="mission-stages" aria-label={`任务进度：${selectedProgress.label}`}>
            {selectedProgress.stages.map((stage, index) => <span key={stage} className={index < selectedProgress.step ? 'done' : index === selectedProgress.step ? 'current' : ''}><i />{stage}</span>)}
          </div>
          <dl className="overview-mission-metrics"><div><dt>执行飞行器</dt><dd>{selectedMission?.assigned_uav || '待分配'}</dd></div>
            <div><dt>剩余电量</dt><dd>{selectedMission && telemetry[selectedMission.assigned_uav] ? `${telemetry[selectedMission.assigned_uav].battery.toFixed(1)}%` : '待更新'}</dd></div></dl>
          <p className={selectedProgress.issue ? 'overview-mission-issue' : ''}>{selectedProgress.issue ?? selectedProgress.detail}</p>
          <div className="overview-mission-route"><span>任务区域</span><strong>{selectedMission ? sectors[selectedMission.sector_id]?.name ?? selectedMission.sector_id : '—'}</strong>
            <span>规划航点</span><strong>{selectedMission?.waypoints.length ?? 0} 个</strong></div>
        </div>
      )}
      {expanded ? (
        <div className="task-panel-body is-expanded">
          {hasError && missionList.length === 0 ? (
            <div className="mission-error-block">
              <p className="mission-error" role="status">{error}</p>
              {onRetry && (
                <button className="mission-retry-button" type="button" onClick={onRetry}>
                  <RefreshCw size={12} />
                  <span>重试</span>
                </button>
              )}
            </div>
          ) : loading && missionList.length === 0 ? (
            <p className="mission-placeholder">正在加载任务计划…</p>
          ) : missionList.length === 0 ? (
            <p className="mission-empty">暂无任务，有新任务时将自动显示</p>
          ) : (
            <>
              {hasStaleList && (
                <div className="mission-error-block mission-stale-banner">
                  <p className="mission-error" role="status">{error}（显示上次成功获取的数据）</p>
                  {onRetry && (
                    <button className="mission-retry-button" type="button" onClick={onRetry}>
                      <RefreshCw size={12} />
                      <span>重试</span>
                    </button>
                  )}
                </div>
              )}
              <p className="mission-hint">选择任务卡片，查看规划航线并跟随执行无人机</p>
              <div className="task-list">
                {missionList.map((mission, index) => {
                  const isSelected = activeTaskId === mission.id
                  const progress = describeMissionProgress(mission, telemetry[mission.assigned_uav], handshake, telemetryStale || hasError)

                  return (
                    <button
                      className={`task-item ${isSelected ? 'selected' : ''}`}
                      key={mission.id}
                      type="button"
                      aria-pressed={isSelected}
                      onClick={() => onSelectTask(mission)}
                    >
                      <span className="task-topline">
                        <span className="task-id" title={mission.id}>
                          {clientMode
                            ? `任务 ${String(index + 1).padStart(2, '0')} · ${mission.id.slice(-6)}`
                            : `${mission.id} · ${mission.assigned_uav}`}
                        </span>
                        <span className={`task-state ${mission.state === 'COMPLETED' ? 'completed' : mission.state === 'QUEUEING' ? 'queued' : 'running'}`}>
                          <i />
                          {progress.label}
                        </span>
                      </span>
                      <strong className="task-name">{mission.name}</strong>
                      <span className="mission-stages" aria-label={`任务进度：${progress.label}`}>
                        {progress.stages.map((stage, stageIndex) => (
                          <span key={stage} className={stageIndex < progress.step ? 'done' : stageIndex === progress.step ? 'current' : ''} aria-current={stageIndex === progress.step ? 'step' : undefined}>
                            <i />{stage}
                          </span>
                        ))}
                      </span>
                      <span className={`mission-progress-detail ${progress.issue ? 'is-warning' : ''}`}>{progress.issue ?? progress.detail}</span>
                      <span className="task-detail">
                        {clientMode
                          ? sectors[mission.sector_id]?.name ?? '全城配送'
                          : `${sectors[mission.sector_id]?.name ?? mission.sector_id} · 规划航点 ${mission.waypoints.length} 个`}
                      </span>
                      <span className="task-selection">{isSelected ? '已锁定视角' : '点击定位并查看航线'} ↗</span>
                    </button>
                  )
                })}
              </div>
            </>
          )
          }
        </div>
      ) : clientMode ? null : hasError && missionList.length === 0 ? (
        <div className="mission-error-block">
          <p className="mission-error" role="status">{error}</p>
          {onRetry && (
            <button className="mission-retry-button" type="button" onClick={onRetry}>
              <RefreshCw size={12} />
              <span>重试</span>
            </button>
          )}
        </div>
      ) : (
        <div className="task-collapsed-summary">
          {hasStaleList && (
            <button
              className="task-panel-error-indicator"
              type="button"
              onClick={onRetry}
              disabled={!onRetry}
              title={onRetry ? `${error}，点击重试` : error ?? undefined}
            >
              数据可能已过期{onRetry ? ' · 重试' : ''}
            </button>
          )}
          <span className="task-state"><i />{runningCount} 项执行中</span>
          <span>{queuedCount} 项待开始</span>
          {selectedMission && <strong>当前关注 · {selectedMission.name}</strong>}
          {missionList.length === 0 && <span>{loading ? '正在加载任务…' : '暂无任务'}</span>}
        </div>
      )}
    </section>
  )
}

interface FocusedUavInspectorProps {
  telemetry?: UavTelemetry
  sectors: Record<string, Sector>
  onPlanAvoidance: (uavId: string) => void
  planning: boolean
  planMessage: string | null
  planMessageIsError: boolean
}

export function FocusedUavInspector({
  telemetry,
  sectors,
  onPlanAvoidance,
  planning,
  planMessage,
  planMessageIsError,
}: FocusedUavInspectorProps) {
  if (!telemetry) return null
  const sectorName = sectors[telemetry.sector_id]?.name ?? telemetry.sector_id
  const etaLabel = telemetry.speed > 0
    ? `预计到达 ${Math.ceil(telemetry.dist_to_wp / telemetry.speed)} 秒`
    : '预计到达时间 --'

  return (
    <section className="glass-panel focused-inspector" aria-live="polite">
      <div className="panel-heading">
        <span className="heading-icon"><Navigation size={15} /></span>
        <span>机载遥测 · {telemetry.id}</span>
        <span className="status-pill status-cyan">实时</span>
      </div>
      <div className="inspector-mission">
        <span title={telemetry.flight_mode}>{sectorName} · {flightModeLabel(telemetry.flight_mode)}</span>
        <span>{etaLabel}</span>
      </div>
      <div className="inspector-grid">
        <div><span>飞行高度</span><strong>{telemetry.alt.toFixed(1)} 米</strong></div>
        <div><span>对地速度</span><strong>{telemetry.speed.toFixed(1)} 米/秒</strong></div>
        <div><span>目标航点</span><strong>航点 {telemetry.target_wp_index + 1}</strong></div>
        <div><span>距目标航点</span><strong className="highlight-value">{telemetry.dist_to_wp.toFixed(1)} 米</strong></div>
        <div><span>当前航向</span><strong>{telemetry.heading.toFixed(1)}°</strong></div>
        <div><span>剩余电量</span><strong className={telemetry.battery < 30 ? 'warning-value' : ''}>{telemetry.battery.toFixed(1)}%</strong></div>
      </div>
      <button
        className="avoidance-action"
        type="button"
        disabled={planning}
        onClick={() => onPlanAvoidance(telemetry.id)}
      >
        <Route size={13} />
        {planning ? '正在计算安全航线…' : '三维避障重规划'}
      </button>
      {planMessage && (
        <p
          className={`avoidance-feedback ${planMessageIsError ? 'is-error' : ''}`}
          role={planMessageIsError ? 'alert' : 'status'}
        >
          {planMessage}
        </p>
      )}
    </section>
  )
}

interface CooperativeAction {
  id: 'headon' | 'resolve' | 'formation'
  label: string
}

interface ConflictRadarPanelProps {
  conflicts: AirspaceConflict[]
  aiLatestLog: AILog | null
  activeAction: CooperativeAction['id'] | null
  formationActive: boolean
  feedback: { message: string; isError: boolean } | null
  onAction: (action: CooperativeAction['id']) => void
}

export function ConflictRadarPanel({
  conflicts,
  aiLatestLog,
  activeAction,
  formationActive,
  feedback,
  onAction,
}: ConflictRadarPanelProps) {
  const criticalCount = conflicts.filter((conflict) => conflict.severity === 'RA_CRITICAL').length
  const warning = conflicts.length > 0

  return (
    <section className={`glass-panel conflict-radar ${warning ? 'has-conflict' : ''}`}>
      <div className="panel-heading">
        <span className="heading-icon">
          <AlertTriangle size={15} />
        </span>
        <span>TCAS 空域防撞与协同雷达</span>
        <span className={`status-pill ${criticalCount > 0 ? 'status-rose' : warning ? 'status-amber' : 'status-safe'}`}>
          {criticalCount > 0 ? `${criticalCount} 项 RA` : warning ? `${conflicts.length} 项 TA` : '安全'}
        </span>
      </div>
      <div className="conflict-radar-actions">
        <button
          type="button"
          className="cooperation-button conflict-test"
          disabled={activeAction !== null}
          onClick={() => onAction('headon')}
        >
          <Zap size={12} />
          {activeAction === 'headon' ? '正在注入…' : '注入对头冲突'}
        </button>
        <button
          type="button"
          className="cooperation-button resolve-test"
          disabled={activeAction !== null || criticalCount === 0}
          onClick={() => onAction('resolve')}
        >
          <ShieldCheck size={12} />
          {activeAction === 'resolve' ? '正在解脱…' : 'TCAS 协同解脱'}
        </button>
        <button
          type="button"
          className={`cooperation-button formation-test ${formationActive ? 'active' : ''}`}
          disabled={activeAction !== null}
          onClick={() => onAction('formation')}
        >
          <Users size={12} />
          {activeAction === 'formation'
            ? '正在切换…'
            : formationActive
              ? '解散双机编队'
              : '开启双机编队'}
        </button>
      </div>
      {feedback && (
        <p
          className={`cooperation-feedback ${feedback.isError ? 'is-error' : ''}`}
          role={feedback.isError ? 'alert' : 'status'}
        >
          {feedback.message}
        </p>
      )}
      {conflicts.length === 0 ? (
        <p className="conflict-clear">当前机群间隔安全，无预测冲突。</p>
      ) : (
        <div className="conflict-list" aria-live="polite">
          {conflicts.map((conflict) => (
            <article
              className={`conflict-item ${conflict.severity === 'RA_CRITICAL' ? 'critical' : 'advisory'}`}
              key={`${conflict.uav_a}-${conflict.uav_b}`}
            >
              <div className="conflict-item-heading">
                <strong>{conflict.uav_a} ↔ {conflict.uav_b}</strong>
                <span>{conflict.severity === 'RA_CRITICAL' ? 'RA 紧急避碰' : 'TA 交通警告'}</span>
              </div>
              <p>
                当前间距 {conflict.dist_3d.toFixed(0)} 米 · 最近会遇 {conflict.tcpa_seconds.toFixed(1)} 秒
              </p>
              <p>
                建议：{conflict.uav_a} {conflict.suggested_action_a === 'CLIMB_35M' ? '爬升' : '下降'}
                {' · '}{conflict.uav_b} {conflict.suggested_action_b === 'CLIMB_35M' ? '爬升' : '下降'}
              </p>
            </article>
          ))}
        </div>
      )}
      {aiLatestLog && (
        <div
          className={`ai-latest-log ai-log-${aiLatestLog.level.toLowerCase()}`}
          aria-live="polite"
        >
          <span className="ai-log-level">{aiLatestLog.level}</span>
          <div>
            <strong>{aiLatestLog.title}</strong>
            <p>{aiLatestLog.detail}</p>
            <time>{aiLatestLog.time}</time>
          </div>
        </div>
      )}
    </section>
  )
}

interface BottomMetricsBarProps {
  telemetry: Record<string, UavTelemetry>
  connectionStatus: TelemetryConnectionStatus
  safetyLabel: string
  safetyTone: 'safe' | 'alert' | 'pending'
}

export function BottomMetricsBar({
  telemetry,
  connectionStatus,
  safetyLabel,
  safetyTone,
}: BottomMetricsBarProps) {
  const connection = describeConnection(connectionStatus)
  const connected = connectionStatus === 'connected'

  return (
    <div className="metrics-bar">
      <div className="metric-item">
        <Radio size={14} />
        <span>遥测链路</span>
        <strong>{connected ? `在线 ${Object.keys(telemetry).length} 架 · 5 帧/秒` : connection.label}</strong>
        <i className={connected ? 'metric-good' : 'metric-bad'} />
      </div>
      <div className="metrics-spacer" />
      <div className={`metric-item safety-metric is-${safetyTone}`}>
        <ShieldCheck size={14} />
        <strong>空域安全 · {safetyLabel}</strong>
      </div>
      <SystemClock />
    </div>
  )
}

function SystemClock() {
  const [time, setTime] = useState(() => getBeijingTime())

  useEffect(() => {
    const timer = window.setInterval(() => setTime(getBeijingTime()), 1000)
    return () => window.clearInterval(timer)
  }, [])

  return <span className="system-clock">北京时间&nbsp; {time}</span>
}

function getBeijingTime() {
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).format(new Date())
}
