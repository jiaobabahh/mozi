import * as Cesium from 'cesium'
import { onPlatform } from './platformTransport.ts'
import { installChinaCamera } from './mapWorkspace.ts'
import { tiandituLayers } from './tileSources.ts'
import { blockedMapTile } from '../../../backend/fulfillment/web/tile-guard.js'
// 同一次页面访问中，不在不同地图间重复请求已经失败的 Key。
const unavailableTiandituTokens = new Map<string, number>()
let osmBlockedUntil = 0
const cooldown = 60_000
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
export function createBasemapProviders(tiandituToken?: string, onBlocked?: () => void) {
  if (tiandituToken) {
    return tiandituLayers(tiandituToken).map(({ credit, ...layer }) =>
      new Cesium.UrlTemplateImageryProvider({
        ...layer,
        credit: credit ? new Cesium.Credit(credit, true) : undefined,
      }),
    )
  }

  // The OSM convenience provider does not forward tileDiscardPolicy. Use
  // the same Web Mercator template and reject denial images before upload.
  let blocked = false
  return [
    new Cesium.UrlTemplateImageryProvider({
      url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
      maximumLevel: 19,
      tileDiscardPolicy: {
        isReady: () => true,
        shouldDiscardImage(image) {
          if (!blocked && blockedMapTile(image)) {
            blocked = true
            onBlocked?.()
          }
          return blocked
        },
      },
      credit: new Cesium.Credit(
        '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap 贡献者</a>',
      ),
    }),
  ]
}

