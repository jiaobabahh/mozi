import { useState } from 'react'
import { BatteryCharging, Plus } from 'lucide-react'
import type { LiveDelivery } from '../hooks/useDeliverySession'
import type { Link } from '../hooks/usePlatformRun'
import { dispatchDuration, repeatRoute, tripStatus } from '../services/continuousDispatch'
import { canDispatchDeliveryOrder } from '../services/deliveryRuntime'
import { jobHasOrder } from '../services/deliveryPlayback'
import { CoordinationPanel } from './CoordinationPanel'
import './ContinuousDispatchPanel.css'

interface Props { live: LiveDelivery; linked: Link | null; readOnly: boolean }

export function ContinuousDispatchPanel({ live, linked, readOnly }: Props) {
  const { state, session } = live
  const { snapshot: run, selectedId } = state
  const [routeId, setRouteId] = useState('')
  const [priority, setPriority] = useState(0)
  const [receipt, setReceipt] = useState('')
  if (!run?.continuous) return null
  const progress = run.continuous
  const stopped = run.state === 'STOPPED'
  const inputs = run.input_events ?? []
  const template = inputs.find(item => item.order_id === routeId) ?? inputs[0]
  const slots = run.stations?.reduce((n, s) => n + s.charging_slots, 0) ?? 0
  const appended = run.orders.find(order => order.id === receipt)
  const waiting = run.orders.filter(order => order.dispatch_status === 'WAITING')
  const selectedTrip = run.plan.optimized.jobs.find(job => jobHasOrder(job, selectedId))
  const append = async () => {
    setReceipt('')
    const response = await session.mutate('orders', { ...repeatRoute(template), priority, template_id: template.order_id })
    if (!response?.submitted) return
    const id = response.submitted.order_id
    setReceipt(id)
    if (response.orders.some(order => order.id === id)) session.select(id)
  }

  return <div className="continuous-panel" role="region" aria-label="连续调度进度">
    <dl className="continuous-totals">
      <div><dt>单机最多</dt><dd>{progress.rounds} 趟</dd></div>
      <div><dt>累计返站</dt><dd>{progress.returned} 次</dd></div>
      <div><dt>等待派单</dt><dd>{run.dispatch?.waiting_count ?? 0} 单</dd></div>
    </dl>
    <div className="continuous-fleet">
      {run.drones.map(drone => {
        const device = linked?.devices?.find(item => item.alias === drone.id)
        const trip = tripStatus(drone, run.plan.optimized.jobs, run.time, stopped)
        const content = <>
          <span><strong>{device?.device ?? drone.id}</strong><b>{drone.phase}</b><span>{drone.battery.toFixed(1)}%</span></span>
          <span><span>{trip.caption}</span><span>{trip.next || device?.base}</span></span>
        </>
        const current = drone.faulted ? null : drone.order_id
        return current
          ? <button type="button" key={drone.id} aria-pressed={selectedId === current || !!selectedTrip && jobHasOrder(selectedTrip, current)}
              onClick={() => session.select(current)}>{content}</button>
          : <div key={drone.id}>{content}</div>
      })}
    </div>
    {progress.coordinated && <CoordinationPanel live={live} linked={linked} readOnly={readOnly} />}
    <details className="continuous-charge">
      <summary><BatteryCharging aria-hidden="true" size={16} /> {slots ? '充电位 ' + progress.charging + '/' + slots : '无可用充电位'} · 排队 {progress.queued} 架</summary>
      {run.stations?.map(s => <div key={s.id}>{s.id} · {s.charging_slots ? '占用 ' + s.charging_count + '/' + s.charging_slots : '无可用充电位'} · 等待 {s.waiting_count} 架</div>)}
      <div>累计充电 {dispatchDuration(progress.charge_seconds)}</div>
    </details>
    {!stopped && waiting.length > 0 && <details className="continuous-waiting">
      <summary>查看等待派单的任务</summary>
      {waiting.map(order => <button type="button" key={order.id} aria-pressed={selectedId === order.id}
        onClick={() => session.select(order.id)}>
        <span>{order.id} · {['普通', '优先', '加急'][order.priority ?? 0]}</span>
        <span>剩余 {dispatchDuration(order.deadline_at - run.time)}</span>
      </button>)}
    </details>}
    {!stopped && progress.next_release_at !== null && <div className="continuous-next">
      {progress.next_release_at <= run.time ? (run.state === 'READY' ? '启动后首单到达' : '继续后新单到达') :
        '下一单将在 ' + dispatchDuration(progress.next_release_at - run.time) + '后到达'}
      {!!run.dispatch?.future_count && ' · 待到达 ' + run.dispatch.future_count + ' 单'}
    </div>}
    {!stopped && !readOnly && template && <>
      <div className="continuous-append">
        <select aria-label="插单航线" value={template.order_id} onChange={e => { setRouteId(e.target.value); setReceipt('') }}>
          {inputs.map(input => {
            const source = linked?.sources.find(s => s.task === input.order_id) ?? linked?.labels?.find(s => s.task === input.order_id)
            return <option key={input.order_id} value={input.order_id}>{input.order_id} · {source
              ? source.store + ' → ' + source.station : input.payload_kg + ' 千克'}</option>
          })}
        </select>
        <select aria-label="插单优先级" value={priority} onChange={e => setPriority(Number(e.target.value))}>
          <option value={0}>普通</option><option value={1}>优先</option><option value={2}>加急</option>
        </select>
        <button type="button" disabled={state.busy || state.replay || !canDispatchDeliveryOrder(run)} onClick={append}>
          <Plus size={15} aria-hidden="true" />追加仿真单
        </button>
      </div>
      <div role="status">{receipt ? receipt + ' · ' + (appended?.state ?? '已登记，启动或继续后派单')
        : '同路线 · ' + template.payload_kg + ' 千克 · 新单时限 ' + dispatchDuration(template.deadline_seconds) + '。仅参与仿真。'}</div>
    </>}
  </div>
}
