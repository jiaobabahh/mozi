/// <reference types="vite/client" />

interface ImportMetaEnv {
  /**
   * 天地图（国家地理信息公共服务平台）开发者密钥。配置后地图底图与地名注记改用天地图矢量图层，
   * 使用服务商的中文注记；留空时保持默认的 OpenStreetMap 底图。
   * 申请地址：https://console.tianditu.gov.cn/ ，按服务商要求配置与使用。
   */
  readonly VITE_TIANDITU_TOKEN?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