/** 在线瓦片不可用时仍保留本地地图，避免出现没有地表信息的空白地球。 */
function installBasemap(viewer: Cesium.Viewer, tiandituToken?: string, statusHost?: HTMLElement | null) {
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
  const host = statusHost ?? viewer.container
  host.appendChild(status)

  const primaryAvailable = () => tiandituToken && Date.now() >= (unavailableTiandituTokens.get(tiandituToken) ?? 0)
  let mode: 'tianditu' | 'openstreetmap' | 'offline' = primaryAvailable()
    ? 'tianditu' : 'openstreetmap'
  let activeLayers: Cesium.ImageryLayer[] = []
  let removeListeners: (() => void)[] = []
  let failures = 0
  let switchPending = false
  let disposed = false
  let loading = true
  let offlineFailed = false
  let localGrid: Cesium.ImageryLayer | undefined
  let loadTimer: ReturnType<typeof setTimeout> | undefined
  let retryTimer: ReturnType<typeof setTimeout> | undefined
  const retry = viewer.container.ownerDocument.createElement('button')
  retry.type = 'button'
  retry.textContent = '重试底图'
  // Both annotation and street imagery share the same service quota even
  // when their URLs use different subdomains. Don't enqueue intermediate
  // street zooms while the user is still spinning the wheel.
  let moving = false
  const removeMoveStart = viewer.camera.moveStart.addEventListener(() => { moving = true })
  const removeMoveEnd = viewer.camera.moveEnd.addEventListener(() => {
    moving = false
    viewer.scene.requestRender()
  })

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
        : '本地底图暂无街道细节，已保留航线和机队'
      : loading ? '正在加载地图图层，机队与航线不受影响…' : '在线底图不可用，已切换备用地图 · OpenStreetMap'
    if (mode === 'offline') {
      const next = tiandituToken ? unavailableTiandituTokens.get(tiandituToken) ?? 0 : osmBlockedUntil
      clearTimeout(retryTimer)
      retry.disabled = next > Date.now()
      retry.textContent = retry.disabled ? '稍后重试' : '重试底图'
      if (retry.disabled) retryTimer = setTimeout(showStatus, next - Date.now() + 1)
      status.append(retry)
    }
    viewer.container.setAttribute('data-basemap', mode)
  }

  const switchMap = (denied = false) => {
    if (disposed || switchPending || mode === 'offline') return
    switchPending = true
    if (denied && mode === 'openstreetmap') osmBlockedUntil = Date.now() + cooldown
    queueMicrotask(() => {
      if (disposed || viewer.isDestroyed()) return
      clearTimeout(loadTimer)
      clearOnline()
      if (mode === 'tianditu' && tiandituToken) unavailableTiandituTokens.set(tiandituToken, Date.now() + (denied ? cooldown : 5000))
      if (mode === 'tianditu' && Date.now() >= osmBlockedUntil) {
        mode = 'openstreetmap'
        failures = 0
        switchPending = false
        try { addOnline() } catch { switchMap() }
      } else {
        mode = 'offline'
        // Natural Earth has no street detail. Use a globe-anchored reference
        // grid at city zooms only, keeping the national view and credits intact.
        if (onPlatform()) {
          const grid = new Cesium.GridImageryProvider({
            cells: 4,
            color: Cesium.Color.fromCssColorString('#83bdce31'),
            glowColor: Cesium.Color.TRANSPARENT,
            backgroundColor: Cesium.Color.fromCssColorString('#07283de3'),
          })
          localGrid = new Cesium.ImageryLayer(grid, { minimumTerrainLevel: 8 })
          collection.add(localGrid)
        }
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
    if (mode === 'openstreetmap' && Date.now() < osmBlockedUntil) { switchMap(); return }
    const providers = createBasemapProviders(mode === 'tianditu' ? tiandituToken : undefined, () => switchMap(true))
    let pending = 0
    for (const provider of providers) {
      const request = provider.requestImage.bind(provider)
      provider.requestImage = (x, y, level, options) => {
        // Returning undefined tells Cesium to reschedule only if still visible.
        if (pending >= 6 || (moving && level > 11) || disposed || switchPending) return undefined
        const result = request(x, y, level, options)
        if (!result) return undefined
        pending++
        return result.finally(() => { pending-- })
      }
      removeListeners.push(provider.errorEvent.addEventListener((error: Cesium.TileProviderError) => {
        error.retry = false
        const status = (error.error as {statusCode?: number} | undefined)?.statusCode
        if (status === 401 || status === 403 || status === 429) switchMap(true)
        else if (++failures >= 3) switchMap()
      }))
      const layer = collection.addImageryProvider(provider)
      style(layer)
      activeLayers.push(layer)
    }
  }

  retry.onclick = () => {
    if (disposed || mode !== 'offline' || retry.disabled || viewer.isDestroyed()) return
    if (localGrid) collection.remove(localGrid, true)
    localGrid = undefined
    mode = tiandituToken ? 'tianditu' : 'openstreetmap'
    switchPending = false
    failures = 0
    loading = true
    try { addOnline() } catch { switchMap() }
    showStatus()
    viewer.scene.requestRender()
  }
  try { addOnline() } catch { switchMap() }
  showStatus()
  const removeProgress = viewer.scene.globe.tileLoadProgressEvent.addEventListener((pending: number) => {
    if (!pending) clearTimeout(loadTimer)
    if (disposed || mode === 'offline' || loading === (pending > 0)) return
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
    clearTimeout(retryTimer)
    removeProgress()
    removeMoveStart()
    removeMoveEnd()
    removeOfflineError()
    removeListeners.forEach(remove => remove())
    removeListeners = []
    status.remove()
    if (!viewer.isDestroyed()) {
      clearOnline()
      if (localGrid) collection.remove(localGrid, true)
      collection.remove(offline, true)
      viewer.container.removeAttribute('data-basemap')
    }
  }
}

/** 统一业务地图的底图显示和鼠标操作手感。 */
export function configureMap(viewer: Cesium.Viewer, tiandituToken?: string, statusHost?: HTMLElement | null) {
  viewer.useBrowserRecommendedResolution = false
  const removeBasemap = installBasemap(viewer, tiandituToken, statusHost)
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
