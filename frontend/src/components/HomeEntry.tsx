import { ListChecks, Map, RadioTower, X } from 'lucide-react'

interface HomeEntryProps {
  open: boolean
  aircraftCount: number
  missionCount: number
  connectionLabel: string
  connectionDetail: string
  /** 进入指挥地图：关闭首页并把镜头复位到全城视角。 */
  onEnterMap: () => void
  /** 查看任务：关闭首页并展开任务进度面板。 */
  onOpenTasks: () => void
  /** 连接设备：关闭首页并展开右上角连接状态面板。 */
  onOpenDevices: () => void
  /** 关闭首页（按用户选择记住，不再自动弹出）。 */
  onClose: () => void
}

/**
 * 首页入口：首次进入时让运行人员先选“去哪”，避免直接落到满屏图上不知所措。
 * 三个入口都对应真实功能，不放置占位按钮。
 */
export function HomeEntry({
  open,
  aircraftCount,
  missionCount,
  connectionLabel,
  connectionDetail,
  onEnterMap,
  onOpenTasks,
  onOpenDevices,
  onClose,
}: HomeEntryProps) {
  if (!open) return null

  return (
    <div className="home-entry" role="dialog" aria-modal="true" aria-labelledby="home-entry-title">
      <div className="home-entry-panel">
        <div className="home-entry-heading">
          <div>
            <span className="home-entry-kicker">SkyMind 低空协同运行平台</span>
            <strong id="home-entry-title">请选择要进入的功能</strong>
          </div>
          <button
            className="home-entry-close"
            type="button"
            aria-label="关闭首页入口"
            title="关闭"
            onClick={onClose}
          >
            <X size={15} />
          </button>
        </div>

        <div className="home-entry-grid">
          <button className="home-entry-card" type="button" onClick={onEnterMap}>
            <Map size={18} />
            <strong>进入指挥地图</strong>
            <small>回到全城视角，查看常态化航线与实时机队位置</small>
          </button>
          <button className="home-entry-card" type="button" onClick={onOpenTasks}>
            <ListChecks size={18} />
            <strong>查看任务进度</strong>
            <small>当前 {missionCount} 项任务，可展开查看执行与排队情况</small>
          </button>
          <button className="home-entry-card" type="button" onClick={onOpenDevices}>
            <RadioTower size={18} />
            <strong>连接设备状态</strong>
            <small>{connectionLabel} · {connectionDetail}</small>
          </button>
        </div>

        <div className="home-entry-footer">
          <span><strong>{aircraftCount}</strong> 架飞行器在空</span>
          <button type="button" onClick={onEnterMap}>直接进入地图</button>
        </div>
      </div>
    </div>
  )
}
