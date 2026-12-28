import { useState } from 'react'
import { GitMerge, RefreshCw, TriangleAlert } from 'lucide-react'
import type { LiveDelivery } from '../hooks/useDeliverySession'
import type { Link } from '../hooks/usePlatformRun'
import { dispatchDuration, faultTargets } from '../services/continuousDispatch'
import { faultStatusLabel, type CoordinationStats } from '../services/deliveryRuntime'
import { CityAirwaysPanel } from './CityAirwaysPanel'

const distance = (m: number) => m < 1000 ? Math.round(m) + ' 米' : (m / 1000).toFixed(2) + ' 公里'

export function CoordinationMetrics({ stats }: { stats: CoordinationStats }) {
  return <div className="coord-metrics" role="group" aria-label="协同调度指标">
    <div><GitMerge size={15} aria-hidden="true" />
      拼单 {stats.pooled_trips} 趟 · 错峰 {stats.staggered_trips} 趟 · 预计节省 {distance(stats.saved_m)}</div>
    <details>
      <summary>协同调度指标</summary>
      <dl>
        <div><dt>计划航程</dt><dd>{stats.trips} 趟</dd></div>
        <div><dt>拼单订单</dt><dd>{stats.pooled_orders} 单</dd></div>
        <div><dt>累计错峰</dt><dd>{dispatchDuration(stats.delay_seconds)}</dd></div>
        <div><dt>机队利用率</dt><dd>{stats.utilization_pct.toFixed(1)}%</dd></div>
        <div><dt>已飞里程</dt><dd>{distance(stats.flown_m)}</dd></div>
        <div><dt>空载里程</dt><dd>{distance(stats.empty_m)}</dd></div>
        <div><dt>累计耗电</dt><dd>{stats.energy_pct.toFixed(1)} 个百分点</dd></div>
        <div><dt>故障改派</dt><dd>{stats.reassigned} 单</dd></div>
        <div><dt>人工复核</dt><dd>{stats.manual} 单</dd></div>
      </dl>
      节省里程按拼单与分趟计划的差值估算。已飞里程、耗电和利用率按仿真进度累计。
    </details>
  </div>
}

interface Props { live: LiveDelivery; linked: Link | null; readOnly: boolean }

export function CoordinationPanel({ live, linked, readOnly }: Props) {
  const { state, session } = live
  const run = state.snapshot
  const [deviceId, setDeviceId] = useState('')
  const [receipt, setReceipt] = useState('')
  if (!run?.continuous?.coordinated) return null
  const writable = !readOnly && run.state !== 'STOPPED'
  const busy = state.busy || state.replay
  const targets = faultTargets(run)
  const target = targets.find(d => d.id === deviceId) ?? (!deviceId ? targets[0] : undefined)
  const name = (id: string) => linked?.devices?.find(d => d.alias === id)?.device ?? id
  const exceptions = run.orders.filter(o => o.manual_review || o.reassigned_from || o.outcome === 'FAILED')
  const reviews = run.plan.optimized.jobs.filter(job => job.review_reason)
  const sync = async () => {
    setReceipt('')
    const result = await session.syncWaiting()
    if (result) setReceipt('已同步 ' + result.added + ' 单 · 跳过 ' + result.skipped + ' 单')
  }
  return <div className="coord-panel" role="region" aria-label="协同调度">
    {run.continuous.city_network && <CityAirwaysPanel live={live} linked={linked} readOnly={readOnly} />}
    {run.coordination && <CoordinationMetrics stats={run.coordination} />}
    {writable && run.continuous.source === 'orders' && linked?.id === run.id && linked.source === 'orders' &&
      <div className="coord-sync">
        <button type="button" disabled={busy} onClick={sync}><RefreshCw size={14} aria-hidden="true" />同步待派单</button>
        <span role="status">{receipt || '仅向本次仿真导入新单'}</span>
      </div>}
    {writable && <details>
      <summary><TriangleAlert aria-hidden="true" size={15} /> 故障演练</summary>
      <p>暂停后选择设备，继续运行时触发模拟故障。尚未承接和取货的订单重新排队，已承接或已取货的订单交由人工复核。</p>
      <div className="coord-controls">
        <select aria-label="故障设备" disabled={busy || !targets.length} value={target?.id ?? ''}
          onChange={event => setDeviceId(event.target.value)}>
          {!target && <option value="">{targets.length ? '请选择设备' : '暂无可选设备'}</option>}
          {targets.map(d => <option key={d.id} value={d.id}>{name(d.id)} · {d.phase}</option>)}
        </select>
        <button type="button" disabled={busy || run.state !== 'PAUSED' || !target} onClick={() => {
          if (!target) return
          setDeviceId(target.id)
          void session.mutate('faults', { kind: 'DRONE_FAILURE', at: run.time, drone_id: target.id, order_id: null })
        }}>模拟设备故障</button>
      </div>
    </details>}
    {!!run.faults?.length && <div className="coord-faults" role="status">{run.faults.map(f =>
      <div key={f.id}>{name(f.drone_id ?? '')} · 仿真 {dispatchDuration(f.at)} · 故障{faultStatusLabel[f.status]}
        {f.status === 'PENDING' && run.state === 'PAUSED' && '，继续运行后生效'}
        {f.reason && ' · ' + f.reason}</div>)}</div>}
    {(exceptions.length > 0 || reviews.length > 0) && <div className="coord-exceptions" aria-label="待复核与改派记录">
      {reviews.map(job => <button type="button" key={job.id} onClick={() => session.select(job.id)}>
        {job.id} · {job.review_reason}</button>)}
      {exceptions.map(o => <button type="button" key={o.id} onClick={() => session.select(o.id)}>
        {o.id} · {o.manual_review || o.outcome === 'FAILED' ? '需人工复核'
          : name(o.reassigned_from!) + ' → ' + (o.drone_id ? name(o.drone_id) : '等待改派')} · {o.state}
      </button>)}
    </div>}
  </div>
}
