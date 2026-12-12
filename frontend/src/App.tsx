import { lazy, Suspense, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  Award,
  BrainCircuit,
  Compass,
  Crosshair,
  CloudLightning,
  FileCheck2,
  ArrowDownCircle,
  LocateFixed,
  Maximize2,
  Minimize2,
  Radio,
  Send,
  X,
  Zap,
} from 'lucide-react'
import { CesiumViewer, type CesiumViewerHandle } from './components/CesiumViewer'
import {
  BottomMetricsBar,
  AirGroundHandshakePanel,
  ConflictRadarPanel,
  FocusedUavInspector,
  Px4PhysicalTelemetryCard,
  TaskCenterPanel,
  UgvStatusPanel,
  UavStatusPanel,
} from './components/DashboardPanels'
import { useMissions } from './hooks/useMissions'
import { useFleetCertificates } from './hooks/useFleetCertificates'
import { useObstacles } from './hooks/useObstacles'
import { useSectors } from './hooks/useSectors'
import { useTelemetry } from './hooks/useTelemetry'
import { ClientTopBar, type ViewMode } from './components/ClientTopBar'
import { ScenarioPlayDock, type ScenarioType } from './components/ScenarioPlayDock'
import { FloatingPanel } from './components/FloatingPanel'
import { TelemetryReplayControls } from './components/TelemetryReplayControls'
import { TelemetryStatusDock } from './components/TelemetryStatusDock'
import { HomeEntry } from './components/HomeEntry'
import { DeliverySimulation } from './components/DeliverySimulation'
import { ChinaDeliveryEntry } from './components/ChinaDeliveryEntry'
import type { DeliveryEntry } from './services/deliveryCities'
import { ExpertActionsMenu } from './components/ExpertActionsMenu'
import { telemetryStore, getTelemetryUrl } from './services/telemetryStore'
import { describeConnection } from './services/connectionStatus'
import type {
  AvoidancePlan,
  AIIntentDispatchResult,
  BidDetail,
  DispatchResult,
  Mission,
  Sector,
  Waypoint,
} from './types'
import { requestJson } from './services/api'
import { feedback, installInteractionFeedback } from './services/interactionFeedback'
import './App.css'
import './polish.css'
import './workspace-layout.css'
import './canva-workspace.css'
import { WorkspaceNavigation, type WorkspacePage } from './components/WorkspaceNavigation'

const AlgorithmDashboard = lazy(() => import('./components/AlgorithmDashboard').then(module => ({ default: module.AlgorithmDashboard })))
const ScenarioWorkbench = lazy(() => import('./components/ScenarioWorkbench').then(module => ({ default: module.ScenarioWorkbench })))

function isWaypoint(value: unknown): value is Waypoint {
  if (typeof value !== 'object' || value === null) return false
  const waypoint = value as Record<string, unknown>
  return ['lon', 'lat', 'alt'].every(
    (key) => typeof waypoint[key] === 'number' && Number.isFinite(waypoint[key]),
  )
}

function isAvoidancePlan(value: unknown): value is AvoidancePlan {
  if (typeof value !== 'object' || value === null) return false
  const plan = value as Record<string, unknown>
  return (
    plan.status === 'SUCCESS' &&
    typeof plan.uav_id === 'string' &&
    Array.isArray(plan.original_waypoints) &&
    plan.original_waypoints.length >= 2 &&
    plan.original_waypoints.every(isWaypoint) &&
    Array.isArray(plan.planned_waypoints) &&
    plan.planned_waypoints.length >= 2 &&
    plan.planned_waypoints.every(isWaypoint)
  )
}

function isBidDetail(value: unknown): value is BidDetail {
  if (typeof value !== 'object' || value === null) return false
  const bid = value as Record<string, unknown>
  return (
    typeof bid.uav_id === 'string' &&
    typeof bid.qualified === 'boolean' &&
    (typeof bid.disqualify_reason === 'string' || bid.disqualify_reason === null) &&
    (typeof bid.bid_cost === 'number' || bid.bid_cost === null) &&
    (bid.current_battery === undefined || typeof bid.current_battery === 'number') &&
    (bid.distance_km === undefined ||
      typeof bid.distance_km === 'number' ||
      bid.distance_km === null)
  )
}

