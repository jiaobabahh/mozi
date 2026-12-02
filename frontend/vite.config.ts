import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import cesium from 'vite-plugin-cesium'
import { fileURLToPath } from 'node:url'

// The plugin ships a CommonJS-shaped declaration for its ESM-only entry point.
const cesiumPlugin = cesium as unknown as typeof import('vite-plugin-cesium').default

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), cesiumPlugin({
    // The verification server starts from the repository root. The plugin's
    // defaults are relative to process.cwd(), not Vite's frontend root.
    cesiumBuildRootPath: fileURLToPath(new URL('./node_modules/cesium/Build', import.meta.url)),
    cesiumBuildPath: fileURLToPath(new URL('./node_modules/cesium/Build/Cesium', import.meta.url)),
  })],
  server: {
    host: true,
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8001',
      '/ws/telemetry': {
        target: 'http://127.0.0.1:8001',
        ws: true,
      },
    },
  },
})
