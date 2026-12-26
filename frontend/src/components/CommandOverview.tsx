import { useEffect, useState } from 'react'
import {
  BrainCircuit,
  Crosshair,
  CloudLightning,
  ArrowDownCircle,
  Radio,
  Send,
  X,
  Zap,
} from 'lucide-react'
import { onPlatform } from '../services/platformTransport'
import { CommandFleet, CommandGuide } from './CommandPanels'
import { CesiumViewer } from './CesiumViewer'
import {
  BottomMetricsBar,
  AirGroundHandshakePanel,
  ConflictRadarPanel,
  FocusedUavInspector,
  Px4PhysicalTelemetryCard,
  TaskCenterPanel,
  UgvStatusPanel,
  UavStatusPanel,
} from './DashboardPanels'
import { useMissions } from '../hooks/useMissions'
import { useFleetCertificates } from '../hooks/useFleetCertificates'
import { useObstacles } from '../hooks/useObstacles'
import { useSectors } from '../hooks/useSectors'
import { useTelemetry } from '../hooks/useTelemetry'
import { ClientTopBar, type ViewMode } from './ClientTopBar'
import { ScenarioPlayDock } from './ScenarioPlayDock'
import { FloatingPanel } from './FloatingPanel'
import { HomeEntry } from './HomeEntry'
import { ExpertActionsMenu } from './ExpertActionsMenu'
import { WorkspaceNavigation, type WorkspacePage } from './WorkspaceNavigation'
import { DispatchResultDialog } from './DispatchResultDialog'
import { NaturalDispatchDialog } from './NaturalDispatchDialog'
import { MapToolbar } from './MapToolbar'
import { useSimulationCommands } from '../hooks/useSimulationCommands'
import { useMapControls } from '../hooks/useMapControls'
import { overviewStatus } from '../services/overviewStatus'
import type { Mission, Sector } from '../types'

function getInitialGuideVisibility() {
  try {
    return window.localStorage.getItem('mozi-client-guide-complete') !== 'true'
  } catch (error) {
    console.warn('无法读取客户模式引导状态，将显示引导。', error)
    return true
  }
}

/** 首页入口只在首次进入时自动弹出，用户关闭后记住选择。 */
function getInitialHomeVisibility() {
  try {
    return window.localStorage.getItem('mozi-home-entry-dismissed') !== 'true'
  } catch (error) {
    console.warn('无法读取首页入口状态，将显示首页。', error)
    return true
  }
}

