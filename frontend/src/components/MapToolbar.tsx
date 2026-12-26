import { useMemo } from 'react'
import { Compass, LocateFixed, Maximize2, Minimize2 } from 'lucide-react'
import { TelemetryReplayControls } from './TelemetryReplayControls'
import { TelemetryStatusDock } from './TelemetryStatusDock'
import type { ConnectionDescriptor } from '../services/connectionStatus'
import type { Px4BridgeStatus, Sector } from '../types'
import { getTelemetryUrl } from '../services/telemetryStore'
import { onPlatform } from '../services/platformTransport'
import type { useMapControls } from '../hooks/useMapControls'

interface Props {
  controls: ReturnType<typeof useMapControls>
  locationLabel: string
  activeSectorId: string
  sectors: Record<string, Sector>
  handleSelectSector: (sectorId: string) => void
  connectionInfo: ConnectionDescriptor
  isReplaying: boolean
  dataStale: boolean
  aircraftCount: number
  groundVehicleCount: number
  px4Status?: Px4BridgeStatus
  isStatusDockOpen: boolean
  onToggleStatus: () => void
  reconnect: () => void
}

export function MapToolbar({
  controls, locationLabel, activeSectorId, sectors, handleSelectSector,
  connectionInfo, isReplaying, dataStale, aircraftCount, groundVehicleCount,
  px4Status, isStatusDockOpen, onToggleStatus, reconnect,
}: Props) {
  const { isMapFullscreen, handleToggleMapFullscreen, handleResetCityView, handleFocusFleet } = controls
  const telemetryUrl = useMemo(() => getTelemetryUrl(), [])
  const integrated = onPlatform()
  const expansionLabel = integrated
    ? (isMapFullscreen ? '收起地图' : '展开地图')
    : (isMapFullscreen ? '退出全屏' : '地图全屏')

  return (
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
          <span className={`live-indicator ${connectionInfo.status}`} />
          {isReplaying ? '回放视图' : dataStale ? '数据过期' : connectionInfo.status === 'connected' ? '地图实时' : '地图离线'}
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
            className={integrated ? 'mz-map-expand' : undefined}
            onClick={handleToggleMapFullscreen}
            aria-pressed={isMapFullscreen}
            title={expansionLabel}
            aria-label={expansionLabel}
          >
            {isMapFullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
            <span>{integrated ? (isMapFullscreen ? '收起' : '展开') : (isMapFullscreen ? '退出全屏' : '全屏')}</span>
          </button>
        </div>
        <TelemetryReplayControls />
        <TelemetryStatusDock
          connection={connectionInfo}
          telemetryUrl={telemetryUrl}
          aircraftCount={aircraftCount}
          groundVehicleCount={groundVehicleCount}
          px4Status={px4Status}
          replaying={isReplaying}
          open={isStatusDockOpen}
          onToggle={onToggleStatus}
          onReconnect={reconnect}
        />
      </div>
    </div>
  )
}
