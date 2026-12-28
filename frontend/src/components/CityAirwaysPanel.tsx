import { memo, useState } from 'react'
import { Route } from 'lucide-react'
import type { LiveDelivery } from '../hooks/useDeliverySession'
import type { Link } from '../hooks/usePlatformRun'
import type { AirwayChoice, AirwayNetwork, OptimizationStats } from '../services/cityAirways'
import { dispatchDuration } from '../services/continuousDispatch'
import './CityAirwaysPanel.css'

const distance = (m: number) => m < 1000 ? Math.round(m) + ' 米' : (m / 1000).toFixed(2) + ' 公里'
const delta = (n: number) => (n > 0 ? '+' : '') + Number(n.toFixed(1))

export const OptimizationComparison = memo(function OptimizationComparison({ stats }: { stats?: OptimizationStats }) {
  return <div role="group" aria-label="全局优化与贪心对比" className="airway-comparison">
      {stats && stats.waves > 0 ? <>
        <table>
          <thead><tr><th scope="col">同轮对比</th><th scope="col">分配订单</th><th scope="col">计划里程</th></tr></thead>
          <tbody>
            <tr><th scope="row">全局优化</th><td>{stats.assigned} 单</td><td>{distance(stats.distance_m)}</td></tr>
            <tr><th scope="row">贪心策略</th><td>{stats.greedy_assigned} 单</td><td>{distance(stats.greedy_distance_m)}</td></tr>
          </tbody>
        </table>
        <div>累计 {stats.waves} 轮 · 评估 {stats.evaluated} 个候选{stats.limited && ' · 搜索受限，未穷举'}</div>
      </> : '等待首轮派单后对比全局优化和贪心策略。'}
  </div>
})

const NetworkFacts = memo(function NetworkFacts({ network }: { network: AirwayNetwork }) {
  return <>
    <div className="airway-heading"><Route size={15} aria-hidden="true" />
      <strong>城市航路网络</strong><span>{network.nodes.length} 节点 · {network.edges.length} 段</span>
    </div>
    <div>高度层 {network.layers.join(' / ')} 米 · 封闭 {network.closed.length} 段 · 重规划 {network.reroutes} 次</div>
    {network.closed.length > 0 && <div className="airway-closed">已封闭 · {network.closed.join('、')}</div>}
  </>
})

const Options = memo(function Options({ choices, devices }: { choices: AirwayChoice[]; devices: Link['devices'] }) {
  return choices.map(({ edge, passage, flying }) => {
    const name = passage && (devices?.find(d => d.alias === passage.drone)?.device ?? passage.drone)
    return <option key={edge.id} value={edge.id}>{edge.id} · {passage
      ? name + ' · ' + passage.phase + (flying ? '中' : '待飞') : '已封闭'}</option>
  })
})

interface Props { live: LiveDelivery; linked: Link | null; readOnly: boolean }

export function CityAirwaysPanel({ live, linked, readOnly }: Props) {
  const { state, session } = live
  const { snapshot: run, selectedEdge, airwayChoices } = state
  const [failure, setFailure] = useState<string | null>(null)
  const network = run?.plan.network
  if (!run?.continuous?.city_network || !network) return null
  const current = airwayChoices.find(({ edge }) => edge.id === selectedEdge)
  const last = network.last_change
  const canChange = !readOnly && (run.state === 'RUNNING' || run.state === 'PAUSED')
  const busy = state.busy || state.replay
  const change = async () => {
    if (!canChange || !current || busy) return
    setFailure(null)
    const response = await session.mutate('airways', {
      edge_id: current.edge.id, closed: !current.edge.closed, revision: network.revision,
    })
    if (!response) setFailure(session.getState().actionError)
  }
  return <div role="region" className="airway-panel" aria-label="城市航路网络">
    <NetworkFacts network={network} />
    <OptimizationComparison stats={run.plan.optimized.optimization} />
    {canChange && current && <>
      <div className="coord-controls">
        <select aria-label="航段选择" disabled={busy} value={current.edge.id}
          onChange={event => { setFailure(null); session.selectEdge(event.target.value) }}>
          <Options choices={airwayChoices} devices={linked?.devices} />
        </select>
        <button type="button" disabled={busy} onClick={change}>{current.edge.closed ? '恢复航段' : '封闭航段'}</button>
      </div>
      <div>{current.edge.a} ↔ {current.edge.b} · {distance(current.edge.distance_m)}
        {current.passage && (current.flying ? ' · 正在通过' : ' · 仿真 ' + dispatchDuration(current.passage.start) + ' 进入')}</div>
    </>}
    {canChange && !current && <div>当前没有待飞、在飞或已封闭的航段。</div>}
    {!readOnly && run.state === 'READY' && <div>启动后可选择待飞或在飞航段，模拟临时封闭。</div>}
    <div role="status" aria-label="航段调整结果" className="airway-result">
      {failure && failure === state.actionError ? <strong>航段调整失败 · {failure}</strong>
        : last && <>
          <div>{last.edge_id} 已{last.closed ? '封闭' : '恢复'} · {dispatchDuration(last.at)}
            {last.changes.length ? ' · 重规划 ' + last.changes.length + ' 架' : ' · 无航线变更'}</div>
          {last.changes.map((item, i) => <div key={item.drone_id + i}>
            {linked?.devices?.find(d => d.alias === item.drone_id)?.device ?? item.drone_id}
            {' · 里程 ' + delta(item.delta_m) + ' 米 · 用时 ' + delta(item.delta_seconds) + ' 秒'}
          </div>)}
        </>}
    </div>
  </div>
}
