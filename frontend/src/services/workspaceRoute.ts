import type { DeliveryEntry } from './deliveryCities'

export type WorkspacePage = 'overview' | 'delivery' | 'experiment' | 'benchmark'

export type WorkspaceRoute =
  | { page: 'cities' | 'overview' | 'experiment' | 'benchmark' }
  | { page: 'delivery'; entry: DeliveryEntry; initialView: 'delivery' | 'experiment' }

export function routeForPage(page: WorkspacePage, runId?: string): WorkspaceRoute {
  if (page !== 'delivery') return { page }
  return {
    page,
    initialView: 'delivery',
    entry: runId ? { kind: 'run', id: runId } : { kind: 'resume' },
  }
}

export function platformRoute(hash: string): WorkspaceRoute {
  const run = /^#run=([a-f0-9]{32})$/.exec(hash)
  if (run) return routeForPage('delivery', run[1])
  switch (hash) {
    case '#overview': return routeForPage('overview')
    case '#delivery': return routeForPage('delivery')
    case '#experiment': return routeForPage('experiment')
    case '#benchmark': return routeForPage('benchmark')
    default: return { page: 'cities' }
  }
}