export function CommandOverview({ active, onNavigate }: {
  active: boolean
  onNavigate: (page: WorkspacePage) => void
}) {
  const {
    telemetry,
    conflicts,
    status,
    connection,
    reconnect,
    dataStale,
    ugvs,
    airGroundHandshake,
    windHazards,
    aiLatestLog,
    px4Status,
  } = useTelemetry()
  const { missions, error: missionError, loading: missionsLoading, refreshMissions } = useMissions()
  const { sectors, error: sectorError } = useSectors()
  const { obstacles, error: obstacleError } = useObstacles()
  const { certificates, error: certificateError } = useFleetCertificates()
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null)
  const [activeSectorId, setActiveSectorId] = useState('ALL')
  const [aiCommand, setAiCommand] = useState('')
  const [isAICommandOpen, setIsAICommandOpen] = useState(false)
  const [viewMode, setViewMode] = useState<ViewMode>('client')
  const [mobileExpertTab, setMobileExpertTab] = useState<'map' | 'fleet' | 'tasks' | 'conflicts' | 'ground' | 'aircraft'>('fleet')
  const [isTaskPanelExpanded, setIsTaskPanelExpanded] = useState(false)
  const [isScenarioDockCollapsed, setIsScenarioDockCollapsed] = useState(true)
  const [isStatusDockOpen, setIsStatusDockOpen] = useState(false)
  const [isHomeOpen, setIsHomeOpen] = useState(() => !onPlatform() && getInitialHomeVisibility())
  const [clientFleetOpen, setClientFleetOpen] = useState(false)
  const [isGuideOpen, setIsGuideOpen] = useState(() => !onPlatform() && getInitialGuideVisibility())
  const [guideStep, setGuideStep] = useState(0)
  const controls = useMapControls()
  const { workspaceRef, viewerHandleRef, mapNotice, setMapNotice } = controls
  const strongWind = windHazards.some(hazard => hazard.wind_speed_mps > 14)
  const {
    isReplaying, replayActionWarning, playScenario,
    avoidancePlan, avoidanceFeedback, planningUavId, handlePlanAvoidance,
    activeCooperationAction, cooperationFeedback, handleCooperationAction,
    isTendering, dispatchResult, dispatchError, handleEmergencyTender, closeDispatch,
    isAirGroundLaunching, airGroundError, handleAirGroundTrigger,
    isAIProcessing, aiDispatchResult, aiCommandError, handleNaturalDispatch,
    isWindToggling, windNotice, handleWindToggle, dismissWindNotice,
  } = useSimulationCommands({ viewMode, strongWind, refreshMissions, setActiveTaskId, setActiveSectorId })

  useEffect(() => {
    if (aiLatestLog?.level === 'EMERGENCY') {
      refreshMissions()
    }
  }, [aiLatestLog?.level, aiLatestLog?.time, aiLatestLog?.title, refreshMissions])

  if (!active) return null

  const { connectionInfo, connectionLabel, safetyLabel, safetyTone, footerStatusLabel } = overviewStatus({
    connection, isReplaying, dataStale, telemetry, certificates, certificateError, conflicts,
  })

  const selectedTaskId = activeTaskId && missions[activeTaskId]
    ? activeTaskId
    : null

  const handleSelectTask = (mission: Mission) => {
    setMapNotice(null)
    setActiveTaskId(mission.id)
    setActiveSectorId(mission.sector_id)
    if (viewMode === 'expert') setMobileExpertTab('aircraft')
    if (!telemetry[mission.assigned_uav]) setMapNotice('尚未收到执行飞行器的位置，已展示任务航线。请查看连接详情。')
  }

  const handleSelectSector = (sectorId: string) => {
    setMapNotice(null)
    if (onPlatform() && sectorId === 'ALL' && activeSectorId === 'ALL') {
      viewerHandleRef.current?.fitOperationsArea()
    }
    setActiveTaskId(null)
    setActiveSectorId(sectorId)
  }

  /** 关闭首页入口：转到用户选择的功能，并记住“已进入”，不再自动弹出。 */
  const closeHomeEntry = () => {
    setIsHomeOpen(false)
    try {
      window.localStorage.setItem('mozi-home-entry-dismissed', 'true')
    } catch (error) {
      console.warn('无法保存首页入口状态。', error)
    }
  }

  const handleEnterMapFromHome = () => {
    closeHomeEntry()
    viewerHandleRef.current?.resetToCityView()
  }

  const handleOpenTasksFromHome = () => {
    closeHomeEntry()
    setIsTaskPanelExpanded(true)
    setIsScenarioDockCollapsed(true)
  }

  const handleOpenDevicesFromHome = () => {
    closeHomeEntry()
    setIsStatusDockOpen(true)
  }

  const closeGuide = () => {
    setIsGuideOpen(false)
    try {
      window.localStorage.setItem('mozi-client-guide-complete', 'true')
    } catch (error) {
      console.warn('无法保存客户模式引导状态。', error)
    }
  }

  const handleToggleViewMode = () => {
    if (viewMode === 'expert') setIsAICommandOpen(false)
    setViewMode(viewMode === 'client' ? 'expert' : 'client')
  }

  const airGroundBusy = airGroundHandshake !== undefined &&
    ['APPROACHING', 'TRANSFERRING', 'DELIVERING'].includes(
      airGroundHandshake.mission_state,
    )
  const scenarioIsRunning =
    isTendering || isAirGroundLaunching || isWindToggling || airGroundBusy

  const activeMission = selectedTaskId ? missions[selectedTaskId] ?? null : null
  const focusUavId = activeMission?.assigned_uav ?? null
  const focusedTelemetry = focusUavId ? telemetry[focusUavId] : undefined
  const activeSector: Sector | null = activeSectorId === 'ALL'
    ? null
    : sectors[activeSectorId] ?? null
  const locationLabel = activeSector?.name ?? '深圳全城态势'
  const visibleAvoidancePlan = avoidancePlan?.uav_id === focusUavId
    ? avoidancePlan
    : null

  const planFeedback = avoidanceFeedback?.uavId === focusUavId ? avoidanceFeedback : null

  return (
    <main
      className={`command-center ${viewMode === 'client' ? 'client-mode' : `expert-mode expert-tab-${mobileExpertTab}`} ${
        isTaskPanelExpanded ? 'task-list-expanded' : ''
      } ${
        selectedTaskId ? 'task-selected' : ''
      }`}
    >
      <header className="topbar">
        {onPlatform() ? <h1 className="mz-command-title">指挥总览</h1> : <div className="brand">
          <div className="brand-mark"><Crosshair size={21} /></div>
          <div>
            <div className="brand-name">SkyMind <span>低空协同</span></div>
            <div className="brand-caption">低空空地协同运行平台</div>
          </div>
        </div>}
        <WorkspaceNavigation active="overview" onNavigate={onNavigate} />
        <div className={`topbar-center ${viewMode === 'client' ? 'client-live' : ''}`} aria-live="polite">
          <span className={`live-indicator ${status}`} />
          <span>{connectionLabel}</span>
          <span className="topbar-divider" />
          {viewMode === 'expert' && <span className="muted">实时运行态势</span>}
        </div>
        <div className="topbar-actions">
          {viewMode === 'expert' && (
            <ExpertActionsMenu>
              <button
                className="air-ground-launch-button"
                type="button"
                disabled={isAirGroundLaunching || airGroundBusy}
                aria-label={airGroundBusy ? '空地接驳执行中' : '启动空地接驳'}
                title={airGroundBusy ? '空地接驳执行中' : '启动空地接驳'}
                onClick={() => { void handleAirGroundTrigger() }}
              >
                <ArrowDownCircle size={13} />
                {isAirGroundLaunching
                  ? '正在呼叫空地车队…'
                  : airGroundBusy
                    ? '空地接驳执行中'
                    : airGroundHandshake?.mission_state === 'FINISHED'
                      ? '重新启动空地接驳'
                      : '启动空地接驳 · UAV-002 + UGV-01'}
              </button>
              <button
                className="tender-launch-button"
                type="button"
                disabled={isTendering}
                aria-label={isTendering ? '正在审批与竞标' : '发布应急任务 · 合规拍卖'}
                title={isTendering ? '正在审批与竞标' : '发布应急任务 · 合规拍卖'}
                onClick={() => { void handleEmergencyTender() }}
              >
                <Send size={13} />
                {isTendering ? '正在审批与竞标…' : '发布应急任务 · 合规拍卖'}
              </button>
              <button
                className={`wind-toggle-button ${strongWind ? 'wind-danger' : ''}`}
                type="button"
                disabled={isWindToggling}
                onClick={() => { void handleWindToggle() }}
                aria-label="切换演示微气象风场"
                title={windNotice?.message ?? '切换演示风场强度'}
              >
                <CloudLightning size={13} />
                {isWindToggling
                  ? '切换中…'
                  : `风场 ${windHazards[0]?.wind_speed_mps.toFixed(1) ?? '--'} m/s`}
              </button>
              <button
                className={`icon-button ai-command-launch ${isAICommandOpen ? 'active' : ''}`}
                type="button"
                aria-label="打开 AI 意图派单"
                aria-expanded={isAICommandOpen}
                onClick={() => { setIsAICommandOpen((open) => !open) }}
              >
                <BrainCircuit size={17} />
              </button>
              <div className="operator">
                <div className="operator-avatar">值</div>
                <div className="operator-info">
                  <strong>值班操作员</strong>
                  <span>指挥席</span>
                </div>
              </div>
            </ExpertActionsMenu>
          )}
          <ClientTopBar
            mode={viewMode}
            onToggleMode={handleToggleViewMode}
            onOpenGuide={() => {
              setGuideStep(0)
              setIsGuideOpen(true)
            }}
            onOpenFleet={() => setClientFleetOpen((open) => !open)}
            aircraftCount={Object.keys(telemetry).length}
            groundVehicleCount={ugvs.length}
            safetyLabel={safetyLabel}
            safetyTone={safetyTone}
          />
        </div>
      </header>

      <section
        className={onPlatform() && controls.isMapFullscreen ? 'workspace mz-expanded' : 'workspace'}
        ref={workspaceRef}
        aria-label="SkyMind 低空运行指挥中心"
      >
        {viewMode === 'client' && <div className="overview-context"><div><h1>城市运行总览</h1><p>先看任务状态，再定位飞行器与航线。</p></div>
          <span className={`workspace-state ${safetyTone === 'safe' ? 'is-running' : safetyTone === 'alert' ? 'is-blocked' : 'is-paused'}`}>{safetyLabel}</span></div>}
        {viewMode === 'expert' && (
          <nav className="expert-mobile-tabs" aria-label="专家视图面板">
            {([
              ['map', '地图'],
              ['fleet', '机队'],
              ['tasks', '任务'],
              ['conflicts', '防撞'],
              ['ground', '接驳'],
              ['aircraft', '飞行器'],
            ] as const).map(([tab, label]) => (
              <button
                key={tab}
                type="button"
                aria-pressed={mobileExpertTab === tab}
                className={mobileExpertTab === tab ? 'is-active' : ''}
                onClick={() => {
                  setMobileExpertTab(tab)
                  if (tab === 'tasks') setIsTaskPanelExpanded(true)
                }}
              >
                {label}
              </button>
            ))}
          </nav>
        )}
        <div className="map-layer">
          <CesiumViewer
            ref={viewerHandleRef}
            telemetryData={telemetry}
            ugvs={ugvs}
            windHazards={windHazards}
            handshake={airGroundHandshake}
            activeMission={activeMission}
            focusUavId={focusUavId}
            sectors={sectors}
            activeSectorId={activeSectorId}
            obstacles={obstacles}
            avoidancePlan={visibleAvoidancePlan}
            conflicts={conflicts}
            clientMode={viewMode === 'client'}
          />
        </div>
        <div className="map-vignette" />
        {mapNotice && (
          <p className="map-notice" role="status" aria-live="polite">{mapNotice}</p>
        )}
        {isGuideOpen && onPlatform() && <CommandGuide expert={viewMode === 'expert'} onClose={() => setIsGuideOpen(false)} />}
        {isGuideOpen && !onPlatform() && viewMode === 'client' && !isHomeOpen && (
          <section className="product-tour" aria-live="polite" aria-label="新手引导">
            <span className="tour-step">快速了解 · {guideStep + 1} / 3</span>
            <strong>
              {[
                '全城低空航路态势，一屏掌握运行情况',
                '展开任务列表并选择任务，即可查看对应无人机位置与航线',
                '在下方选择业务场景，一键体验完整流程',
              ][guideStep]}
            </strong>
            <div className="tour-actions">
              <button type="button" onClick={closeGuide}>跳过引导</button>
              <button
                type="button"
                onClick={() => guideStep < 2 ? setGuideStep((step) => step + 1) : closeGuide()}
              >
                {guideStep < 2 ? '下一步' : '开始体验'}
              </button>
            </div>
          </section>
        )}
        <MapToolbar
          controls={controls}
          locationLabel={locationLabel}
          activeSectorId={activeSectorId}
          sectors={sectors}
          handleSelectSector={handleSelectSector}
          connectionInfo={connectionInfo}
          isReplaying={isReplaying}
          dataStale={dataStale}
          aircraftCount={Object.keys(telemetry).length}
          groundVehicleCount={ugvs.length}
          px4Status={px4Status}
          isStatusDockOpen={isStatusDockOpen}
          onToggleStatus={() => setIsStatusDockOpen(open => !open)}
          reconnect={reconnect}
        />
        {replayActionWarning && (
          <p className="telemetry-replay-warning" role="alert">
            回放期间不能操作实时仿真。请先点击“返回实时”。
          </p>
        )}
        {!isReplaying && (status !== 'connected' || dataStale) && (
          <div className="telemetry-recovery" role="status">
            <span>{dataStale ? '实时数据已超过 5 秒未更新，显示上次记录。' : `${connectionInfo.label}：${connectionInfo.detail}`}</span>
            <button type="button" onClick={reconnect}>重新连接</button>
            <button type="button" onClick={() => setIsStatusDockOpen(true)}>查看详情</button>
          </div>
        )}
        {isAICommandOpen && (
          <NaturalDispatchDialog
            aiCommand={aiCommand}
            setAiCommand={setAiCommand}
            aiDispatchResult={aiDispatchResult}
            aiCommandError={aiCommandError}
            isAIProcessing={isAIProcessing}
            windNotice={windNotice}
            onClose={() => setIsAICommandOpen(false)}
            onDispatch={handleNaturalDispatch}
          />
        )}
        <CommandFleet expert={viewMode === 'expert'} open={clientFleetOpen} onClose={() => setClientFleetOpen(false)}>
          <UavStatusPanel
            telemetry={telemetry}
            sectors={sectors}
            certificates={certificates}
            certificateError={certificateError}
          />
          <Px4PhysicalTelemetryCard
            telemetry={telemetry['UAV-001']}
            status={px4Status}
          />
          <UgvStatusPanel ugvs={ugvs} />
          <div className="airspace-card">
            <div className="panel-heading">
              <span className="heading-icon"><Radio size={15} /></span>
              <span>空域状态</span>
              <span className="status-pill status-safe">{sectorError ? '异常' : '正常'}</span>
            </div>
            <div className="airspace-content">
              <div className="airspace-symbol"><Crosshair size={23} /></div>
              <div>
                <strong>{activeSector?.name ?? '全城分布式空域'}</strong>
                <span>{activeSector?.description ?? '南山、福田、盐田及跨区走廊'}</span>
              </div>
            </div>
            <div className="airspace-foot">
              <span>{obstacleError ?? sectorError ?? '电子围栏与动态禁飞区'}</span>
              <strong>{obstacles.length.toString().padStart(2, '0')} 个禁飞区</strong>
            </div>
          </div>
        </CommandFleet>
        <FloatingPanel
          managed={viewMode === 'expert'}
          className="focused-inspector-dock"
          title="飞行器详情"
          minWidth={250}
          minHeight={190}
        >
          <FocusedUavInspector
            telemetry={focusedTelemetry}
            sectors={sectors}
            onPlanAvoidance={handlePlanAvoidance}
            planning={planningUavId === focusUavId}
            planMessage={planFeedback?.message ?? null}
            planMessageIsError={planFeedback?.isError ?? false}
          />
          {!focusedTelemetry && (
            <div className="mobile-inspector-empty">
              <strong>尚未选择飞行器</strong>
              <p>前往“任务”面板选择一项任务，即可查看执行飞行器的实时状态与航线。</p>
              <button type="button" onClick={() => setMobileExpertTab('tasks')}>查看任务</button>
            </div>
          )}
        </FloatingPanel>
        <FloatingPanel
          managed={viewMode === 'expert'}
          className="conflict-radar-dock"
          title="空域防撞雷达"
          minWidth={280}
          minHeight={120}
        >
          <ConflictRadarPanel
            conflicts={conflicts}
            aiLatestLog={aiLatestLog}
            activeAction={activeCooperationAction}
            formationActive={Boolean(telemetry['UAV-002']?.leader_id)}
            feedback={cooperationFeedback}
            onAction={handleCooperationAction}
          />
        </FloatingPanel>
        {viewMode === 'expert' && (
          <FloatingPanel
            managed
            className="air-ground-dock"
            title="空地接驳进度"
            minWidth={270}
            minHeight={120}
          >
            <AirGroundHandshakePanel
              handshake={airGroundHandshake}
              error={airGroundError}
            />
          </FloatingPanel>
        )}
        {viewMode === 'expert' && (
          <div className="expert-mobile-ground" aria-label="空地接驳详情">
            <UgvStatusPanel ugvs={ugvs} />
            <div className="expert-ground-progress glass-panel">
              <div className="panel-heading">空地接驳进度</div>
              {(airGroundHandshake && airGroundHandshake.mission_state !== 'IDLE') || airGroundError ? (
                <AirGroundHandshakePanel handshake={airGroundHandshake} error={airGroundError} />
              ) : (
                <p>尚未启动空地接驳。点击右上角“操作”启动接驳流程。</p>
              )}
            </div>
          </div>
        )}
        <FloatingPanel
          managed={viewMode === 'expert'}
          className="map-legend"
          title="地图图例"
          minWidth={360}
          minHeight={40}
        >
          <span><i className="legend-dot legend-cyan" /> 正在飞行</span>
          <span><i className="legend-dot legend-green" /> 执行任务中</span>
          <span><i className="legend-line" /> 高度投影线</span>
          <span><i className="legend-line legend-route" /> 规划航线</span>
          <span><i className="legend-dot legend-waypoint" /> 航路点</span>
          <span><i className="legend-dot legend-nfz" /> 禁飞区</span>
          <span><i className="legend-dot legend-wind" /> 微气象风场</span>
          <span><i className="legend-line legend-safe-route" /> 安全避障航线</span>
        </FloatingPanel>
        <FloatingPanel
          managed
          className="task-dock"
          title="任务面板"
          minWidth={360}
          minHeight={58}
        >
          {viewMode === 'client' && !isReplaying && (
            <AirGroundHandshakePanel
              handshake={airGroundHandshake}
              error={airGroundError}
            />
          )}
          <TaskCenterPanel
            telemetry={isReplaying ? {} : telemetry}
            handshake={isReplaying ? undefined : airGroundHandshake}
            telemetryStale={!isReplaying && (status !== 'connected' || dataStale)}
            onReconnect={isReplaying ? undefined : reconnect}
            onViewDetails={isReplaying ? undefined : () => setIsStatusDockOpen(true)}
            missions={isReplaying ? {} : missions}
            sectors={sectors}
            activeTaskId={selectedTaskId}
            error={isReplaying ? '回放文件仅包含遥测；任务列表请在实时模式查看。' : missionError}
            loading={isReplaying ? false : missionsLoading}
            onSelectTask={handleSelectTask}
            onRetry={isReplaying ? undefined : refreshMissions}
            expanded={isTaskPanelExpanded}
            onToggleExpanded={() => {
              setIsTaskPanelExpanded(!isTaskPanelExpanded)
              if (!isTaskPanelExpanded) setIsScenarioDockCollapsed(true)
            }}
            clientMode={viewMode === 'client'}
          />
        </FloatingPanel>
        {viewMode === 'client' && (
          <ScenarioPlayDock
            onPlayScenario={scenario => {
              setIsScenarioDockCollapsed(true)
              playScenario(scenario)
            }}
            isRunning={scenarioIsRunning}
            connected={status === 'connected' && !isReplaying}
            collapsed={isScenarioDockCollapsed}
            onToggleCollapsed={() => {
              setIsScenarioDockCollapsed(!isScenarioDockCollapsed)
              if (isScenarioDockCollapsed) setIsTaskPanelExpanded(false)
            }}
          />
        )}
        {viewMode === 'client' && windNotice && (
          <p
            className={`scenario-feedback ${windNotice.isError ? 'is-error' : ''}`}
            role={windNotice.isError ? 'alert' : 'status'}
          >
            <span>{windNotice.message}</span>
            <button type="button" aria-label="关闭操作提示" onClick={dismissWindNotice}><X size={13} /></button>
          </p>
        )}
      </section>

      <DispatchResultDialog
        viewMode={viewMode}
        dispatchResult={dispatchResult}
        dispatchError={dispatchError}
        onClose={closeDispatch}
        onRefreshTasks={() => {
          refreshMissions()
          setIsTaskPanelExpanded(true)
          closeDispatch()
          setMobileExpertTab('tasks')
        }}
      />

      <BottomMetricsBar
        telemetry={telemetry}
        connectionStatus={status}
        safetyLabel={safetyLabel}
        safetyTone={safetyTone}
      />
      <footer className="status-footer">
        <span><Zap size={12} /> {footerStatusLabel}</span>
        <span>
          SkyMind 数字孪生 <i />
          通信链路{connectionInfo.label}
        </span>
      </footer>
      <HomeEntry
        open={isHomeOpen}
        aircraftCount={Object.keys(telemetry).length}
        missionCount={Object.keys(missions).length}
        connectionLabel={connectionInfo.label}
        connectionDetail={connectionLabel}
        onEnterMap={handleEnterMapFromHome}
        onOpenTasks={handleOpenTasksFromHome}
        onOpenDevices={handleOpenDevicesFromHome}
        onClose={closeHomeEntry}
      />
    </main>
  )
}
