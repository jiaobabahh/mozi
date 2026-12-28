import { useEffect, useRef, useState } from 'react'
import type { Link, MapTiles } from '../hooks/usePlatformRun'
import type { DeliveryRunSnapshot } from '../services/deliveryRuntime'

interface Layer {
  update: (snapshot: DeliveryRunSnapshot, link: Link | null, selected: string | null, tiles: MapTiles, edge: string | null) => void
  dispose: () => void
}

interface Props {
  snapshot: DeliveryRunSnapshot
  linked: Link | null
  tiles: MapTiles
  selected: string | null
  edge: string | null
  select: (id: string) => void
  fallback: () => void
}

const loader = '/platform-assets/live.js'
const methods = { shortest: '最短航程', nearest: '就近分配', distance_eta: '里程与时效' }

export function PlatformFlightView({ snapshot, linked, tiles, selected, edge, select, fallback }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const [layer, setLayer] = useState<Layer | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    let mounted: Layer | null = null
    // This module belongs to the local dispatch desk. Standalone SkyMind has no dependency on it.
    void import(/* @vite-ignore */ loader).then(({ createLiveScene }) => {
      if (!active || !host.current) return
      mounted = createLiveScene(host.current, select) as Layer
      setLayer(mounted)
    }).catch(() => { if (active) setFailed(true) })
    return () => { active = false; mounted?.dispose() }
  }, [select])

  useEffect(() => {
    layer?.update(snapshot, linked, selected, tiles, edge)
  }, [layer, snapshot, linked, selected, tiles, edge])

  return <div className="platform-field" aria-label={linked ? '联动仿真三维航线' : '城市配送三维航线'}>
    <div className="platform-air" ref={host} />
    {failed ? <button type="button" onClick={fallback}>模型视图不可用，打开地理地图</button>
      : <div className="platform-live-info">
        {snapshot.continuous ? <>
          <span>{snapshot.continuous.city_network ? '城市航网' : snapshot.continuous.coordinated ? '协同调度' : '连续调度'}</span><span>返站 {snapshot.continuous.returned} 次</span>
        </> : snapshot.dispatch_snapshot ? <>
          <span>{linked?.source === 'route' ? '自选通道' : '调度快照'}</span>
          {!snapshot.plan?.optimized.jobs.length && <span>暂无可执行航线</span>}
        </> : <>
          <span>{linked ? methods[linked.method] : snapshot.plan?.city_name}</span>
          {linked && <span>{linked.speed_mps} m/s</span>}
          {linked && <span>时限 {linked.deadline_minutes} 分</span>}
        </>}
        {!!snapshot.plan?.obstacles.length && <span className="platform-obstacles">模拟障碍</span>}
        <span>仿真 {(snapshot.time / 60).toFixed(1)} 分</span>
      </div>}
  </div>
}
