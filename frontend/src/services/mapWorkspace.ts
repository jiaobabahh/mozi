import * as Cesium from 'cesium'
import { CHINA_VIEW_BOUNDS } from './deliveryCities.ts'

/** Frame the mainland and coastal cities; this does not clip the globe or data. */
export const chinaCameraView = () => ({
  destination: Cesium.Rectangle.fromDegrees(CHINA_VIEW_BOUNDS[0], Math.max(15, CHINA_VIEW_BOUNDS[1]), CHINA_VIEW_BOUNDS[2], CHINA_VIEW_BOUNDS[3]),
  orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 },
})

export function returnToChina(viewer: Cesium.Viewer, duration = 1) {
  if (viewer.isDestroyed()) return
  viewer.trackedEntity = undefined
  viewer.camera.cancelFlight()
  viewer.camera.flyTo({ ...chinaCameraView(), duration:
    window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : duration })
}

// A loose rectangular browsing envelope leaves room for oblique views. This is
// deliberately not a national border, airspace validation, or globe clipping.
export function constrainChinaPosition(lon: number, lat: number) {
  return { lon: Math.max(65, Math.min(145, lon)), lat: Math.max(-5, Math.min(60, lat)) }
}

export function installChinaCamera(viewer: Cesium.Viewer) {
  const controller = viewer.scene.screenSpaceCameraController
  controller.minimumZoomDistance = 150
  controller.maximumZoomDistance = 20000000
  return viewer.camera.moveEnd.addEventListener(() => {
    // Never fight Cesium's tracked-entity camera or the scene editor's gesture.
    if (viewer.isDestroyed() || viewer.trackedEntity || !controller.enableInputs) return
    const position = viewer.camera.positionCartographic
    const lon = Cesium.Math.toDegrees(position.longitude), lat = Cesium.Math.toDegrees(position.latitude)
    const bounded = constrainChinaPosition(lon, lat)
    if (Math.abs(lon - bounded.lon) < 1e-6 && Math.abs(lat - bounded.lat) < 1e-6) return
    viewer.camera.setView({ destination: Cesium.Cartesian3.fromDegrees(bounded.lon, bounded.lat, position.height),
      orientation: { heading: viewer.camera.heading, pitch: viewer.camera.pitch, roll: viewer.camera.roll } })
    viewer.scene.requestRender()
  })
}

/** Keep navigation and delivery controls available when WebGL cannot start. */
export function createMapViewer(container: HTMLElement, options: ConstructorParameters<typeof Cesium.Viewer>[1]) {
  try {
    container.removeAttribute('data-map-unavailable')
    return new Cesium.Viewer(container, options)
  } catch {
    const notice = container.ownerDocument.createElement('div')
    notice.className = 'map-unavailable'
    notice.setAttribute('role', 'alert')
    const title = container.ownerDocument.createElement('strong')
    title.textContent = '三维地图暂不可用'
    const detail = container.ownerDocument.createElement('p')
    detail.textContent = '请开启浏览器硬件加速后重新加载。城市选择与配送控制仍可使用；离开页面不会暂停已有运行。'
    notice.append(title, detail)
    container.replaceChildren(notice)
    container.setAttribute('data-map-unavailable', 'true')
    return null
  }
}
