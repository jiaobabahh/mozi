import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import cesium from 'vite-plugin-cesium'

// The plugin ships a CommonJS-shaped declaration for its ESM-only entry point.
const cesiumPlugin = cesium as unknown as typeof import('vite-plugin-cesium').default

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), cesiumPlugin()],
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
