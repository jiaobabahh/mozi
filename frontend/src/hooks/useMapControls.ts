import { useEffect, useRef, useState } from 'react'
import type { CesiumViewerHandle } from '../components/CesiumViewer'
import { onPlatform } from '../services/platformTransport'

export function useMapControls() {
  const [mapNotice, setMapNotice] = useState<string | null>(null)
  const [isMapFullscreen, setIsMapFullscreen] = useState(false)
  const viewerHandleRef = useRef<CesiumViewerHandle | null>(null)
  const workspaceRef = useRef<HTMLElement>(null)

  // 地图操作提示（定位机队无数据、全屏被拒等）自动消失，避免长期占用画面。
  useEffect(() => {
    if (!mapNotice) return
    const timer = window.setTimeout(() => setMapNotice(null), 6000)
    return () => window.clearTimeout(timer)
  }, [mapNotice])

  useEffect(() => {
    if (onPlatform()) {
      // The command panel stays mounted across SkyMind pages for telemetry.
      // A jump out of the page should not restore an expanded map on return.
      const syncPage = () => {
        if (window.location.hash !== '#overview') {
          setIsMapFullscreen(false)
          setMapNotice(null)
        }
      }
      window.addEventListener('mozi:view', syncPage)
      return () => window.removeEventListener('mozi:view', syncPage)
    }
    const syncFullscreen = () => {
      setIsMapFullscreen(!!workspaceRef.current && document.fullscreenElement === workspaceRef.current)
    }
    document.addEventListener('fullscreenchange', syncFullscreen)
    return () => document.removeEventListener('fullscreenchange', syncFullscreen)
  }, [])

  const handleToggleMapFullscreen = async () => {
    const workspace = workspaceRef.current
    if (!workspace) return
    if (onPlatform()) {
      setIsMapFullscreen(expanded => !expanded)
      return
    }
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
    setMapNotice('已回到中国全局视角')
  }

  const handleFocusFleet = () => {
    const focused = viewerHandleRef.current?.focusFleet() ?? 0
    setMapNotice(
      focused > 0 ? `已定位 ${focused} 架在空飞行器` : '暂无可定位的飞行器，等待遥测数据接入',
    )
  }

  return {
    workspaceRef, viewerHandleRef, mapNotice, setMapNotice, isMapFullscreen,
    handleToggleMapFullscreen, handleResetCityView, handleFocusFleet,
  }
}
