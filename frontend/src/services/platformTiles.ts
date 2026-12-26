import { tiandituLayers } from './tileSources.ts'

// Built only for the single-origin app. Never send the dispatch session to
// an imagery server or place the map key in a workspace response or link.
const token = import.meta.env.VITE_TIANDITU_TOKEN?.trim()
export const layers = token ? tiandituLayers(token) : null
