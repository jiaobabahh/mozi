import { Activity, CircleHelp, Plane, ShieldCheck, Truck } from 'lucide-react'
import { FeedbackControls } from './FeedbackControls'

export type ViewMode = 'client' | 'expert'

interface ClientTopBarProps {
  mode: ViewMode
  onToggleMode: () => void
  onOpenGuide: () => void
  onOpenFleet: () => void
  aircraftCount: number
  groundVehicleCount: number
  safetyLabel: string
  safetyTone: 'safe' | 'alert' | 'pending'
}

export function ClientTopBar({
  mode,
  onToggleMode,
  onOpenGuide,
  onOpenFleet,
  aircraftCount,
  groundVehicleCount,
  safetyLabel,
  safetyTone,
}: ClientTopBarProps) {
  return (
    <div className="client-topbar-content">
      {mode === 'client' && (
        <div className="client-kpis" aria-label="运行概览">
          <span className={`client-kpi safety is-${safetyTone}`}>
            <ShieldCheck size={15} />
            <span>空域安全 <strong>{safetyLabel}</strong></span>
          </span>
          <span className="client-kpi">
            <Plane size={15} />
            <span>在空飞行 <strong>{aircraftCount} 架</strong></span>
          </span>
          <span className="client-kpi">
            <Truck size={15} />
            <span>地面接驳 <strong>{groundVehicleCount} 辆</strong></span>
          </span>
        </div>
      )}
      <div className="client-topbar-actions">
        <FeedbackControls />
        {mode === 'client' && (
          <button className="fleet-toggle" type="button" onClick={onOpenFleet}>
            <Plane size={14} /> 机队
          </button>
        )}
        <button
          className="mode-toggle"
          type="button"
          onClick={onToggleMode}
          aria-label={mode === 'client' ? '切换到专家模式' : '切换到客户模式'}
        >
          <Activity size={14} />
          {mode === 'client' ? '专家模式' : '客户模式'}
        </button>
        <button
          className="guide-button"
          type="button"
          aria-label="打开新手引导"
          title="新手引导"
          onClick={onOpenGuide}
        >
          <CircleHelp size={17} />
        </button>
      </div>
    </div>
  )
}
