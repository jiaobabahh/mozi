import { lazy, Suspense, useEffect, useState } from 'react'
import { CommandOverview } from './components/CommandOverview'
import { rememberDeliveryRun } from './hooks/useDeliverySession'
import { DeliverySimulation } from './components/DeliverySimulation'
import { ChinaDeliveryEntry } from './components/ChinaDeliveryEntry'
import { platformRoute, routeForPage, type WorkspacePage, type WorkspaceRoute } from './services/workspaceRoute'
import { onPlatform } from './services/platformTransport'
import { installInteractionFeedback } from './services/interactionFeedback'
import './App.css'
import './polish.css'
import './workspace-layout.css'
import './canva-workspace.css'

const AlgorithmDashboard = lazy(() => import('./components/AlgorithmDashboard').then(module => ({ default: module.AlgorithmDashboard })))
const ScenarioWorkbench = lazy(() => import('./components/ScenarioWorkbench').then(module => ({ default: module.ScenarioWorkbench })))

export default function App() {
  useEffect(installInteractionFeedback, [])
  const [route, setRoute] = useState<WorkspaceRoute>(() =>
    onPlatform() ? platformRoute(window.location.hash) : { page: 'cities' })
  const navigate = (page: WorkspacePage, runId?: string) => setRoute(routeForPage(page, runId))

  useEffect(() => {
    if (!onPlatform()) return
    const syncRoute = () => setRoute(platformRoute(window.location.hash))
    window.addEventListener('hashchange', syncRoute)
    return () => window.removeEventListener('hashchange', syncRoute)
  }, [])

  useEffect(() => {
    if (!onPlatform()) return
    const hash = route.page === 'delivery' && route.entry.kind === 'run'
      ? 'run=' + route.entry.id : route.page
    window.history.replaceState(null, '', hash === 'cities' ? '/sky' : '/sky#' + hash)
    window.dispatchEvent(new CustomEvent('mozi:view'))
  }, [route])

  return (
    <>
      {/* 保留总览的遥测订阅、任务选择和面板状态，离开时卸载地图。 */}
      <CommandOverview active={route.page === 'overview'} onNavigate={navigate} />
      {route.page === 'cities' && (
        <ChinaDeliveryEntry
          onSelectCity={city => {
            rememberDeliveryRun(null)
            setRoute({ page: 'delivery', entry: { kind: 'city', city }, initialView: 'delivery' })
          }}
          onNavigate={navigate}
        />
      )}
      {route.page === 'delivery' && (
        <DeliverySimulation
          key={route.entry.kind === 'run' ? route.entry.id : route.initialView}
          initialView={route.initialView}
          entry={route.entry}
          onClose={() => navigate('overview')}
          onChooseCity={() => setRoute({ page: 'cities' })}
          onNavigate={navigate}
        />
      )}
      {route.page === 'experiment' && (
        <Suspense fallback={<LoadingPage name="算法实验" />}>
          <ScenarioWorkbench
            onNavigate={navigate}
            onLegacy={() => setRoute({ page: 'delivery', entry: { kind: 'resume' }, initialView: 'experiment' })}
          />
        </Suspense>
      )}
      {route.page === 'benchmark' && (
        <Suspense fallback={<LoadingPage name="算法评估" />}>
          <AlgorithmDashboard onNavigate={navigate} />
        </Suspense>
      )}
    </>
  )
}

function LoadingPage({ name }: { name: string }) {
  return <main role="status" style={{ padding: 32, color: 'var(--mz-muted, #e3edf3)' }}>正在载入{name}…</main>
}
