import { onPlatform } from '../services/platformTransport'
import type { WorkspacePage } from '../services/workspaceRoute'

export type { WorkspacePage }

export function WorkspaceNavigation({ active, onNavigate }: {
  active: WorkspacePage
  onNavigate: (page: WorkspacePage) => void
}) {
  if (onPlatform()) return null
  return <nav className="workspace-navigation" aria-label="平台主导航">
    {([['overview', '指挥总览'], ['delivery', '实时配送'], ['experiment', '算法实验'], ['benchmark', '算法评估']] as const).map(([page, label]) =>
      <button type="button" key={page} aria-current={active === page ? 'page' : undefined}
        onClick={() => onNavigate(page)}>{label}</button>)}
  </nav>
}
