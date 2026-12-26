import { useEffect, useState } from 'react'
import type { ViewMode } from '../components/ClientTopBar'
import type { ScenarioType } from '../components/ScenarioPlayDock'
import type { AIIntentDispatchResult, AvoidancePlan, DispatchResult } from '../types'
import { feedback } from '../services/interactionFeedback'
import { createLiveCommands } from '../services/liveCommands'
import { telemetryStore } from '../services/telemetryStore'
import {
  cooperate,
  dispatchNaturalCommand,
  planAvoidance,
  tenderEmergencyTask,
  toggleWind,
  triggerAirGround,
  type CooperationAction,
} from '../services/simulationCommands'

interface Notice {
  message: string
  isError: boolean
}

interface CommandOptions {
  viewMode: ViewMode
  strongWind: boolean
  refreshMissions: () => void
  setActiveTaskId: (id: string | null) => void
  setActiveSectorId: (id: string) => void
}

export function useSimulationCommands({
  viewMode, strongWind, refreshMissions, setActiveTaskId, setActiveSectorId,
}: CommandOptions) {
  const [planningUavId, setPlanningUavId] = useState<string | null>(null)
  const [avoidancePlan, setAvoidancePlan] = useState<AvoidancePlan | null>(null)
  const [avoidanceFeedback, setAvoidanceFeedback] = useState<(Notice & { uavId: string }) | null>(null)
  const [activeCooperationAction, setActiveCooperationAction] = useState<CooperationAction | null>(null)
  const [cooperationFeedback, setCooperationFeedback] = useState<Notice | null>(null)
  const [isTendering, setIsTendering] = useState(false)
  const [dispatchResult, setDispatchResult] = useState<DispatchResult | null>(null)
  const [dispatchError, setDispatchError] = useState<string | null>(null)
  const [isAirGroundLaunching, setIsAirGroundLaunching] = useState(false)
  const [airGroundError, setAirGroundError] = useState<string | null>(null)
  const [isAIProcessing, setIsAIProcessing] = useState(false)
  const [aiDispatchResult, setAiDispatchResult] = useState<AIIntentDispatchResult | null>(null)
  const [aiCommandError, setAiCommandError] = useState<string | null>(null)
  const [isWindToggling, setIsWindToggling] = useState(false)
  const [windNotice, setWindNotice] = useState<Notice | null>(null)
  const [isReplaying, setIsReplaying] = useState(() => telemetryStore.getPlaybackState().mode === 'replay')
  const [replayActionWarning, setReplayActionWarning] = useState(false)
  const [commands] = useState(() => createLiveCommands(() => {
    feedback('error')
    setReplayActionWarning(true)
  }))

  useEffect(() => {
    const syncReplay = () => {
      const replay = telemetryStore.getPlaybackState().mode === 'replay'
      commands.setReplay(replay)
      setIsReplaying(replay)
      if (replay) {
        setActiveTaskId(null)
        setAvoidancePlan(null)
        setAvoidanceFeedback(null)
      } else {
        setReplayActionWarning(false)
      }
    }
    syncReplay()
    const unsubscribe = telemetryStore.subscribePlayback(syncReplay)
    return () => {
      unsubscribe()
      commands.setReplay(true)
    }
  }, [commands, setActiveTaskId])

  useEffect(() => {
    if (viewMode !== 'client' || !windNotice || windNotice.isError) return
    const timer = window.setTimeout(() => setWindNotice(null), 4000)
    return () => window.clearTimeout(timer)
  }, [viewMode, windNotice])

  function handlePlanAvoidance(uavId: string) {
    return commands.run('avoidance', {
      start() {
        setPlanningUavId(uavId)
        setAvoidanceFeedback(null)
      },
      request: () => planAvoidance(uavId),
      success(plan) {
        setAvoidancePlan(plan)
        setAvoidanceFeedback({ uavId, message: `避障航线已更新 · ${plan.planned_waypoints.length} 个航点`, isError: false })
        feedback('success')
      },
      failure(message) {
        setAvoidanceFeedback({ uavId, message: `重规划失败：${message}`, isError: true })
        feedback('error')
      },
      finish: () => setPlanningUavId(null),
    }, uavId)
  }

  function handleCooperationAction(action: CooperationAction) {
    return commands.run('cooperation', {
      start() {
        setActiveCooperationAction(action)
        setCooperationFeedback(null)
      },
      request: () => cooperate(action),
      success(message) {
        setCooperationFeedback({ message, isError: false })
        feedback('success')
      },
      failure(message) {
        setCooperationFeedback({ message: `协同操作失败：${message}`, isError: true })
        feedback('error')
      },
      finish: () => setActiveCooperationAction(null),
    })
  }

  function closeDispatch() {
    setDispatchResult(null)
    setDispatchError(null)
  }

  function handleEmergencyTender() {
    return commands.run('tender', {
      start() {
        setIsTendering(true)
        setDispatchError(null)
      },
      request: tenderEmergencyTask,
      success(result) {
        setDispatchResult(result)
        if (result.status === 'SUCCESS') {
          setActiveTaskId(result.task_id)
          refreshMissions()
        }
        feedback(result.status === 'SUCCESS' ? 'success' : 'error')
      },
      failure(message) {
        setDispatchResult(null)
        setDispatchError(`合规派单请求失败：${message}`)
        feedback('error')
      },
      finish: () => setIsTendering(false),
    })
  }

  function handleAirGroundTrigger() {
    return commands.run('airGround', {
      start() {
        setIsAirGroundLaunching(true)
        setAirGroundError(null)
      },
      request: triggerAirGround,
      success: () => feedback('success'),
      failure(message) {
        setAirGroundError(`空地接驳启动失败：${message}`)
        feedback('error')
      },
      finish: () => setIsAirGroundLaunching(false),
    })
  }

  function handleNaturalDispatch(command: string) {
    return commands.run('natural', {
      start() {
        setIsAIProcessing(true)
        setAiCommandError(null)
        setAiDispatchResult(null)
      },
      request: () => dispatchNaturalCommand(command),
      success(result) {
        setAiDispatchResult(result)
        setActiveTaskId(result.task_id)
        setActiveSectorId(result.target_sector)
        refreshMissions()
        feedback('success')
      },
      failure(message) {
        setAiCommandError(`AI 派单失败：${message}`)
        feedback('error')
      },
      finish: () => setIsAIProcessing(false),
    })
  }

  function handleWindToggle() {
    return commands.run('wind', {
      start() {
        setIsWindToggling(true)
        setWindNotice(null)
      },
      request: toggleWind,
      success() {
        setWindNotice({ message: '演示风场已切换，状态将通过实时遥测更新。', isError: false })
        feedback('success')
      },
      failure(message) {
        setWindNotice({ message: `风场切换失败：${message}`, isError: true })
        feedback('error')
      },
      finish: () => setIsWindToggling(false),
    })
  }

  function playScenario(scenario: ScenarioType) {
    if (scenario === 'medical') void handleEmergencyTender()
    else if (scenario === 'air_ground') void handleAirGroundTrigger()
    else if (strongWind) setWindNotice({ message: '强风场景已处于启动状态，可在地图上查看安全响应。', isError: false })
    else void handleWindToggle()
  }

  return {
    isReplaying, replayActionWarning, playScenario,
    avoidancePlan, avoidanceFeedback, planningUavId, handlePlanAvoidance,
    activeCooperationAction, cooperationFeedback, handleCooperationAction,
    isTendering, dispatchResult, dispatchError, handleEmergencyTender, closeDispatch,
    isAirGroundLaunching, airGroundError, handleAirGroundTrigger,
    isAIProcessing, aiDispatchResult, aiCommandError, handleNaturalDispatch,
    isWindToggling, windNotice, handleWindToggle, dismissWindNotice: () => setWindNotice(null),
  }
}
