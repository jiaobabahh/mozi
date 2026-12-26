// The dispatch plane, Leaflet and Cesium use the same Web Mercator matrix.
// Keep the exported browser configuration independent of the Cesium runtime.
export function tiandituLayers(token: string) {
  const layers = ['vec', 'cva'] as const
  return layers.map(layer => ({
    url: `https://t{s}.tianditu.gov.cn/${layer}_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0` +
      `&LAYER=${layer}&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles` +
      `&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk=${encodeURIComponent(token)}`,
    subdomains: ['0', '1', '2', '3', '4', '5', '6', '7'],
    maximumLevel: 18,
    credit: layer === 'vec' ? '天地图 © 国家地理信息公共服务平台' : '',
  }))
}
