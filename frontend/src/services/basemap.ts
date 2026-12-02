import * as Cesium from 'cesium'
import { installChinaCamera } from './mapWorkspace.ts'
const TIANDITU_SUBDOMAINS = ['0', '1', '2', '3', '4', '5', '6', '7']
// 同一次页面访问中，不在不同地图间重复请求已经失败的 Key。
const unavailableTiandituTokens = new Set<string>()
/**
 * 底图地名语言说明：
 *
 * - OpenStreetMap 标准栅格瓦片（tile.openstreetmap.org）没有官方的语言/区域参数，瓦片在服务端预渲染，
 *   文字由瓦片服务决定，可能混用中文、英文和本地名称，无法在客户端直接替换。
 * - 若需要对"中文优先"有更强的保障（包括境外地名也转换为中文名，而不仅是境内天然为中文），可切换到
 *   天地图（国家地理信息公共服务平台）矢量底图 + 中文注记图层，两者都是标准 XYZ/WMTS 栅格瓦片，可直接
 *   替换 Cesium 的 UrlTemplateImageryProvider，无需引入矢量瓦片渲染栈，坐标系与 WGS84 一致、无偏移。
 *   启用方式：设置环境变量 VITE_TIANDITU_TOKEN 为天地图开发者密钥（https://console.tianditu.gov.cn/
 *   申请并按服务商要求配置与使用）。
 *   未配置该变量时使用 OpenStreetMap；configureMap 也会处理在线底图加载失败。
 */
export function createBasemapProviders(tiandituToken?: string) {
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
      credit: new Cesium.Credit(
        '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap 贡献者</a>',
      ),
    }),
  ]
}

/** 在线瓦片不可用时仍保留本地地图，避免出现没有地表信息的空白地球。 */
function installBasemap(viewer: Cesium.Viewer, tiandituToken?: string) {
  const collection = viewer.imageryLayers
  const offline = collection.addImageryProvider(new Cesium.UrlTemplateImageryProvider({
    url: `${Cesium.buildModuleUrl('Assets/Textures/NaturalEarthII')}/{z}/{x}/{reverseY}.jpg`,
    tilingScheme: new Cesium.GeographicTilingScheme(),
    maximumLevel: 2,
    credit: new Cesium.Credit('Natural Earth'),
  }))

  const status = viewer.container.ownerDocument.createElement('div')
  status.className = 'map-basemap-status'
  status.setAttribute('role', 'status')
  status.hidden = true
  viewer.container.appendChild(status)

  let mode: 'tianditu' | 'openstreetmap' | 'offline' = tiandituToken && !unavailableTiandituTokens.has(tiandituToken)
    ? 'tianditu' : 'openstreetmap'
  let activeLayers: Cesium.ImageryLayer[] = []
  let removeListeners: (() => void)[] = []
  let failures = 0
  let switchPending = false
  let disposed = false
  let loading = true
  let offlineFailed = false
  let loadTimer: ReturnType<typeof setTimeout> | undefined

  const style = (layer: Cesium.ImageryLayer) => {
    layer.brightness = 0.62
    layer.contrast = 1.1
    layer.gamma = 1
    layer.saturation = 0.5
  }
  style(offline)

  const clearOnline = () => {
    removeListeners.forEach(remove => remove())
    removeListeners = []
    for (const layer of activeLayers) collection.remove(layer, true)
    activeLayers = []
  }

  const showStatus = () => {
    status.setAttribute('data-state', mode === 'offline' ? 'offline' : loading ? 'loading' : 'backup')
    status.hidden = !loading && (mode === 'tianditu' || (mode === 'openstreetmap' && !tiandituToken))
    status.textContent = mode === 'offline'
      ? offlineFailed ? '基础地图资源加载失败，请检查网络或本地地图资源。机队与航线仍可显示。'
        : '在线底图不可用，已使用本地基础地图 · 暂无街道细节，机队与航线仍可显示'
      : loading ? '正在加载地图图层，机队与航线不受影响…' : '在线底图不可用，已切换备用地图 · OpenStreetMap'
    viewer.container.setAttribute('data-basemap', mode)
  }

  const switchMap = () => {
    if (disposed || switchPending || mode === 'offline') return
    switchPending = true
    queueMicrotask(() => {
      if (disposed || viewer.isDestroyed()) return
      clearOnline()
      if (mode === 'tianditu') {
        if (tiandituToken) unavailableTiandituTokens.add(tiandituToken)
        mode = 'openstreetmap'
        failures = 0
        switchPending = false
        try { addOnline() } catch { switchMap() }
      } else {
        mode = 'offline'
      }
      loading = false
      showStatus()
      viewer.scene.requestRender()
    })
  }

  const addOnline = () => {
    clearTimeout(loadTimer)
    // A stalled request may never emit errorEvent. Limit each online attempt.
    loadTimer = setTimeout(() => {
      if (!disposed && !viewer.isDestroyed() && !viewer.scene.globe.tilesLoaded) switchMap()
    }, 20000)
    const providers = createBasemapProviders(mode === 'tianditu' ? tiandituToken : undefined)
    for (const provider of providers) {
      removeListeners.push(provider.errorEvent.addEventListener((error: Cesium.TileProviderError) => {
        error.retry = false
        if (++failures >= 3) switchMap()
      }))
      const layer = collection.addImageryProvider(provider)
      style(layer)
      activeLayers.push(layer)
    }
  }

  try { addOnline() } catch { switchMap() }
  showStatus()
  const removeProgress = viewer.scene.globe.tileLoadProgressEvent.addEventListener((pending: number) => {
    if (!pending) clearTimeout(loadTimer)
    if (disposed || loading === (pending > 0)) return
    loading = pending > 0
    showStatus()
  })
  const removeOfflineError = offline.imageryProvider.errorEvent.addEventListener(() => {
    offlineFailed = true
    if (!disposed && mode === 'offline') showStatus()
  })
  return () => {
    if (disposed) return
    disposed = true
    clearTimeout(loadTimer)
    removeProgress()
    removeOfflineError()
    removeListeners.forEach(remove => remove())
    removeListeners = []
    status.remove()
    if (!viewer.isDestroyed()) {
      clearOnline()
      collection.remove(offline, true)
      viewer.container.removeAttribute('data-basemap')
    }
  }
}

/** 统一业务地图的底图显示和鼠标操作手感。 */
export function configureMap(viewer: Cesium.Viewer, tiandituToken?: string) {
  viewer.useBrowserRecommendedResolution = false
  const removeBasemap = installBasemap(viewer, tiandituToken)
  const removeCamera = installChinaCamera(viewer)

  // 日照不再改变底图明暗，页面切换和仿真时间推进时保持一致。
  viewer.scene.globe.enableLighting = false
  viewer.scene.globe.baseColor = Cesium.Color.fromCssColorString('#101923')

  const controller = viewer.scene.screenSpaceCameraController
  controller.zoomFactor = 2
  controller.maximumMovementRatio = 0.04
  controller.inertiaSpin = 0.5
  controller.inertiaTranslate = 0.5
  controller.inertiaZoom = 0.5
  return () => { removeCamera(); removeBasemap() }
}

