import type { DeliveryJob } from './deliveryPlayback'

export interface AirwayEdge {
  id: string; a: string; b: string; distance_m: number; closed: boolean
}
export interface AirwayNetwork {
  revision: number
  nodes: { id: string; lon: number; lat: number; kind: string }[]
  edges: AirwayEdge[]
  layers: number[]
  closed: string[]
  reroutes: number
  last_change?: {
    edge_id: string; closed: boolean; at: number
    changes: { drone_id: string; delta_m: number; delta_seconds: number }[]
  } | null
}
export interface OptimizationStats {
  waves: number; evaluated: number; limited: boolean
  assigned: number; greedy_assigned: number; distance_m: number; greedy_distance_m: number
}

const count = (n: number) => Number.isSafeInteger(n) && n >= 0
const positive = (n: number) => Number.isFinite(n) && n >= 0
const identifier = (id: string) => typeof id === 'string' && id.length > 0

export function validOptimization(stats: OptimizationStats) {
  return !!stats && typeof stats.limited === 'boolean'
    && [stats.waves, stats.evaluated, stats.assigned, stats.greedy_assigned].every(count)
    && [stats.distance_m, stats.greedy_distance_m].every(positive)
}

/** A bad graph must not replace the current plan or expose a misleading switch. */
export function validNetwork(network: AirwayNetwork) {
  if (!network || !count(network.revision) || !count(network.reroutes)
      || !Array.isArray(network.nodes) || !Array.isArray(network.edges) || !Array.isArray(network.closed)
      || !Array.isArray(network.layers) || !network.layers.every(positive)) return false
  const nodes = new Set<string>()
  for (const node of network.nodes) {
    if (!identifier(node?.id) || nodes.has(node.id) || !Number.isFinite(node.lon) || !Number.isFinite(node.lat)) return false
    nodes.add(node.id)
  }
  const closed = new Set(network.closed)
  const edges = new Set<string>()
  for (const edge of network.edges) {
    if (!identifier(edge?.id) || edges.has(edge.id) || !nodes.has(edge.a) || !nodes.has(edge.b)
      || !positive(edge.distance_m) || edge.closed !== closed.has(edge.id)) return false
    edges.add(edge.id)
  }
  if (closed.size !== network.closed.length || !network.closed.every(id => edges.has(id))) return false
  const last = network.last_change
  return last == null || (edges.has(last.edge_id) && last.closed === closed.has(last.edge_id)
    && positive(last.at) && Array.isArray(last.changes) && last.changes.every(change =>
      identifier(change?.drone_id) && Number.isFinite(change.delta_m) && Number.isFinite(change.delta_seconds)))
}

interface Passage {
  drone: string; phase: string; start: number; end: number
}
export interface AirwayChoice {
  edge: AirwayEdge
  passage?: Passage
  flying?: boolean
}

/** Timeline points identify the edge just traversed. Build once per physical
 * plan, ignoring connectors, cancelled flights and zero-length service stops. */
export function indexAirways(network: AirwayNetwork, jobs: DeliveryJob[]) {
  const edges = new Map(network.edges.map(edge => [edge.id, edge]))
  const closed: AirwayChoice[] = network.edges.filter(edge => edge.closed).map(edge => ({ edge }))
  const passages: { edge: AirwayEdge; passage: Passage }[] = []
  for (const job of jobs) {
    if (job.cancelled_at != null) continue
    for (let i = 1; i < job.timeline.length; i++) {
      const point = job.timeline[i]
      const edge = point.edge_id && edges.get(point.edge_id)
      const start = job.timeline[i - 1].time
      if (!edge || edge.closed || !(point.time > start)) continue
      const phase = start >= job.delivered_at ? '返站' : start >= job.depart_at || job.loaded ? '配送' : '取货'
      passages.push({ edge, passage: { drone: job.drone_id, phase, start, end: point.time } })
    }
  }
  passages.sort((a, b) => a.passage.start - b.passage.start)
  // Preserve the option list across telemetry frames until a crossing changes.
  let options: AirwayChoice[] = []
  let from = Infinity, until = -Infinity
  return (time: number) => {
    if (from <= time && time < until) return options
    from = time
    until = Infinity
    const seen = new Set<string>()
    const future: AirwayChoice[] = [], occupied: AirwayChoice[] = []
    for (const { edge, passage } of passages) {
      if (time >= passage.end || seen.has(edge.id)) continue
      seen.add(edge.id)
      const flying = passage.start <= time
      until = Math.min(until, flying ? passage.end : passage.start)
      const list = flying ? occupied : future
      list.push({ edge, passage, flying })
    }
    options = [...future, ...occupied, ...closed]
    return options
  }
}
