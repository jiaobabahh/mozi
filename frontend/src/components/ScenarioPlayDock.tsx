import {
  ChevronDown,
  CloudLightning,
  PackageCheck,
  Play,
  Send,
} from 'lucide-react'

export type ScenarioType = 'medical' | 'air_ground' | 'wind'

interface ScenarioPlayDockProps {
  onPlayScenario: (scenario: ScenarioType) => void
  isRunning: boolean
  connected: boolean
  collapsed: boolean
  onToggleCollapsed: () => void
}

export function ScenarioPlayDock({
  onPlayScenario,
  isRunning,
  connected,
  collapsed,
  onToggleCollapsed,
}: ScenarioPlayDockProps) {
  const connectionLabel = connected ? '遥测已连接' : '等待遥测连接后体验'
  const toggleLabel = collapsed
    ? `展开业务场景入口，${connectionLabel}`
    : '收起业务场景入口'

  return (
    <nav
      className={collapsed ? 'scenario-dock is-collapsed' : 'scenario-dock'}
      aria-label="一键业务场景演示"
    >
      {!collapsed && (
        <div className="scenario-dock-label">
          <Play size={14} />
          <span>{connected ? '一键体验业务场景' : '等待遥测连接后体验'}</span>
        </div>
      )}
      {!collapsed && (
        <>
          <button
            className="scenario-card medical"
            type="button"
            disabled={isRunning || !connected}
            onClick={() => onPlayScenario('medical')}
          >
            <Send size={17} />
            <span>
              <strong>特许医疗极速投递</strong>
              <small>合规派单 · 安全送达</small>
            </span>
          </button>
          <button
            className="scenario-card air-ground"
            type="button"
            disabled={isRunning || !connected}
            onClick={() => onPlayScenario('air_ground')}
          >
            <PackageCheck size={17} />
            <span>
              <strong>空地协同跨域配送</strong>
              <small>无人机投递 · 无人车接驳</small>
            </span>
          </button>
          <button
            className="scenario-card wind"
            type="button"
            disabled={isRunning || !connected}
            onClick={() => onPlayScenario('wind')}
          >
            <CloudLightning size={17} />
            <span>
              <strong>强风安全应急防御</strong>
              <small>风场预警 · 智能安全响应</small>
            </span>
          </button>
        </>
      )}
      <button
        className="scenario-dock-toggle"
        type="button"
        aria-expanded={!collapsed}
        aria-label={toggleLabel}
        title={collapsed ? toggleLabel : `${toggleLabel}，让地图视野更完整`}
        onClick={onToggleCollapsed}
      >
        {collapsed ? (
          <>
            <Play size={13} />
            <i className={connected ? 'scenario-dock-status is-connected' : 'scenario-dock-status'} />
            <span className="scenario-dock-collapsed-label">场景</span>
          </>
        ) : (
          <>
            <ChevronDown size={14} />
            <span>收起</span>
          </>
        )}
      </button>
    </nav>
  )
}