function isDispatchResult(value: unknown): value is DispatchResult {
  if (typeof value !== 'object' || value === null) return false
  const result = value as Record<string, unknown>
  if (
    typeof result.task_id !== 'string' ||
    !Array.isArray(result.all_bids) ||
    !result.all_bids.every(isBidDetail)
  ) {
    return false
  }

  if (result.status === 'SUCCESS') {
    return (
      typeof result.winner_id === 'string' &&
      typeof result.clearance_token === 'string' &&
      typeof result.winning_cost === 'number' &&
      Number.isFinite(result.winning_cost)
    )
  }

  return (
    result.status === 'DISPATCH_FAILED' &&
    result.winner_id === null &&
    (result.reason === undefined || typeof result.reason === 'string') &&
    (result.clearance_token === undefined || result.clearance_token === null)
  )
}

function isAIIntentDispatchResult(value: unknown): value is AIIntentDispatchResult {
  if (typeof value !== 'object' || value === null) return false
  const result = value as Record<string, unknown>
  return (
    result.status === 'SUCCESS' &&
    result.intent === 'DISPATCH_MISSION' &&
    typeof result.confidence === 'number' &&
    Number.isFinite(result.confidence) &&
    result.confidence >= 0 &&
    result.confidence <= 1 &&
    typeof result.mission_name === 'string' &&
    typeof result.target_sector === 'string' &&
    typeof result.assigned_uav === 'string' &&
    isWaypoint(result.target_coordinates) &&
    typeof result.reasoning === 'string' &&
    typeof result.task_id === 'string' &&
    typeof result.clearance_token === 'string' &&
    Array.isArray(result.planned_waypoints) &&
    result.planned_waypoints.length >= 2 &&
    result.planned_waypoints.every(isWaypoint)
  )
}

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

