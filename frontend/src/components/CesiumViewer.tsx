import { useCallback, useEffect, useImperativeHandle, useRef, type Ref } from 'react'
import * as Cesium from 'cesium'
import { telemetryStore } from '../services/telemetryStore'
import type {
  AirspaceConflict,
  AirGroundHandshake,
  AvoidancePlan,
  Mission,
  Obstacle,
  Sector,
  WindHazard,
  UavTelemetry,
  UgvTelemetry,
} from '../types'

const INITIAL_UAVS = [
  { id: 'UAV-001', name: '南山海岸巡查', lon: 113.928, lat: 22.528, alt: 160, color: '#48d9e8' },
  { id: 'UAV-002', name: '福田楼宇投递', lon: 114.051, lat: 22.538, alt: 150, color: '#5ce0aa' },
  { id: 'UAV-003', name: '盐田港口物流', lon: 114.248, lat: 22.578, alt: 180, color: '#f5b84b' },
  { id: 'UAV-004', name: '跨区重载运输', lon: 114.03, lat: 22.544, alt: 320, color: '#fb7185' },
]
const METERS_PER_DEGREE_LON = 102600.0
const METERS_PER_DEGREE_LAT = 111000.0

const TIANDITU_SUBDOMAINS = ['0', '1', '2', '3', '4', '5', '6', '7']

/** 全城初始视角：首屏与“回到全城”共用同一组参数，保证镜头复位一致。 */
const CITY_VIEW = {
  lon: 114.1,
  lat: 22.55,
  alt: 45000,
  headingDeg: 8,
  pitchDeg: -55,
} as const

/**
 * 底图地名语言说明：
 *
 * - OpenStreetMap 标准栅格瓦片（tile.openstreetmap.org）没有官方的语言/区域参数，瓦片在服务端预渲染，
 *   文字固定使用 OSM 要素的 `name` 标签。经实测（深圳及珠三角城市级到街道级瓦片抽查），中国大陆地物的
 *   `name` 标签本身即为简体中文，因此默认底图在本应用的实际运营区域已经是中文地名；境外或暂无中文名的
 *   地物则保留 OSM 原始本地名称，不做机器翻译。
 * - 若需要对"中文优先"有更强的保障（包括境外地名也转换为中文名，而不仅是境内天然为中文），可切换到
 *   天地图（国家地理信息公共服务平台）矢量底图 + 中文注记图层，两者都是标准 XYZ/WMTS 栅格瓦片，可直接
 *   替换 Cesium 的 UrlTemplateImageryProvider，无需引入矢量瓦片渲染栈，坐标系与 WGS84 一致、无偏移。
 *   启用方式：设置环境变量 VITE_TIANDITU_TOKEN 为天地图开发者密钥（https://console.tianditu.gov.cn/
 *   免费申请，需手机号注册；个人开发者额度充足，超出额度或商业化部署需按其条款升级，并需按要求展示审图号）。
 *   未配置该变量时自动回退到 OpenStreetMap 底图，不影响现有行为。
 */
function createBasemapProviders(tiandituToken?: string) {
  if (tiandituToken) {
    const tileMatrixSetId = 'w'
    const buildUrl = (layer: 'vec' | 'cva') =>
      `https://t{s}.tianditu.gov.cn/${layer}_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0` +
      `&LAYER=${layer}&STYLE=default&TILEMATRIXSET=${tileMatrixSetId}&FORMAT=tiles` +
      `&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk=${tiandituToken}`

    return [
      new Cesium.UrlTemplateImageryProvider({
        url: buildUrl('vec'),
        subdomains: TIANDITU_SUBDOMAINS,
        maximumLevel: 18,
        credit: new Cesium.Credit('天地图 © 国家地理信息公共服务平台', true),
      }),
      new Cesium.UrlTemplateImageryProvider({
        url: buildUrl('cva'),
        subdomains: TIANDITU_SUBDOMAINS,
        maximumLevel: 18,
      }),
    ]
  }

  return [
    new Cesium.OpenStreetMapImageryProvider({
      url: 'https://tile.openstreetmap.org/',
    }),
  ]
}

/** 地图镜头命令：由 App 的地图工具组通过 ref 触发，避免把相机逻辑搬进 App。 */
export interface CesiumViewerHandle {
  /** 回到全城初始视角（并解除无人机跟随）。 */
  resetToCityView: () => void
  /** 把镜头框住当前有遥测数据的机队；返回被框住的飞行器数量，0 表示暂无可定位目标。 */
  focusFleet: () => number
}

interface CesiumViewerProps {
  telemetryData: Record<string, UavTelemetry>
  ugvs: UgvTelemetry[]
  windHazards: WindHazard[]
  handshake?: AirGroundHandshake
  activeMission: Mission | null
  focusUavId: string | null
  sectors: Record<string, Sector>
  activeSectorId: string
  obstacles: Obstacle[]
  avoidancePlan: AvoidancePlan | null
  conflicts: AirspaceConflict[]
  clientMode?: boolean
  /** React 19 支持把 ref 作为普通 prop 传入（无需 forwardRef）。 */
  ref?: Ref<CesiumViewerHandle>
}

