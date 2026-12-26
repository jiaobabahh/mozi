import * as Cesium from 'cesium'
import type { DeliveryCity } from './deliveryCities.ts'

const marker = 'mozi-preview-center'

/** Only show the chosen center. No delivery sites or orders exist yet. */
export function previewCenter(id: string, cities: DeliveryCity[], initial: DeliveryCity | undefined, lon: number, lat: number) {
  if (id === 'custom') {
    return lon >= 73 && lon <= 135 && lat >= 18 && lat <= 54
      ? { id, name: '自定义城市', lon, lat }
      : null
  }
  return cities.find(item => item.id === id) ?? (initial?.id === id ? initial : null)
}

export function focusCenter(viewer: Cesium.Viewer, city: DeliveryCity) {
  viewer.trackedEntity = undefined
  viewer.camera.cancelFlight()
  viewer.camera.setView({
    destination: Cesium.Cartesian3.fromDegrees(city.lon, city.lat, 16000),
    orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 },
  })
  viewer.scene.requestRender()
}

export function showCenter(viewer: Cesium.Viewer, city: DeliveryCity) {
  const position = Cesium.Cartesian3.fromDegrees(city.lon, city.lat, 2)
  const sea = Cesium.Color.fromCssColorString('#60e3c6')
  const point = viewer.entities.add({
    id: marker, position,
    properties: { labelEligible: true, labelPriority: 1 },
    point: {
      color: sea, outlineColor: Cesium.Color.WHITE, outlineWidth: 3, pixelSize: 15,
      disableDepthTestDistance: Infinity,
    },
    label: {
      text: city.name + ' · 场景中心', font: '600 15px Microsoft YaHei, sans-serif',
      fillColor: Cesium.Color.WHITE, showBackground: true,
      backgroundColor: Cesium.Color.fromCssColorString('#0b2436ed'), backgroundPadding: new Cesium.Cartesian2(12,8),
      verticalOrigin: Cesium.VerticalOrigin.BOTTOM, pixelOffset: new Cesium.Cartesian2(0,-24),
      disableDepthTestDistance: Infinity,
    },
  })
  focusCenter(viewer, city)
  return () => { if (!viewer.isDestroyed()) viewer.entities.remove(point) }
}
