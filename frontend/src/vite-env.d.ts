/// <reference types="vite/client" />

interface ImportMetaEnv {
  /**
   * 天地图（国家地理信息公共服务平台）开发者密钥。配置后地图底图与地名注记改用天地图矢量图层，
   * 全域地名（含境外地名）均以简体中文呈现；留空时保持默认的 OpenStreetMap 底图。
   * 申请地址：https://console.tianditu.gov.cn/ ，个人开发者免费，需手机号注册并遵守其配额与审图号展示要求。
   */
  readonly VITE_TIANDITU_TOKEN?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