function App() {
  useEffect(installInteractionFeedback, [])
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
  const [planningUavId, setPlanningUavId] = useState<string | null>(null)
  const [avoidancePlan, setAvoidancePlan] = useState<AvoidancePlan | null>(null)
  const [avoidanceFeedback, setAvoidanceFeedback] = useState<{
    message: string
    isError: boolean
  } | null>(null)
  const [activeCooperationAction, setActiveCooperationAction] = useState<
    'headon' | 'resolve' | 'formation' | null
  >(null)
  const [cooperationFeedback, setCooperationFeedback] = useState<{
    message: string
    isError: boolean
  } | null>(null)
  const [isTendering, setIsTendering] = useState(false)
  const [dispatchResult, setDispatchResult] = useState<DispatchResult | null>(null)
  const [dispatchError, setDispatchError] = useState<string | null>(null)
  const [isAirGroundLaunching, setIsAirGroundLaunching] = useState(false)
  const [airGroundError, setAirGroundError] = useState<string | null>(null)
  const [aiCommand, setAiCommand] = useState('')
  const [isAICommandOpen, setIsAICommandOpen] = useState(false)
  const [isAIProcessing, setIsAIProcessing] = useState(false)
  const [aiDispatchResult, setAiDispatchResult] =
    useState<AIIntentDispatchResult | null>(null)
  const [aiCommandError, setAiCommandError] = useState<string | null>(null)
  const [isWindToggling, setIsWindToggling] = useState(false)
  const [windToggleFeedback, setWindToggleFeedback] = useState<string | null>(null)
  const [viewMode, setViewMode] = useState<ViewMode>('client')
  useEffect(() => {
    if (viewMode !== 'client' || !windToggleFeedback || windToggleFeedback.startsWith('风场切换失败')) return
    const timer = window.setTimeout(() => setWindToggleFeedback(null), 4000)
    return () => window.clearTimeout(timer)
  }, [viewMode, windToggleFeedback])
  const [deliverySimulationOpen, setDeliverySimulationOpen] = useState(false)
  const [citySelectionOpen, setCitySelectionOpen] = useState(true)
  const [deliveryEntry, setDeliveryEntry] = useState<DeliveryEntry>({ kind: 'resume' })
  const [deliveryInitialView, setDeliveryInitialView] = useState<'delivery' | 'experiment'>('delivery')
  const [scenarioWorkbenchOpen, setScenarioWorkbenchOpen] = useState(false)
  const [benchmarkOpen, setBenchmarkOpen] = useState(false)
  const [mobileExpertTab, setMobileExpertTab] = useState<'map' | 'fleet' | 'tasks' | 'conflicts' | 'ground' | 'aircraft'>('fleet')
  const [isTaskPanelExpanded, setIsTaskPanelExpanded] = useState(false)
  const [isScenarioDockCollapsed, setIsScenarioDockCollapsed] = useState(true)
  const [isStatusDockOpen, setIsStatusDockOpen] = useState(false)
  const [isHomeOpen, setIsHomeOpen] = useState(getInitialHomeVisibility)
  const [mapNotice, setMapNotice] = useState<string | null>(null)
  const [isMapFullscreen, setIsMapFullscreen] = useState(false)
  const viewerHandleRef = useRef<CesiumViewerHandle | null>(null)
  const workspaceRef = useRef<HTMLElement>(null)
  const [clientFleetOpen, setClientFleetOpen] = useState(false)
  const [isGuideOpen, setIsGuideOpen] = useState(getInitialGuideVisibility)
  const [guideStep, setGuideStep] = useState(0)
  const [isReplaying, setIsReplaying] = useState(
    () => telemetryStore.getPlaybackState().mode === 'replay',
  )
  const [replayActionWarning, setReplayActionWarning] = useState(false)
  useEffect(() => telemetryStore.subscribePlayback((state) => {
    setIsReplaying(state.mode === 'replay')
    if (state.mode === 'replay') {
      setActiveTaskId(null)
      setAvoidancePlan(null)
    }
    if (state.mode !== 'replay') setReplayActionWarning(false)
  }), [])
  const blockDuringReplay = () => {
    if (!isReplaying) return false
    feedback('error')
    setReplayActionWarning(true)
    return true
  }
  useEffect(() => {
    if (aiLatestLog?.level === 'EMERGENCY') {
      refreshMissions()
    }
  }, [aiLatestLog?.level, aiLatestLog?.time, aiLatestLog?.title, refreshMissions])

  // 地图操作提示（定位机队无数据、全屏被拒等）自动消失，避免长期占用画面。
  useEffect(() => {
    if (!mapNotice) return
    const timer = window.setTimeout(() => setMapNotice(null), 6000)
    return () => window.clearTimeout(timer)
  }, [mapNotice])

  useEffect(() => {
    const syncFullscreen = () => setIsMapFullscreen(document.fullscreenElement === workspaceRef.current)
    document.addEventListener('fullscreenchange', syncFullscreen)
    return () => document.removeEventListener('fullscreenchange', syncFullscreen)
  }, [])

  const baseConnectionInfo = describeConnection(
    connection.status,
    connection.retryAttempt,
    connection.lastError,
  )
  const connectionInfo = !isReplaying && dataStale && status === 'connected'
    ? { ...baseConnectionInfo, detail: '连接仍在，但实时数据已超过 5 秒未更新，请重新连接。', tone: 'alert' as const, canReconnect: true }
    : baseConnectionInfo
  // 遥测 WebSocket 地址只依赖 window.location，连接建立期间不会变化，取一次即可。
  const telemetryUrl = useMemo(() => getTelemetryUrl(), [])
  const connectionLabel = isReplaying ? '历史遥测回放' : connectionInfo.detail
  const hasBatteryReserveAlert = Object.values(telemetry).some((aircraft) => aircraft.battery < 25)
  const hasInvalidAirworthinessCertificate = Object.values(certificates).some(
    (certificate) => !certificate.airworthiness_cert_valid,
  )
  const hasUnverifiedAirworthinessCertificate = Object.keys(telemetry).some(
    (aircraftId) => !certificates[aircraftId],
  )
  const safetyLabel = isReplaying ? '回放'
    : status !== 'connected'
    ? '待连接'
    : dataStale || conflicts.length > 0 || hasBatteryReserveAlert || hasInvalidAirworthinessCertificate
      ? '需关注'
      : certificateError
        ? '核验异常'
        : hasUnverifiedAirworthinessCertificate
          ? '核验中'
          : '运行正常'
  const safetyTone = safetyLabel === '运行正常'
    ? 'safe'
    : safetyLabel === '需关注' || safetyLabel === '核验异常'
      ? 'alert'
      : 'pending'
  const footerStatusLabel = safetyLabel === '运行正常'
    ? '系统运行正常'
    : safetyLabel === '需关注'
      ? '空域安全需关注'
      : safetyLabel === '待连接'
        ? '系统连接待确认'
        : safetyLabel === '核验异常'
          ? '适航核验异常'
          : '适航核验中'

  const selectedTaskId = activeTaskId && missions[activeTaskId]
    ? activeTaskId
    : null

  const handleSelectTask = (mission: Mission) => {
    setActiveTaskId(mission.id)
    setActiveSectorId(mission.sector_id)
    if (viewMode === 'expert') setMobileExpertTab('aircraft')
    if (!telemetry[mission.assigned_uav]) setMapNotice('尚未收到执行飞行器的位置，已展示任务航线。请查看连接详情。')
  }

  const handleSelectSector = (sectorId: string) => {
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

  const handleToggleMapFullscreen = async () => {
    const workspace = workspaceRef.current
    if (!workspace) return
    if (document.fullscreenElement === workspace) {
      try {
        await document.exitFullscreen()
      } catch (error) {
        console.warn('退出全屏失败。', error)
      }
      return
    }
    try {
      await workspace.requestFullscreen()
    } catch (error) {
      console.warn('进入全屏失败。', error)
      setMapNotice('浏览器拒绝了全屏请求，请手动按 F11。')
    }
  }

  const handleResetCityView = () => {
    viewerHandleRef.current?.resetToCityView()
    setMapNotice('已回到全城视角')
  }

  const handleFocusFleet = () => {
    const focused = viewerHandleRef.current?.focusFleet() ?? 0
    setMapNotice(
      focused > 0 ? `已定位 ${focused} 架在空飞行器` : '暂无可定位的飞行器，等待遥测数据接入',
    )
  }

  const handlePlanAvoidance = async (uavId: string) => {
    if (blockDuringReplay()) return
    setPlanningUavId(uavId)
    setAvoidanceFeedback(null)
    try {
      const payload = await requestJson(`/api/plan-avoidance/${encodeURIComponent(uavId)}`, {
        method: 'POST',
      })
      if (!isAvoidancePlan(payload) || payload.uav_id !== uavId) {
        throw new TypeError('避障规划响应格式不正确')
      }

      setAvoidancePlan(payload)
      setAvoidanceFeedback({
        message: `避障航线已更新 · ${payload.planned_waypoints.length} 个航点`,
        isError: false,
      })
      feedback('success')
    } catch (error) {
      feedback('error')
      setAvoidanceFeedback({
        message: `重规划失败：${error instanceof Error ? error.message : '未知错误'}`,
        isError: true,
      })
    } finally {
      setPlanningUavId(null)
    }
  }

  const handleCooperationAction = async (
    action: 'headon' | 'resolve' | 'formation',
  ) => {
    if (blockDuringReplay()) return
    const endpoints = {
      headon: '/api/tcas/simulate-headon',
      resolve: '/api/tcas/resolve-auto',
      formation: '/api/formation/toggle',
    }
    setActiveCooperationAction(action)
    setCooperationFeedback(null)
    try {
      const payload = await requestJson(endpoints[action], { method: 'POST' })

      if (action === 'headon') {
        setCooperationFeedback({
          message: '对头冲突场景已注入，TCAS 正在计算最近会遇点。',
          isError: false,
        })
      } else if (action === 'resolve') {
        const resolvedCount =
          typeof payload === 'object' &&
          payload !== null &&
          'resolved_count' in payload &&
          typeof payload.resolved_count === 'number'
            ? payload.resolved_count
            : 0
        setCooperationFeedback({
          message: resolvedCount > 0
            ? `协同解脱指令已下发 · ${resolvedCount} 组冲突`
            : '当前没有需要立即解脱的 RA 冲突。',
          isError: false,
        })
      } else {
        const formation =
          typeof payload === 'object' &&
          payload !== null &&
          'formation' in payload
            ? payload.formation
            : null
        if (formation !== 'ACTIVE' && formation !== 'DISBANDED') {
          throw new TypeError('编队状态响应格式不正确')
        }
        setCooperationFeedback({
          message: formation === 'ACTIVE'
            ? 'UAV-002 正在加入 UAV-001 的右后方伴飞编队。'
            : '双机编队已解散，从机恢复原任务航线。',
          isError: false,
        })
      }
      feedback('success')
    } catch (error) {
      feedback('error')
      setCooperationFeedback({
        message: `协同操作失败：${error instanceof Error ? error.message : '未知错误'}`,
        isError: true,
      })
    } finally {
      setActiveCooperationAction(null)
    }
  }

  const handleEmergencyTender = async () => {
    if (blockDuringReplay()) return
    setIsTendering(true)
    setDispatchError(null)
    try {
      const payload = await requestJson('/api/dispatch/tender-task', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          task_id: `#EMG-${Date.now()}`,
          task_name: '深圳湾口岸特许药械极速跨境投递',
          target_lon: 114.048,
          target_lat: 22.535,
          target_alt: 200,
          payload_kg: 2,
        }),
      })
      if (!isDispatchResult(payload)) {
        throw new TypeError('合规拍卖结果格式不正确')
      }

      setDispatchResult(payload)
      setDispatchError(null)
      if (payload.status === 'SUCCESS') {
        setActiveTaskId(payload.task_id)
        refreshMissions()
      }
      feedback(payload.status === 'SUCCESS' ? 'success' : 'error')
    } catch (error) {
      feedback('error')
      setDispatchResult(null)
      setDispatchError(
        `合规派单请求失败：${error instanceof Error ? error.message : '未知错误'}`,
      )
    } finally {
      setIsTendering(false)
    }
  }

  const handleAirGroundTrigger = async () => {
    if (blockDuringReplay()) return
    setIsAirGroundLaunching(true)
    setAirGroundError(null)
    try {
      const payload = await requestJson('/api/air-ground/trigger', { method: 'POST' })
      if (
        typeof payload !== 'object' ||
        payload === null ||
        !('status' in payload) ||
        payload.status !== 'SUCCESS'
      ) {
        throw new TypeError('空地协同启动响应格式不正确')
      }
      feedback('success')
    } catch (error) {
      feedback('error')
      setAirGroundError(
        `空地接驳启动失败：${error instanceof Error ? error.message : '未知错误'}`,
      )
    } finally {
      setIsAirGroundLaunching(false)
    }
  }

  const handleNaturalDispatch = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (blockDuringReplay()) return
    setIsAIProcessing(true)
    setAiCommandError(null)
    setAiDispatchResult(null)
    try {
      const payload = await requestJson('/api/ai/natural-dispatch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command: aiCommand }),
      })
      if (!isAIIntentDispatchResult(payload)) {
        throw new TypeError('AI 意图派单响应格式不正确')
      }

      setAiDispatchResult(payload)
      setActiveTaskId(payload.task_id)
      setActiveSectorId(payload.target_sector)
      refreshMissions()
      feedback('success')
    } catch (error) {
      feedback('error')
      setAiCommandError(
        `AI 派单失败：${error instanceof Error ? error.message : '未知错误'}`,
      )
    } finally {
      setIsAIProcessing(false)
    }
  }

  const handleWindToggle = async () => {
    if (blockDuringReplay()) return
    setIsWindToggling(true)
    setWindToggleFeedback(null)
    try {
      const payload = await requestJson('/api/wind-hazards/demo-toggle', {
        method: 'POST',
      })
      if (
        typeof payload !== 'object' ||
        payload === null ||
        !('status' in payload) ||
        payload.status !== 'SUCCESS'
      ) {
        throw new TypeError('微气象风场响应格式不正确')
      }
      setWindToggleFeedback('演示风场已切换，状态将通过实时遥测更新。')
      feedback('success')
    } catch (error) {
      feedback('error')
      setWindToggleFeedback(
        `风场切换失败：${error instanceof Error ? error.message : '未知错误'}`,
      )
    } finally {
      setIsWindToggling(false)
    }
  }

  const handlePlayScenario = (scenario: ScenarioType) => {
    setIsScenarioDockCollapsed(true)
    if (scenario === 'medical') {
      void handleEmergencyTender()
    } else if (scenario === 'air_ground') {
      void handleAirGroundTrigger()
    } else if (windHazards.some((hazard) => hazard.wind_speed_mps > 14)) {
      setWindToggleFeedback('强风场景已处于启动状态，可在地图上查看安全响应。')
    } else {
      void handleWindToggle()
    }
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

  const navigateWorkspace = (page: WorkspacePage, runId?: string) => {
    setCitySelectionOpen(false)
    setBenchmarkOpen(page === 'benchmark')
    if (page === 'benchmark') { setScenarioWorkbenchOpen(false); setDeliverySimulationOpen(false); return }
    if (page === 'experiment') { setScenarioWorkbenchOpen(true); setDeliverySimulationOpen(false); return }
    setScenarioWorkbenchOpen(false)
    if (page === 'overview') { setDeliverySimulationOpen(false); return }
    setDeliveryEntry(runId ? { kind: 'run', id: runId } : { kind: 'resume' })
    setDeliveryInitialView(page); setDeliverySimulationOpen(true)
  }
  if (benchmarkOpen) return <Suspense fallback={<main role="status" style={{ padding: 32, color: '#e3edf3' }}>正在载入算法评估…</main>}><AlgorithmDashboard onNavigate={navigateWorkspace} /></Suspense>
  if (citySelectionOpen) return <ChinaDeliveryEntry onSelectCity={city => {
    sessionStorage.removeItem('mozi-delivery-run')
    setDeliveryEntry({ kind: 'city', city }); setDeliveryInitialView('delivery'); setScenarioWorkbenchOpen(false)
    setDeliverySimulationOpen(true); setCitySelectionOpen(false)
  }} onNavigate={navigateWorkspace} />
  if (scenarioWorkbenchOpen) return <Suspense fallback={<main role="status" style={{ padding: 32, color: '#e3edf3' }}>正在载入算法实验…</main>}><ScenarioWorkbench onNavigate={navigateWorkspace} onLegacy={() => {
    setDeliveryEntry({ kind: 'resume' }); setScenarioWorkbenchOpen(false); setDeliveryInitialView('experiment'); setDeliverySimulationOpen(true)
  }} /></Suspense>
  if (deliverySimulationOpen) return <DeliverySimulation onClose={() => setDeliverySimulationOpen(false)} initialView={deliveryInitialView}
    entry={deliveryEntry} onChooseCity={() => setCitySelectionOpen(true)} onNavigate={navigateWorkspace} />

  return (
    <main
      className={`command-center ${viewMode === 'client' ? 'client-mode' : `expert-mode expert-tab-${mobileExpertTab}`} ${
        isTaskPanelExpanded ? 'task-list-expanded' : ''
      } ${
        selectedTaskId ? 'task-selected' : ''
      }`}
    >
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark"><Crosshair size={21} /></div>
          <div>
            <div className="brand-name">SkyMind <span>低空协同</span></div>
            <div className="brand-caption">低空空地协同运行平台</div>
          </div>
        </div>
        <WorkspaceNavigation active="overview" onNavigate={navigateWorkspace} />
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
                className={`wind-toggle-button ${windHazards.some((hazard) => hazard.wind_speed_mps > 14) ? 'wind-danger' : ''}`}
                type="button"
                disabled={isWindToggling}
                onClick={() => { void handleWindToggle() }}
                aria-label="切换演示微气象风场"
                title={windToggleFeedback ?? '切换演示风场强度'}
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
        className="workspace"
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
        {isGuideOpen && viewMode === 'client' && !isHomeOpen && (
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
        <div className="map-toolbar">
          <div className="map-location">
            <span className="location-kicker">当前作业区域</span>
            <strong>中国 · 广东 · {locationLabel}</strong>
            <span className="coordinates">南山 · 福田 · 盐田 · 跨区走廊</span>
          </div>
          <nav className="sector-switcher" aria-label="空域视图切换">
            <button
              className={activeSectorId === 'ALL' ? 'selected' : ''}
              type="button"
              aria-pressed={activeSectorId === 'ALL'}
              onClick={() => handleSelectSector('ALL')}
            >
              全城
            </button>
            {Object.values(sectors).map((sector) => (
              <button
                className={activeSectorId === sector.id ? 'selected' : ''}
                key={sector.id}
                type="button"
                aria-pressed={activeSectorId === sector.id}
                onClick={() => handleSelectSector(sector.id)}
                title={sector.description}
                style={{ '--sector-color': sector.color } as React.CSSProperties}
              >
                {sector.id === 'SECTOR-WEST'
                  ? '南山'
                  : sector.id === 'SECTOR-CENTRAL'
                    ? '福田'
                    : sector.id === 'SECTOR-EAST'
                      ? '盐田'
                      : '跨区走廊'}
              </button>
            ))}
          </nav>
          <div className="map-tools">
            <span className="map-status">
              <span className={`live-indicator ${connection.status}`} />
              {isReplaying ? '回放视图' : dataStale ? '数据过期' : connection.status === 'connected' ? '地图实时' : '地图离线'}
            </span>
            <div className="map-camera-tools" role="group" aria-label="地图镜头控制">
              <button
                type="button"
                onClick={handleResetCityView}
                title="返回中国全局视角并解除跟随"
                aria-label="返回中国全局视角"
              >
                <Compass size={14} />
                <span>中国全局</span>
              </button>
              <button
                type="button"
                onClick={handleFocusFleet}
                title="定位当前在空机队"
                aria-label="定位当前在空机队"
              >
                <LocateFixed size={14} />
                <span>定位机队</span>
              </button>
              <button
                type="button"
                onClick={handleToggleMapFullscreen}
                aria-pressed={isMapFullscreen}
                title={isMapFullscreen ? '退出全屏' : '地图全屏'}
                aria-label={isMapFullscreen ? '退出全屏' : '地图全屏'}
              >
                {isMapFullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
                <span>{isMapFullscreen ? '退出全屏' : '全屏'}</span>
              </button>
            </div>
            <TelemetryReplayControls />
            <TelemetryStatusDock
              connection={connectionInfo}
              telemetryUrl={telemetryUrl}
              aircraftCount={Object.keys(telemetry).length}
              groundVehicleCount={ugvs.length}
              px4Status={px4Status}
              replaying={isReplaying}
              open={isStatusDockOpen}
              onToggle={() => setIsStatusDockOpen((open) => !open)}
              onReconnect={reconnect}
            />
          </div>
        </div>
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
          <>
            <button
              className="ai-command-backdrop"
              type="button"
              aria-label="关闭 AI 意图派单窗口"
              onClick={() => setIsAICommandOpen(false)}
            />
            <div className="ai-command-dock">
              <section
                className="glass-panel ai-command-panel"
                role="dialog"
                aria-modal="true"
                aria-labelledby="ai-command-title"
              >
                <div className="ai-command-heading">
                  <span id="ai-command-title"><BrainCircuit size={14} /> SkyMind AI · 离线意图解析</span>
                  <div>
                    <span className="ai-local-badge">本地规则 · 无外部 LLM</span>
                    <button
                      className="ai-command-close"
                      type="button"
                      aria-label="关闭 AI 意图派单"
                      onClick={() => setIsAICommandOpen(false)}
                    >
                      <X size={14} />
                    </button>
                  </div>
                </div>
                <form className="ai-command-form" onSubmit={(event) => void handleNaturalDispatch(event)}>
                  <input
                    aria-label="自然语言任务指令"
                    value={aiCommand}
                    onChange={(event) => setAiCommand(event.target.value)}
                    placeholder="例如：南山高新园区急需除颤仪，调派复合翼长续航机型前往"
                    maxLength={500}
                  />
                  <button type="submit" disabled={isAIProcessing || aiCommand.trim().length < 4}>
                    <Send size={13} />
                    {isAIProcessing ? '解析中…' : '解析并派单'}
                  </button>
                </form>
                <div className="ai-command-presets">
                  <button
                    type="button"
                    onClick={() => setAiCommand('南山高新园区急需除颤仪，调派复合翼长续航机型前往')}
                  >
                    南山急送除颤仪
                  </button>
                  <button
                    type="button"
                    onClick={() => setAiCommand('盐田港口急需医疗物资，请派重载机型')}
                  >
                    盐田港区重载急件
                  </button>
                </div>
                {aiCommandError && <p className="ai-command-feedback is-error" role="alert">{aiCommandError}</p>}
                {windToggleFeedback && (
                  <p className={`ai-command-feedback ${windToggleFeedback.startsWith('风场切换失败') ? 'is-error' : ''}`} role="status">
                    {windToggleFeedback}
                  </p>
                )}
                {aiDispatchResult && (
                  <div className="ai-dispatch-result" role="status">
                    <div>
                      <strong>{aiDispatchResult.assigned_uav}</strong>
                      <span>{aiDispatchResult.mission_name} · {Math.round(aiDispatchResult.confidence * 100)}% 置信度</span>
                    </div>
                    <p>{aiDispatchResult.reasoning}</p>
                    <code>任务 {aiDispatchResult.task_id} · 空域审查通过</code>
                  </div>
                )}
              </section>
            </div>
          </>
        )}
        <FloatingPanel
          managed={viewMode === 'expert'}
          as="aside"
          className={`left-rail ${clientFleetOpen ? 'is-client-open' : ''}`}
          title="机队与空域信息"
          keepHeightOnMove
        >
          {viewMode === 'client' && (
            <div className="client-fleet-heading">
              <strong>机队与空域详情</strong>
              <button type="button" onClick={() => setClientFleetOpen(false)} aria-label="关闭机队详情">
                <X size={16} />
              </button>
            </div>
          )}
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
        </FloatingPanel>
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
            planMessage={avoidanceFeedback?.message ?? null}
            planMessageIsError={avoidanceFeedback?.isError ?? false}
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
            onPlayScenario={handlePlayScenario}
            isRunning={scenarioIsRunning}
            connected={status === 'connected' && !isReplaying}
            collapsed={isScenarioDockCollapsed}
            onToggleCollapsed={() => {
              setIsScenarioDockCollapsed(!isScenarioDockCollapsed)
              if (isScenarioDockCollapsed) setIsTaskPanelExpanded(false)
            }}
          />
        )}
        {viewMode === 'client' && windToggleFeedback && (
          <p
            className={`scenario-feedback ${windToggleFeedback.startsWith('风场切换失败') ? 'is-error' : ''}`}
            role={windToggleFeedback.startsWith('风场切换失败') ? 'alert' : 'status'}
          >
            <span>{windToggleFeedback}</span>
            <button type="button" aria-label="关闭操作提示" onClick={() => setWindToggleFeedback(null)}><X size={13} /></button>
          </p>
        )}
      </section>

      {(dispatchResult || dispatchError) && (
        <div className="dispatch-modal-backdrop">
          <section
            className="glass-panel dispatch-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="dispatch-modal-title"
          >
            <header className="dispatch-modal-header">
              <div>
                <span className="dispatch-kicker">
                  {viewMode === 'client' ? '医疗物资投递 · 合规审批' : 'CAAC / UOM · CONTRACT NET'}
                </span>
                <h2 id="dispatch-modal-title">
                  <Award size={17} />
                  {viewMode === 'client' ? '任务合规审核结果' : '合规申报与智能竞标结果'}
                </h2>
              </div>
              <button
                className="dispatch-close-button"
                type="button"
                aria-label="关闭派单结果"
                onClick={() => {
                  setDispatchResult(null)
                  setDispatchError(null)
                }}
              >
                <X size={16} />
              </button>
            </header>
            {dispatchError ? (
              <div className="dispatch-error" role="alert">
                <p>{dispatchError}</p>
                <p>请求可能已被受理。请先刷新任务确认结果，再决定是否重新派单。</p>
                <button type="button" onClick={() => { refreshMissions(); setIsTaskPanelExpanded(true); setDispatchError(null); setDispatchResult(null); setMobileExpertTab('tasks') }}>刷新任务并查看结果</button>
              </div>
            ) : dispatchResult?.status === 'SUCCESS' ? (
              <>
                <div className="dispatch-clearance">
                  <div>
                    <FileCheck2 size={14} />
                    {viewMode === 'client' ? '民航合规审核 · 已批准' : '空域计划合规 · 已签发批文'}
                  </div>
                  {viewMode === 'expert' && (
                    <>
                      <code>{dispatchResult.clearance_token}</code>
                      <span>任务编号 {dispatchResult.task_id}</span>
                    </>
                  )}
                </div>
                <div className="dispatch-winner">
                  <span>{viewMode === 'client' ? '执行飞行器' : '中标飞行器'}</span>
                  <strong>{dispatchResult.winner_id}</strong>
                  <span>综合报价 {dispatchResult.winning_cost?.toFixed(2)}</span>
                </div>
                {viewMode === 'expert' && <BidTable result={dispatchResult} />}
                <p className="dispatch-note">
                  {viewMode === 'client'
                    ? '任务已受理并派单，等待配送结果。可在下方任务进度中查看执行状态。'
                    : '中标任务已签约下发；任务航线已更新，可在地图及任务列表中查看。'}
                </p>
              </>
            ) : dispatchResult ? (
              <>
                <p className="dispatch-error" role="alert">
                  合规派单未获批准：{dispatchResult.reason ?? '没有符合条件的竞标机体'}
                </p>
                {viewMode === 'expert' && dispatchResult.all_bids.length > 0 && (
                  <BidTable result={dispatchResult} />
                )}
              </>
            ) : null}
          </section>
        </div>
      )}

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

function BidTable({ result }: { result: DispatchResult }) {
  return (
    <div className="dispatch-bids">
      <div className="dispatch-bids-heading">
        <span>机队合规审查与开标明细</span>
        <span>{result.all_bids.filter((bid) => bid.qualified).length} 家合格投标</span>
      </div>
      {result.all_bids.map((bid) => (
        <article
          className={`dispatch-bid ${bid.uav_id === result.winner_id ? 'winner' : ''} ${bid.qualified ? '' : 'disqualified'}`}
          key={bid.uav_id}
        >
          <div>
            <strong>{bid.uav_id}</strong>
            {bid.uav_id === result.winner_id && <span className="winner-tag">中标</span>}
            {!bid.qualified && <span className="disqualified-tag">资格熔断</span>}
          </div>
          <span>
            {bid.qualified
              ? `报价 ${bid.bid_cost?.toFixed(2)} · ${bid.distance_km?.toFixed(1)} 公里`
              : bid.disqualify_reason ?? '未通过合规审查'}
          </span>
        </article>
      ))}
    </div>
  )
}

export default App