export function CesiumViewer({
  telemetryData,
  ugvs,
  windHazards,
  handshake,
  activeMission,
  focusUavId,
  sectors,
  activeSectorId,
  obstacles,
  avoidancePlan,
  conflicts,
  clientMode = false,
  ref,
}: CesiumViewerProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const viewerRef = useRef<Cesium.Viewer | null>(null)
  const positionsRef = useRef(new Map<string, Cesium.SampledPositionProperty>())
  const ugvPositionsRef = useRef(new Map<string, Cesium.SampledPositionProperty>())
  const latestTelemetryRef = useRef(telemetryData)
  const latestClientModeRef = useRef(clientMode)
  const latestUgvTelemetryRef = useRef(ugvs)
  const latestWindHazardsRef = useRef(windHazards)
  const windHazardSignature = windHazards
    .map((hazard) =>
      [
        hazard.id,
        hazard.lon,
        hazard.lat,
        hazard.radius_m,
        hazard.wind_speed_mps,
        hazard.direction_deg,
        hazard.name,
      ].join(':'),
    )
    .join('|')
  const lastPrunedAtRef = useRef(0)
  const vertiportLon = handshake?.vertiport.lon
  const vertiportLat = handshake?.vertiport.lat

  const resetToCityView = useCallback(() => {
    const viewer = viewerRef.current
    if (!viewer || viewer.isDestroyed()) return
    // 先解除跟随，否则 trackedEntity 会在下一帧把相机强行拉回无人机。
    viewer.trackedEntity = undefined
    viewer.camera.flyTo({
      destination: Cesium.Cartesian3.fromDegrees(CITY_VIEW.lon, CITY_VIEW.lat, CITY_VIEW.alt),
      orientation: {
        heading: Cesium.Math.toRadians(CITY_VIEW.headingDeg),
        pitch: Cesium.Math.toRadians(CITY_VIEW.pitchDeg),
        roll: 0,
      },
      duration: 1.6,
    })
  }, [])

  const focusFleet = useCallback(() => {
    const viewer = viewerRef.current
    if (!viewer || viewer.isDestroyed()) return 0

    const aircraft = Object.values(latestTelemetryRef.current).filter(
      (item) =>
        Number.isFinite(item.lon) && Number.isFinite(item.lat) && Number.isFinite(item.alt),
    )
    if (aircraft.length === 0) return 0

    viewer.trackedEntity = undefined
    const sphere = Cesium.BoundingSphere.fromPoints(
      aircraft.map((item) => Cesium.Cartesian3.fromDegrees(item.lon, item.lat, item.alt)),
    )
    viewer.camera.flyToBoundingSphere(sphere, {
      offset: new Cesium.HeadingPitchRange(
        Cesium.Math.toRadians(CITY_VIEW.headingDeg),
        Cesium.Math.toRadians(-45),
        Math.max(sphere.radius * 3, 2600),
      ),
      duration: 1.6,
    })
    viewer.scene.requestRender()
    return aircraft.length
  }, [])

  useImperativeHandle(ref, () => ({ resetToCityView, focusFleet }), [resetToCityView, focusFleet])

  useEffect(() => {
    if (!containerRef.current) return

    const viewer = new Cesium.Viewer(containerRef.current, {
      animation: false,
      baseLayer: false,
      baseLayerPicker: false,
      fullscreenButton: false,
      geocoder: false,
      homeButton: false,
      infoBox: false,
      sceneModePicker: false,
      selectionIndicator: false,
      timeline: false,
      navigationHelpButton: false,
      scene3DOnly: true,
    })

    viewerRef.current = viewer
    const positions = positionsRef.current
    positions.clear()
    ugvPositionsRef.current.clear()

    const attributionButton = viewer.container.querySelector<HTMLButtonElement>(
      '.cesium-credit-expand-link',
    )
    if (attributionButton) {
      attributionButton.textContent = '地图数据来源'
      attributionButton.setAttribute('aria-label', '地图数据来源')
      attributionButton.setAttribute('title', '地图数据来源')
    }

    const baseMapLayers = createBasemapProviders(import.meta.env.VITE_TIANDITU_TOKEN).map(
      (provider) => viewer.imageryLayers.addImageryProvider(provider),
    )
    baseMapLayers.forEach((layer) => {
      layer.brightness = 0.5
      layer.saturation = 0.7
      layer.contrast = 1.1
    })
    viewer.scene.globe.enableLighting = true
    viewer.scene.globe.baseColor = Cesium.Color.fromCssColorString('#101923')
    viewer.scene.backgroundColor = Cesium.Color.fromCssColorString('#090f17')
    viewer.scene.fog.enabled = true
    viewer.scene.screenSpaceCameraController.minimumZoomDistance = 150
    viewer.scene.screenSpaceCameraController.maximumZoomDistance = 5000000

    viewer.camera.setView({
      destination: Cesium.Cartesian3.fromDegrees(CITY_VIEW.lon, CITY_VIEW.lat, CITY_VIEW.alt),
      orientation: {
        heading: Cesium.Math.toRadians(CITY_VIEW.headingDeg),
        pitch: Cesium.Math.toRadians(CITY_VIEW.pitchDeg),
        roll: 0,
      },
    })

    const initialTime = Cesium.JulianDate.now()
    INITIAL_UAVS.forEach((uav) => {
      const color = Cesium.Color.fromCssColorString(uav.color)
      const position = new Cesium.SampledPositionProperty()
      position.backwardExtrapolationType = Cesium.ExtrapolationType.HOLD
      position.forwardExtrapolationType = Cesium.ExtrapolationType.HOLD
      position.setInterpolationOptions({
        interpolationAlgorithm: Cesium.LinearApproximation,
        interpolationDegree: 1,
      })
      position.addSample(
        initialTime,
        Cesium.Cartesian3.fromDegrees(uav.lon, uav.lat, uav.alt),
      )
      positions.set(uav.id, position)

      viewer.entities.add({
        id: uav.id,
        name: uav.name,
        position,
        orientation: new Cesium.CallbackProperty((time) => {
          const current = latestTelemetryRef.current[uav.id]
          const currentPosition = position.getValue(time)
          if (!current || !currentPosition) return undefined

          return Cesium.Transforms.headingPitchRollQuaternion(
            currentPosition,
            new Cesium.HeadingPitchRoll(
              Cesium.Math.toRadians(current.attitude?.yaw ?? current.heading),
              Cesium.Math.toRadians(current.attitude?.pitch ?? 0),
              Cesium.Math.toRadians(current.attitude?.roll ?? 0),
            ),
          )
        }, false),
        box: {
          dimensions: new Cesium.Cartesian3(12, 8, 2),
          material: color.withAlpha(0.72),
          outline: true,
          outlineColor: Cesium.Color.WHITE.withAlpha(0.8),
        },
        point: {
          pixelSize: 9,
          color,
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: 2,
          heightReference: Cesium.HeightReference.NONE,
        },
        label: {
          text: new Cesium.CallbackProperty(() => {
            if (latestClientModeRef.current) return uav.name
            const current = latestTelemetryRef.current[uav.id]
            return current
              ? `${current.id} · ${current.battery.toFixed(0)}%`
              : uav.id
          }, false),
          font: '11px "SFMono-Regular", Consolas, monospace',
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          fillColor: Cesium.Color.WHITE,
          outlineColor: Cesium.Color.fromCssColorString('#09121b'),
          outlineWidth: 4,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -13),
          distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, 12000),
        },
        path: {
          resolution: 1,
          material: new Cesium.PolylineGlowMaterialProperty({
            glowPower: 0.1,
            color: color.withAlpha(0.7),
          }),
          width: 3,
          leadTime: 0,
          trailTime: 45,
        },
      })
    })

    return () => {
      positions.clear()
      if (viewerRef.current === viewer) viewerRef.current = null
      if (!viewer.isDestroyed()) viewer.destroy()
    }
  }, [])

  useEffect(() => {
    latestClientModeRef.current = clientMode
  }, [clientMode])

  useEffect(() => {
    const viewer = viewerRef.current
    const vertiport = handshake?.vertiport
    if (!viewer || !vertiport) return

    if (!viewer.entities.getById('VERTIPORT_PAD')) {
      viewer.entities.add({
        id: 'VERTIPORT_PAD',
        name: `${vertiport.name} 起降接驳机坪`,
        position: Cesium.Cartesian3.fromDegrees(vertiport.lon, vertiport.lat, 1),
        ellipse: {
          semiMinorAxis: vertiport.radius_m,
          semiMajorAxis: vertiport.radius_m,
          height: 1,
          material: Cesium.Color.fromCssColorString('#10b981').withAlpha(0.2),
          outline: true,
          outlineColor: Cesium.Color.fromCssColorString('#49e3a0'),
          outlineWidth: 3,
        },
        label: {
          text: `VERTIPORT DOCK\n${vertiport.name}`,
          font: '11px "SFMono-Regular", Consolas, monospace',
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          fillColor: Cesium.Color.fromCssColorString('#79edb6'),
          outlineColor: Cesium.Color.fromCssColorString('#07120d'),
          outlineWidth: 3,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -8),
        },
      })
    }
    if (!viewer.entities.getById('VERTIPORT_BEACON')) {
      viewer.entities.add({
        id: 'VERTIPORT_BEACON',
        name: 'Vertiport 精准对准信标',
        position: Cesium.Cartesian3.fromDegrees(vertiport.lon, vertiport.lat, 3),
        point: {
          pixelSize: 10,
          color: Cesium.Color.fromCssColorString('#55f0a8'),
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: 2,
        },
        label: {
          text: '对准信标',
          font: '10px "SFMono-Regular", Consolas, monospace',
          fillColor: Cesium.Color.fromCssColorString('#9df8c8'),
          outlineColor: Cesium.Color.fromCssColorString('#07120d'),
          outlineWidth: 3,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          verticalOrigin: Cesium.VerticalOrigin.TOP,
          pixelOffset: new Cesium.Cartesian2(0, 9),
        },
      })
    }
    viewer.scene.requestRender()
  }, [handshake?.vertiport])

  useEffect(() => {
    const viewer = viewerRef.current
    const state = handshake?.mission_state
    if (
      !viewer ||
      vertiportLon === undefined ||
      vertiportLat === undefined ||
      !state ||
      !['APPROACHING', 'TRANSFERRING', 'DELIVERING'].includes(state)
    ) {
      return
    }

    viewer.trackedEntity = undefined
    viewer.camera.flyTo({
      destination: Cesium.Cartesian3.fromDegrees(
        vertiportLon,
        vertiportLat,
        state === 'TRANSFERRING' ? 900 : 2500,
      ),
      orientation: {
        heading: 0,
        pitch: Cesium.Math.toRadians(-48),
        roll: 0,
      },
      duration: 1.4,
    })
    return () => {
      if (!viewer.isDestroyed()) viewer.camera.cancelFlight()
    }
  }, [
    handshake?.mission_state,
    vertiportLon,
    vertiportLat,
  ])

  // 高频直连：地面无人车位置与状态同样改由遥测总线直接驱动，避免跟随 UI 节流掉帧。
  useEffect(() => {
    const unsubscribe = telemetryStore.subscribeDirect((snapshot) => {
      latestUgvTelemetryRef.current = snapshot.ugvs
      latestWindHazardsRef.current = snapshot.windHazards

      const viewer = viewerRef.current
      if (!viewer) return

      for (const ugv of snapshot.ugvs) {
        const position = Cesium.Cartesian3.fromDegrees(ugv.lon, ugv.lat, 1.5)
        const sampleTime = Cesium.JulianDate.fromDate(new Date(ugv.timestamp * 1000))
        let entity = viewer.entities.getById(ugv.id)

        if (!entity) {
          const positionProperty = new Cesium.SampledPositionProperty()
          positionProperty.backwardExtrapolationType = Cesium.ExtrapolationType.HOLD
          positionProperty.forwardExtrapolationType = Cesium.ExtrapolationType.EXTRAPOLATE
          positionProperty.setInterpolationOptions({
            interpolationAlgorithm: Cesium.LinearApproximation,
            interpolationDegree: 1,
          })
          positionProperty.addSample(sampleTime, position)
          ugvPositionsRef.current.set(ugv.id, positionProperty)

          entity = viewer.entities.add({
            id: ugv.id,
            name: `地面配送机器人 ${ugv.id}`,
            position: positionProperty,
            point: {
              pixelSize: 11,
              color: Cesium.Color.ORANGE,
              outlineColor: Cesium.Color.WHITE,
              outlineWidth: 2,
              heightReference: Cesium.HeightReference.NONE,
            },
            label: {
              text: new Cesium.CallbackProperty(() => {
                const current = latestUgvTelemetryRef.current.find(
                  (item) => item.id === ugv.id,
                )
                if (!current) return ugv.id
                return `${current.id} · ${current.status}\n${current.has_cargo ? '货箱已装载' : '空载'} · ${current.battery.toFixed(0)}%`
              }, false),
              font: '10px "SFMono-Regular", Consolas, monospace',
              style: Cesium.LabelStyle.FILL_AND_OUTLINE,
              fillColor: Cesium.Color.ORANGE,
              outlineColor: Cesium.Color.fromCssColorString('#10100c'),
              outlineWidth: 3,
              verticalOrigin: Cesium.VerticalOrigin.TOP,
              pixelOffset: new Cesium.Cartesian2(0, 10),
            },
          })
        } else {
          ugvPositionsRef.current.get(ugv.id)?.addSample(sampleTime, position)
        }
      }
      viewer.scene.requestRender()
    })

    return unsubscribe
  }, [])

  useEffect(() => {
    const viewer = viewerRef.current
    if (!viewer) return

    const beamId = 'AIR_GROUND_TRANSFER_BEAM'
    const existingBeam = viewer.entities.getById(beamId)
    if (existingBeam) viewer.entities.remove(existingBeam)

    if (
      handshake?.mission_state === 'TRANSFERRING' &&
      handshake.active_uav &&
      handshake.active_ugv
    ) {
      const uav = telemetryData[handshake.active_uav]
      const ugv = ugvs.find((item) => item.id === handshake.active_ugv)
      if (uav && ugv) {
        viewer.entities.add({
          id: beamId,
          name: '货箱空地对准转运光束',
          polyline: {
            positions: [
              Cesium.Cartesian3.fromDegrees(uav.lon, uav.lat, uav.alt),
              Cesium.Cartesian3.fromDegrees(ugv.lon, ugv.lat, 1.5),
            ],
            width: 5,
            material: new Cesium.PolylineGlowMaterialProperty({
              glowPower: 0.35,
              color: Cesium.Color.fromCssColorString('#10e89a'),
            }),
          },
        })
      }
    }
    viewer.scene.requestRender()
  }, [handshake, telemetryData, ugvs])

  useEffect(() => {
    const viewer = viewerRef.current
    if (!viewer) return

    for (const entity of [...viewer.entities.values]) {
      if (
        typeof entity.id === 'string' &&
        (entity.id.startsWith('AIRSPACE_ZONE_') ||
          entity.id.startsWith('AIRSPACE_FOOTPRINT_') ||
          entity.id.startsWith('AIRSPACE_BEACON_'))
      ) {
        viewer.entities.remove(entity)
      }
    }

    for (const sector of Object.values(sectors)) {
      const color = Cesium.Color.fromCssColorString(sector.color)
      const isActive = activeSectorId === sector.id
      const cylinderHeight = 1800
      const centerHeight = cylinderHeight / 2
      const centerPosition = Cesium.Cartesian3.fromDegrees(
        sector.center.lon,
        sector.center.lat,
        centerHeight,
      )

      viewer.entities.add({
        id: `AIRSPACE_ZONE_${sector.id}`,
        name: `${sector.name} 电子围栏`,
        position: centerPosition,
        cylinder: {
          length: cylinderHeight,
          topRadius: sector.radius,
          bottomRadius: sector.radius,
          material: color.withAlpha(isActive ? 0.2 : 0.08),
          outline: true,
          outlineColor: color.withAlpha(isActive ? 0.95 : 0.58),
          numberOfVerticalLines: 32,
          slices: 64,
        },
      })
      viewer.entities.add({
        id: `AIRSPACE_FOOTPRINT_${sector.id}`,
        name: `${sector.name} 地面电子围栏`,
        position: Cesium.Cartesian3.fromDegrees(
          sector.center.lon,
          sector.center.lat,
          20,
        ),
        ellipse: {
          semiMajorAxis: sector.radius,
          semiMinorAxis: sector.radius,
          height: 20,
          material: color.withAlpha(isActive ? 0.1 : 0.035),
          outline: true,
          outlineColor: color.withAlpha(isActive ? 0.9 : 0.55),
        },
      })
      viewer.entities.add({
        id: `AIRSPACE_BEACON_${sector.id}`,
        name: `${sector.name} 基站信标`,
        position: Cesium.Cartesian3.fromDegrees(
          sector.center.lon,
          sector.center.lat,
          120,
        ),
        point: {
          pixelSize: isActive ? 12 : 9,
          color,
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: 2,
          heightReference: Cesium.HeightReference.NONE,
        },
        label: {
          text: `${sector.name}\n半径 ${(sector.radius / 1000).toFixed(1)} 公里`,
          font: '11px "SFMono-Regular", Consolas, monospace',
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          fillColor: color,
          outlineColor: Cesium.Color.fromCssColorString('#09121b'),
          outlineWidth: 4,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -12),
          distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, 80000),
        },
      })
    }

    viewer.scene.requestRender()
  }, [activeSectorId, sectors])

  useEffect(() => {
    const viewer = viewerRef.current
    if (!viewer) return

    for (const entity of [...viewer.entities.values]) {
      if (typeof entity.id === 'string' && entity.id.startsWith('NO_FLY_ZONE_')) {
        viewer.entities.remove(entity)
      }
    }

    for (const obstacle of obstacles) {
      const height = obstacle.max_alt - obstacle.min_alt
      const red = Cesium.Color.fromCssColorString('#ff5263')
      viewer.entities.add({
        id: `NO_FLY_ZONE_${obstacle.id}`,
        name: obstacle.name,
        position: Cesium.Cartesian3.fromDegrees(
          obstacle.lon,
          obstacle.lat,
          obstacle.min_alt + height / 2,
        ),
        cylinder: {
          length: height,
          topRadius: obstacle.radius,
          bottomRadius: obstacle.radius,
          material: red.withAlpha(0.2),
          outline: true,
          outlineColor: red.withAlpha(0.95),
          numberOfVerticalLines: 24,
          slices: 64,
        },
      })
      viewer.entities.add({
        id: `NO_FLY_ZONE_LABEL_${obstacle.id}`,
        name: `${obstacle.name} 高度上限`,
        position: Cesium.Cartesian3.fromDegrees(
          obstacle.lon,
          obstacle.lat,
          obstacle.max_alt + 10,
        ),
        label: {
          text: `禁飞区 · ${obstacle.name}\n半径 ${obstacle.radius} 米 · 高度 ${obstacle.min_alt}–${obstacle.max_alt} 米`,
          font: '11px "SFMono-Regular", Consolas, monospace',
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          fillColor: red,
          outlineColor: Cesium.Color.fromCssColorString('#19090d'),
          outlineWidth: 4,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -8),
          distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, 80000),
        },
      })
    }

    viewer.scene.requestRender()
  }, [obstacles])

  useEffect(() => {
    const viewer = viewerRef.current
    if (!viewer) return

    for (const entity of [...viewer.entities.values]) {
      if (
        typeof entity.id === 'string' &&
        (entity.id.startsWith('WIND_HAZARD_') ||
          entity.id.startsWith('WIND_DIRECTION_'))
      ) {
        viewer.entities.remove(entity)
      }
    }

    for (const hazard of latestWindHazardsRef.current) {
      const severe = hazard.wind_speed_mps > 14.0
      const color = Cesium.Color.fromCssColorString(severe ? '#a855f7' : '#48d9e8')
      const height = 600
      viewer.entities.add({
        id: `WIND_HAZARD_${hazard.id}`,
        name: `${hazard.name} · ${hazard.wind_speed_mps.toFixed(1)} 米/秒`,
        position: Cesium.Cartesian3.fromDegrees(
          hazard.lon,
          hazard.lat,
          height / 2,
        ),
        cylinder: {
          length: height,
          topRadius: hazard.radius_m,
          bottomRadius: hazard.radius_m,
          material: color.withAlpha(severe ? 0.18 : 0.1),
          outline: true,
          outlineColor: color.withAlpha(0.9),
          numberOfVerticalLines: 32,
          slices: 64,
        },
        label: {
          text: `微气象风场 · ${hazard.name}\n${hazard.wind_speed_mps.toFixed(1)} m/s · 来向 ${hazard.direction_deg.toFixed(0)}°`,
          font: '11px "SFMono-Regular", Consolas, monospace',
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          fillColor: color,
          outlineColor: Cesium.Color.fromCssColorString('#09121b'),
          outlineWidth: 4,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -12),
          distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, 80000),
        },
      })

      const downwindBearing = Cesium.Math.toRadians(hazard.direction_deg + 180)
      const arrowLength = Math.min(800, hazard.radius_m * 0.65)
      const endLon =
        hazard.lon +
        (Math.sin(downwindBearing) * arrowLength) /
          (METERS_PER_DEGREE_LON * Math.cos(Cesium.Math.toRadians(hazard.lat)))
      const endLat =
        hazard.lat +
        (Math.cos(downwindBearing) * arrowLength) / METERS_PER_DEGREE_LAT
      viewer.entities.add({
        id: `WIND_DIRECTION_${hazard.id}`,
        name: `${hazard.name} 下风向`,
        polyline: {
          positions: [
            Cesium.Cartesian3.fromDegrees(hazard.lon, hazard.lat, height + 30),
            Cesium.Cartesian3.fromDegrees(endLon, endLat, height + 30),
          ],
          width: 5,
          arcType: Cesium.ArcType.NONE,
          material: new Cesium.PolylineArrowMaterialProperty(color),
        },
      })
    }

    viewer.scene.requestRender()
  }, [windHazardSignature])

  useEffect(() => {
    const viewer = viewerRef.current
    if (!viewer) return

    for (const entity of [...viewer.entities.values]) {
      if (
        typeof entity.id === 'string' &&
        (entity.id.startsWith('CONFLICT_LINK_') ||
          entity.id.startsWith('CONFLICT_ENVELOPE_'))
      ) {
        viewer.entities.remove(entity)
      }
    }

    const protectedUavs = new Set<string>()
    conflicts.forEach((conflict, index) => {
      const uavA = telemetryData[conflict.uav_a]
      const uavB = telemetryData[conflict.uav_b]
      if (!uavA || !uavB) return

      const isCritical = conflict.severity === 'RA_CRITICAL'
      const color = Cesium.Color.fromCssColorString(isCritical ? '#ff5263' : '#ffc857')
      const positionA = Cesium.Cartesian3.fromDegrees(uavA.lon, uavA.lat, uavA.alt)
      const positionB = Cesium.Cartesian3.fromDegrees(uavB.lon, uavB.lat, uavB.alt)
      viewer.entities.add({
        id: `CONFLICT_LINK_${index}`,
        name: `${conflict.severity === 'RA_CRITICAL' ? 'RA 紧急冲突' : 'TA 交通警告'} · ${uavA.id} / ${uavB.id}`,
        polyline: {
          positions: [positionA, positionB],
          width: isCritical ? 5 : 3,
          material: new Cesium.PolylineGlowMaterialProperty({
            glowPower: isCritical ? 0.28 : 0.16,
            color,
          }),
        },
        label: {
          text: `${isCritical ? 'RA 紧急' : 'TA 警告'} · 最近 ${conflict.dist_3d.toFixed(0)} 米 · CPA ${conflict.tcpa_seconds.toFixed(1)} 秒`,
          font: '11px "SFMono-Regular", Consolas, monospace',
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          fillColor: color,
          outlineColor: Cesium.Color.fromCssColorString('#09121b'),
          outlineWidth: 4,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -8),
        },
      })

      for (const uav of [uavA, uavB]) {
        if (protectedUavs.has(uav.id)) continue
        protectedUavs.add(uav.id)
        viewer.entities.add({
          id: `CONFLICT_ENVELOPE_${uav.id}`,
          name: `${uav.id} 120 米保护包络`,
          position: Cesium.Cartesian3.fromDegrees(uav.lon, uav.lat, uav.alt),
          ellipsoid: {
            radii: new Cesium.Cartesian3(120, 120, 120),
            material: color.withAlpha(0.13),
            outline: true,
            outlineColor: color.withAlpha(0.65),
          },
        })
      }
    })

    viewer.scene.requestRender()
  }, [conflicts, telemetryData])

  useEffect(() => {
    const viewer = viewerRef.current
    if (!viewer || focusUavId) return

    if (activeSectorId === 'ALL') {
      viewer.camera.flyTo({
        destination: Cesium.Cartesian3.fromDegrees(CITY_VIEW.lon, CITY_VIEW.lat, CITY_VIEW.alt),
        orientation: {
          heading: Cesium.Math.toRadians(CITY_VIEW.headingDeg),
          pitch: Cesium.Math.toRadians(CITY_VIEW.pitchDeg),
          roll: 0,
        },
        duration: 1.8,
      })
      return
    }

    const sector = sectors[activeSectorId]
    if (!sector) return

    viewer.camera.flyTo({
      destination: Cesium.Cartesian3.fromDegrees(
        sector.center.lon,
        sector.center.lat - 0.018,
        Math.max(sector.center.alt, sector.radius * 1.7),
      ),
      orientation: {
        heading: Cesium.Math.toRadians(0),
        pitch: Cesium.Math.toRadians(-48),
        roll: 0,
      },
      duration: 1.8,
    })
  }, [activeSectorId, focusUavId, sectors])

  // 高频直连：订阅遥测总线的原始帧（不经 UI 节流），保证无人机轨迹与姿态
  // 按后端实际推送频率平滑更新，不随 React HUD 刷新节奏掉帧。
  useEffect(() => {
    let previousMode = telemetryStore.getPlaybackState().mode
    let previousPosition = telemetryStore.getPlaybackState().position
    const unsubscribePlayback = telemetryStore.subscribePlayback((state) => {
      const jumped = state.mode === 'replay' && Math.abs(state.position - previousPosition) > 1
      if (state.mode !== previousMode || jumped) {
        const interval = new Cesium.TimeInterval({
          start: Cesium.JulianDate.fromDate(new Date(0)),
          stop: Cesium.JulianDate.fromDate(new Date('2100-01-01')),
        })
        positionsRef.current.forEach((position) => position.removeSamples(interval))
        ugvPositionsRef.current.forEach((position) => position.removeSamples(interval))
      }
      previousMode = state.mode
      previousPosition = state.position
    })
    const unsubscribe = telemetryStore.subscribeDirect((snapshot) => {
      latestTelemetryRef.current = snapshot.telemetry
      const viewer = viewerRef.current
      if (!viewer) return

      for (const telemetry of Object.values(snapshot.telemetry)) {
        const position = positionsRef.current.get(telemetry.id)
        if (!position) {
          console.error(`收到未注册无人机的遥测数据：${telemetry.id}`)
          continue
        }

        position.addSample(
          Cesium.JulianDate.fromDate(new Date(telemetry.timestamp * 1000)),
          Cesium.Cartesian3.fromDegrees(telemetry.lon, telemetry.lat, telemetry.alt),
        )
      }

      const now = performance.now()
      if (now - lastPrunedAtRef.current >= 10000) {
        const cutoff = Cesium.JulianDate.addSeconds(
          Cesium.JulianDate.now(),
          -60,
          new Cesium.JulianDate(),
        )
        const expiredSamples = new Cesium.TimeInterval({
          start: Cesium.JulianDate.fromDate(new Date(0)),
          stop: cutoff,
          isStopIncluded: true,
        })
        positionsRef.current.forEach((position) => position.removeSamples(expiredSamples))
        lastPrunedAtRef.current = now
      }

      viewer.scene.requestRender()
    })

    return () => { unsubscribe(); unsubscribePlayback() }
  }, [])

  useEffect(() => {
    const viewer = viewerRef.current
    if (!viewer || !focusUavId) return

    const target = viewer.entities.getById(focusUavId)
    if (!target) return

    let cancelled = false
    viewer.trackedEntity = undefined
    void viewer.flyTo(target, {
      offset: new Cesium.HeadingPitchRange(
        Cesium.Math.toRadians(0),
        Cesium.Math.toRadians(-35),
        380,
      ),
      duration: 1.8,
    }).then((completed) => {
      if (completed && !cancelled && viewerRef.current === viewer) {
        viewer.trackedEntity = target
      }
    }).catch((error: unknown) => {
      if (!cancelled) console.error('无法切换到无人机跟随视角', error)
    })

    return () => {
      cancelled = true
      if (!viewer.isDestroyed() && viewer.trackedEntity?.id === focusUavId) {
        viewer.trackedEntity = undefined
      }
    }
  }, [focusUavId])

  useEffect(() => {
    const viewer = viewerRef.current
    if (!viewer) return

    for (const entity of [...viewer.entities.values]) {
      if (
        typeof entity.id === 'string' &&
        (entity.id === 'ACTIVE_MISSION_ROUTE' ||
          entity.id.startsWith('MISSION_WAYPOINT_') ||
          entity.id.startsWith('AVOIDANCE_'))
      ) {
        viewer.entities.remove(entity)
      }
    }

    if (!activeMission || activeMission.waypoints.length === 0) return

    const currentAvoidance = avoidancePlan?.uav_id === activeMission.assigned_uav
      ? avoidancePlan
      : null
    const route = currentAvoidance?.original_waypoints ?? activeMission.waypoints
    const routePositions = route.map((waypoint) =>
      Cesium.Cartesian3.fromDegrees(waypoint.lon, waypoint.lat, waypoint.alt),
    )
    viewer.entities.add({
      id: 'ACTIVE_MISSION_ROUTE',
      name: `${activeMission.id} 航线`,
      polyline: {
        positions: routePositions,
        width: 3,
        material: currentAvoidance
          ? Cesium.Color.fromCssColorString('#ff5263').withAlpha(0.95)
          : new Cesium.PolylineDashMaterialProperty({
              color: Cesium.Color.fromCssColorString('#48d9e8').withAlpha(0.9),
              dashLength: 16,
            }),
      },
    })

    if (currentAvoidance) {
      const safePositions = currentAvoidance.planned_waypoints.map((waypoint) =>
        Cesium.Cartesian3.fromDegrees(waypoint.lon, waypoint.lat, waypoint.alt),
      )
      viewer.entities.add({
        id: 'AVOIDANCE_SAFE_ROUTE',
        name: `${activeMission.id} 安全避障航线`,
        polyline: {
          positions: safePositions,
          width: 5,
          material: Cesium.Color.fromCssColorString('#4be39b').withAlpha(0.98),
        },
      })
      currentAvoidance.planned_waypoints.slice(1, -1).forEach((waypoint, index) => {
        viewer.entities.add({
          id: `AVOIDANCE_WAYPOINT_${index}`,
          name: `避障航点 ${index + 1}`,
          position: Cesium.Cartesian3.fromDegrees(
            waypoint.lon,
            waypoint.lat,
            waypoint.alt,
          ),
          point: {
            pixelSize: 7,
            color: Cesium.Color.fromCssColorString('#4be39b'),
            outlineColor: Cesium.Color.WHITE,
            outlineWidth: 1,
          },
        })
      })
    }

    (currentAvoidance ? [] : activeMission.waypoints).forEach((waypoint, index) => {
      viewer.entities.add({
        id: `MISSION_WAYPOINT_${index}`,
        name: `航点 ${index + 1}`,
        position: Cesium.Cartesian3.fromDegrees(
          waypoint.lon,
          waypoint.lat,
          waypoint.alt,
        ),
        point: {
          pixelSize: new Cesium.CallbackProperty(
            () => 6 + 2 * (1 + Math.sin(Date.now() / 300)),
            false,
          ),
          color: Cesium.Color.fromCssColorString('#48d9e8'),
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: 1,
        },
        label: {
          text: `航点 ${index + 1}`,
          font: '10px "SFMono-Regular", Consolas, monospace',
          fillColor: Cesium.Color.fromCssColorString('#48d9e8'),
          outlineColor: Cesium.Color.fromCssColorString('#09121b'),
          outlineWidth: 3,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          verticalOrigin: Cesium.VerticalOrigin.TOP,
          pixelOffset: new Cesium.Cartesian2(0, 8),
        },
      })
    })

    viewer.scene.requestRender()
  }, [activeMission, avoidancePlan])

  return <div className="cesium-container" ref={containerRef} aria-label="深圳低空三维态势地图" />
}
