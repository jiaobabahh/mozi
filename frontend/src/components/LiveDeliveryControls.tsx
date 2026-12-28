import { useCallback, useEffect, useState } from 'react'
import type { LiveDelivery } from '../hooks/useDeliverySession'
import type { Link } from '../hooks/usePlatformRun'
import { DeliveryHistory } from './DeliveryHistory'
import { DispatchBrief } from './DispatchBrief'
import { ContinuousDispatchPanel } from './ContinuousDispatchPanel'
import { jobHasOrder } from '../services/deliveryPlayback'
import { dispatchDuration } from '../services/continuousDispatch'
import { OrderRecovery } from './OrderRecovery'
import { faultKindLabel, faultStatusLabel, deliveryOrderStatusLabel, type DeliveryFault } from '../services/deliveryRuntime'
import { deliveryRunStateLabel, deliveryFleetSummary, canDispatchDeliveryOrder, type DeliveryMapPick, type DeliveryPickKind } from '../services/deliveryRuntime'

interface Props {
  live: LiveDelivery
  linked: Link | null
  readOnly?: boolean
  config: { city_id: string; seed: number; order_count: number; lon?: number; lat?: number }
  registerMapPicker: (handler: ((point: DeliveryMapPick) => void) | null) => void
  onRequestPoint: (kind: DeliveryPickKind) => void
}
const min = (seconds: number | null) => seconds === null ? '—' : `${(seconds / 60).toFixed(1)} 分钟`
const savedTime = (value: string) => {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '时间未知' : date.toLocaleString('zh-CN', { hour12: false })
}

export function LiveDeliveryControls({ config, live, linked, readOnly = false, registerMapPicker, onRequestPoint }: Props) {
  const { session, state } = live
  const { runId, snapshot, selectedId, historyRefresh } = state
  const currentPlan = snapshot?.plan
  const frozen = snapshot?.dispatch_snapshot
  const continuous = snapshot?.continuous
  const business = continuous?.source === 'orders'
  const allowInputs = !frozen && !(continuous && readOnly)
  const allowExercises = !frozen && !continuous
  const busy = state.busy || state.replay || readOnly
  const error = [state.actionError, state.syncError].filter(Boolean).join(' · ')
  const { mutate, select: onSelect, fail: setError } = session
  const [strategy, setStrategy] = useState<
    'shortest' | 'nearest' | 'distance_eta'
  >('shortest')
  const [dispatchMode, setDispatchMode] = useState<'reserved' | 'rolling'>('rolling')
  const [recoveryEnabled, setRecoveryEnabled] = useState(true)
  const [releaseAt, setReleaseAt] = useState(''), [deadlineAt, setDeadlineAt] = useState(''), [externalOrderId, setExternalOrderId] = useState('')
  const [deadline, setDeadline] = useState(60)
  const [pickup, setPickup] = useState('-3400,100')
  const [dropoff, setDropoff] = useState('-3200,500')
  const [targetId, setTargetId] = useState('')
  const [priority, setPriority] = useState(0)
  const destinations = business ? (snapshot?.input_events ?? []).filter((entry, index, all) =>
    all.findIndex(other => other.dropoff[0] === entry.dropoff[0] && other.dropoff[1] === entry.dropoff[1]) === index) : []
  const target = destinations.find(event => event.order_id === targetId) ?? destinations[0]
  const [payload, setPayload] = useState(1)
  const [tab, setTab] = useState<'orders' | 'new' | 'airspace' | 'events' | 'settings'>(snapshot?.blocked ? 'airspace' : 'orders')
  const [faultKind, setFaultKind] = useState<DeliveryFault['kind']>('DRONE_FAILURE')
  const [faultTarget, setFaultTarget] = useState('')
  const [faultAt, setFaultAt] = useState(10)
  const [zoneX, setZoneX] = useState(-3300), [zoneY, setZoneY] = useState(300), [zoneHalf, setZoneHalf] = useState(60)
  useEffect(() => {
    let prior = session.getState().snapshot
    return session.subscribe(() => {
      const next = session.getState().snapshot
      if (next && next.id !== prior?.id) {
        setFaultTarget('')
        setFaultAt(10)
        setTargetId('')
        setPriority(0)
        setExternalOrderId('')
        setReleaseAt('')
        setDeadlineAt('')
        setTab(next.blocked ? 'airspace' : 'orders')
      } else if (next?.blocked && !prior?.blocked) setTab('airspace')
      prior = next
    })
  }, [session])
  const visibleId = snapshot?.id
  useEffect(() => {
    if (!visibleId) return
    const frame = window.requestAnimationFrame(() => document.querySelector('.delivery-sidebar')?.scrollTo({ top: 0 }))
    return () => window.cancelAnimationFrame(frame)
  }, [visibleId])

  const handleMapPick = useCallback((mapPick: DeliveryMapPick) => {
    const text = `${mapPick.x.toFixed(1)},${mapPick.y.toFixed(1)}`
    if (mapPick.kind === 'pickup') setPickup(text)
    else if (mapPick.kind === 'dropoff') setDropoff(text)
    else { setZoneX(Number(mapPick.x.toFixed(1))); setZoneY(Number(mapPick.y.toFixed(1))) }
    setTab(mapPick.kind === 'zone' ? 'airspace' : 'new')
  }, [])
  useEffect(() => {
    registerMapPicker(allowInputs ? handleMapPick : null)
    return () => registerMapPicker(null)
  }, [registerMapPicker, handleMapPick, allowInputs])

  const control = (action: string, speed?: number) => void mutate('control', { action, speed })
  const active = snapshot && snapshot.state !== 'STOPPED'
  const fleet = snapshot ? deliveryFleetSummary(snapshot) : null
  const mustPauseToCreate = snapshot?.state === 'RUNNING'
  const focused = snapshot?.orders.find(order => order.id === selectedId) ?? (!continuous ? snapshot?.orders.at(-1) : undefined)
  const pending = continuous && !focused && snapshot?.input_events?.find(input => input.order_id === selectedId)
  const arrived = new Set(snapshot?.orders.map(o => o.id))
  const synced = new Map(linked?.sources.filter(source => source.synced).map(source => [source.task, source]))
  const pendingSync = snapshot?.input_events?.filter(input => synced.has(input.order_id) && !arrived.has(input.order_id))
  const focusedDrone = snapshot?.drones.find(drone => drone.id === focused?.drone_id)
  const focusedDevice = linked?.devices?.find(device => device.alias === focused?.drone_id)
  const routeName = (id: string | null) => linked?.sources.find(source => source.task === id)
    ?? linked?.labels?.find(source => source.task === id)
  const focusedSource = continuous && routeName(selectedId)
  const job = currentPlan?.optimized.jobs.find(job => jobHasOrder(job, focused?.id))
  const deliveryBattery = job?.manifest?.find(item => item.id === focused?.id)?.battery_at_delivery ?? job?.battery_at_delivery
  const pooled = new Set(currentPlan?.optimized.jobs.flatMap(job => job.manifest?.map(item => item.id) ?? []))
  const transit = (frozen && job?.depart_at === 0) || job?.loaded
  const stages = transit ? ['配送中', '已送达'] : ['前往取货', '取货中', '配送中', '已送达']
  const phase = !frozen && snapshot?.state === 'READY' && focused?.accepted ? '待执行' : focused?.state
  const stage = !focused?.accepted ? -1 : phase === '已送达' ? stages.length - 1 : transit ? 0
    : phase === '配送中' || phase === '交付中' ? 2 : phase === '取货中' ? 1 : 0
  const parsePoint = (text: string): [number, number] => {
    const values = text.split(/[,，]/).map(v => Number(v.trim()))
    if (values.length !== 2 || text.split(/[,，]/).some(v => !v.trim()) || values.some(v => !Number.isFinite(v) || Math.abs(v) > 10000)) throw new Error('请输入两个米制坐标，例如 -3400,100，范围为 ±10000 米')
    return [values[0], values[1]]
  }

  return <div className="delivery-live-controls">
    {readOnly && <p className="delivery-runtime-note" role="status">只读预览 · 可查看运行与历史，控制仿真请切换至调度员。</p>}
    <details hidden={readOnly} open={(!active && !frozen && !continuous) || tab === 'settings'} className="delivery-run-setup"><summary>{frozen || continuous ? '新建或导入独立仿真' : '创建、导入与运行设置'}</summary><section>
      <h2>实时配送运行 <small>后端统一计时</small></h2>
      <label>默认送达时限（分钟）<input type="number" min="1" max="1440" value={deadline} onChange={e => setDeadline(Number(e.target.value))} /></label>
      <label>
        智能派单策略
        <select
          value={strategy}
          onChange={(e) =>
            setStrategy(
              e.target.value as
                'shortest' | 'nearest' | 'distance_eta'
            )
          }
        >
          <option value="shortest">最短往返距离</option>
          <option value="nearest">最近取货点</option>
          <option value="distance_eta">距离与预计送达时间优化</option>
        </select>
      </label>
      <label>运行调度方式<select value={dispatchMode} onChange={e => setDispatchMode(e.target.value as 'reserved' | 'rolling')}>
        <option value="rolling">滚动调度（等待空闲飞机）</option><option value="reserved">原预约模式（兼容旧实验）</option>
      </select></label>
      {dispatchMode === 'rolling' && <label><input type="checkbox" checked={recoveryEnabled} onChange={e => setRecoveryEnabled(e.target.checked)} />
        未取货故障自动重派（仅仿真，最多两次；保管不明或已取货不重派）</label>}
      <button className="delivery-primary" type="button" disabled={busy || mustPauseToCreate} onClick={async () => {
        await mutate('create', {
          ...config,
          strategy,
          dispatch_mode: dispatchMode,
          recovery_enabled: dispatchMode === 'rolling' && recoveryEnabled,
          deadline_minutes: deadline,
        })
      }}>创建运行实例</button>
      <p className="delivery-runtime-note">使用上方城市与初始订单设置。{mustPauseToCreate ? '请先暂停当前运行，再创建或导入新运行。' : '新建会保留当前记录，可从“历史运行”再次打开。'}</p>
      <label>导入场景文件（JSON，新建运行）<input type="file" accept="application/json,.json" disabled={busy || mustPauseToCreate} onChange={async e => {
        const file = e.target.files?.[0]
        e.target.value = ''
        if (!file) return
        if (file.size > 2_000_000) { setError('场景文件不能超过 2 MB'); return }
        try {
          const scene: unknown = JSON.parse(await file.text())
          await mutate('import', { scene })
        } catch { setError('场景文件不是有效的 JSON') }
      }} /></label>
      {runId && !snapshot && <button type="button" disabled={busy} onClick={session.clear}>清除失效实例引用</button>}
    </section></details>
    <DeliveryHistory refreshToken={historyRefresh} currentRunId={runId} disabled={state.busy || state.replay} onOpenLive={session.open} onReplayActive={session.setReplay} />
    {error && <div className="delivery-error" role="alert">{error}<button type="button" disabled={state.busy} onClick={session.refresh}>刷新运行状态</button></div>}
    {snapshot && <>
      <section aria-label="配送运行状态">
        <h2>配送运行 <span className={`workspace-state is-${snapshot.blocked ? 'blocked' : snapshot.state.toLowerCase()}`}>{deliveryRunStateLabel(snapshot)}</span></h2>
        {frozen && focused && <DispatchBrief linked={linked} order={focused} job={job} />}
        <p className="delivery-clock">仿真时间 <strong>{min(snapshot.time)}</strong></p>
        <div className="delivery-runtime-actions">
          <button type="button" disabled={busy || snapshot.state === 'RUNNING' || snapshot.state === 'STOPPED' || snapshot.blocked}
            onClick={() => control(snapshot.state === 'READY' ? 'start' : 'resume')}>{snapshot.state === 'READY' ? '启动配送' : '继续运行'}</button>
          <button type="button" disabled={busy || snapshot.state !== 'RUNNING'} onClick={() => control('pause')}>暂停运行</button>
          <button type="button" disabled={busy || snapshot.state === 'STOPPED'} onClick={() => control('stop')}>结束运行</button>
        </div>
        <label>仿真运行倍速<select value={snapshot.speed} disabled={busy || snapshot.state === 'STOPPED'} onChange={e => control('speed', Number(e.target.value))}>
          <option value={1}>1 倍</option><option value={10}>10 倍</option><option value={30}>30 倍</option><option value={120}>120 倍</option>
        </select></label>
        {continuous && <ContinuousDispatchPanel key={snapshot.id} live={live} linked={linked} readOnly={readOnly} />}
        <p className="delivery-runtime-note">已送达 {snapshot.metrics.delivered} / 已受理 {snapshot.metrics.accepted} · 未派出 {snapshot.metrics.rejected}</p>
        <p className="delivery-runtime-note">失败 {snapshot.metrics.failed ?? 0} · 准时送达 {snapshot.metrics.on_time} · 迟到送达 {snapshot.metrics.late_delivered ?? 0}（仍计入已送达）</p>
        {snapshot.state === 'STOPPED' && <div role="status" aria-label="本次运行摘要">
          <p className="delivery-runtime-note"><strong>{deliveryRunStateLabel(snapshot)}</strong> · 本次仿真 {min(snapshot.time)}。
            已送达 {snapshot.metrics.delivered} 单，未派出 {snapshot.metrics.rejected} 单，失败 {snapshot.metrics.failed ?? 0} 单，
            未送达 {Math.max(0, snapshot.metrics.accepted - snapshot.metrics.delivered - (snapshot.metrics.failed ?? 0))} 单。</p>
          <p className="delivery-runtime-note">{snapshot.end_reason === 'COMPLETED'
            ? frozen ? '快照推演已结束。请回调度台核对原单后再做决定。' : '订单已处理且全部飞行任务已结束，仿真时间已冻结。新的订单请创建新运行。'
            : snapshot.end_reason === 'MANUAL' ? '运行由手动结束，未完成订单不会计入已送达。'
              : '此历史记录未保存结束原因，不能据此判断全部配送完成。'}</p>
        </div>}
        <p className="delivery-runtime-note delivery-save-state">{snapshot.persistence
          ? `已保存 · ${savedTime(snapshot.persistence.saved_at)}` : '尚未收到保存确认'}
          <button type="button" disabled={busy} onClick={() => void mutate('save', {})}>立即保存</button></p>
        {snapshot.persistence?.recovered_at && snapshot.state === 'PAUSED' && <p className="delivery-recovered-note" role="status">已从最近保存时刻恢复，停机期间未推进仿真。请检查后点击“继续运行”。</p>}
        {active && <p className="delivery-runtime-note">离开页面不会暂停运行，请使用“暂停运行”或“结束运行”。</p>}
      </section>
      <button type="button" className="delivery-event-preview" onClick={() => setTab('events')} aria-label="查看运行事件">
        <span>最新事件 <small>{snapshot.events.length ? min(snapshot.events.at(-1)!.time) : '等待运行'}</small></span>
        <strong>{snapshot.events.at(-1)?.message ?? '尚无事件，启动配送后查看调度与执行过程。'}</strong>
      </button>
      {allowExercises && snapshot.blocked && <div className="delivery-risk-banner" role="alert"><strong>航线受阻，运行已暂停</strong><p>当前区域无法满足安全航线或返站储备要求，请处理临时禁飞区后重规划。</p>
        {snapshot.zones.length === 1 ? <button type="button" disabled={busy} onClick={() => void mutate('zones', { ...snapshot.zones[0], remove: true })}>移除区域并重规划</button>
          : <button type="button" onClick={() => setTab('airspace')}>处理禁飞区</button>}</div>}
      <nav className={!allowInputs ? 'delivery-detail-tabs is-frozen' : continuous ? 'delivery-detail-tabs is-continuous' : 'delivery-detail-tabs'} aria-label="配送详情视图">
        {([['orders', '订单'], ['new', '新增'], ['airspace', '空域'], ['events', '事件'], ['settings', '设置']] as const)
          .filter(([key]) => key === 'airspace' ? allowExercises : key === 'new' ? allowInputs : true).map(([key, label]) =>
          <button type="button" key={key} aria-pressed={tab === key} onClick={() => setTab(key)}>{label}{key === 'airspace' && snapshot.zones.length ? ` ${snapshot.zones.length}` : ''}</button>)}
      </nav>
      <div hidden={tab !== 'settings'} className="delivery-run-settings">
        <p className="delivery-runtime-note">平均送达 {min(snapshot.metrics.average_delivery_seconds)} · P95 {min(snapshot.metrics.p95_delivery_seconds)}</p>
        {!frozen && !continuous && (snapshot.stations?.length ?? 0) > 0 && (
          <section aria-label="实时充电站状态">
            <h4>充电站实时状态</h4>
            <div className="delivery-runtime-fleet">
              {snapshot.stations?.map(station => (
                <div key={station.id}>
                  <strong>{station.id}</strong>
                  <p>充电位：{station.charging_count}/{station.charging_slots}</p>
                  <p>等待充电：{station.waiting_count} 架</p>
                  <p>空闲充电位：{station.available_slots}</p>
                  <progress
                    value={station.charging_count}
                    max={station.charging_slots}
                    aria-label={`${station.id}充电位占用率`}
                  />
                </div>
              ))}
            </div>
          </section>
        )}
      </div>
      {fleet && !frozen && !continuous && <div className="delivery-runtime-note" role="status" aria-label="多机调度概况">
        <p>在途 {fleet.active}（返站 {fleet.returning}） · 空闲 {fleet.idle} · 预约／充电 {fleet.reserved} · 不可用 {fleet.unavailable}{fleet.unknown ? ` · 状态未知 ${fleet.unknown}` : ''}</p>
        <p>待起飞 {fleet.waitingOrders} 单 · 配送中 {fleet.executingOrders} 单 · 待分配 {fleet.unassignedOrders} 单{fleet.pendingReleases ? ` · 待释放 ${fleet.pendingReleases} 单` : ''}</p>
        {snapshot.state === 'PAUSED' && <p>{snapshot.dispatch_mode === 'rolling' ? '位置及调度已冻结；可以登记输入，继续后到达并调度。' : '位置及阶段已冻结，暂停期间不派单；继续运行后可提交订单。'}</p>}
      </div>}
      {snapshot.dispatch && <section aria-label="滚动调度状态" className="delivery-runtime-note">
        <h3>{continuous?.coordinated ? '协同调度' : continuous ? '连续调度' : '滚动调度'} · 等待 {snapshot.dispatch.waiting_count} 单</h3>
        <p>已分配未送达 {snapshot.dispatch.assigned_unfinished_count} 单 · 待释放 {snapshot.dispatch.future_count} 单</p>
        <p>可用 {snapshot.dispatch.available_drone_count} 架 · 忙碌 {snapshot.dispatch.busy_drone_count} 架 · 故障停用 {snapshot.dispatch.unavailable_drone_count} 架</p>
        <p>平均到达到起飞 {min(snapshot.dispatch.average_start_wait_seconds)}（已起飞 {snapshot.dispatch.start_wait_sample_count} 单，含充电等待；未起飞不计）</p>
        <details><summary>已登记输入 · {snapshot.input_events?.length ?? 0} 条</summary>{snapshot.input_events?.map(e => <p key={e.sequence}>
          #{e.sequence} · {e.order_id}{e.priority ? (e.priority === 2 ? ' · 加急' : ' · 优先') : ''} · {e.release_at.toFixed(1)} 秒到达 · 截止 {e.deadline_at.toFixed(1)} 秒 · {snapshot.orders.some(o => o.id === e.order_id) ? '已到达' : snapshot.state === 'STOPPED' ? '未释放，运行已结束' : '待释放'}</p>)}</details>
      </section>}
      {snapshot.recovery && <p className="delivery-runtime-note" role="status">恢复协议：未到取货点才可重派 · 最多 {snapshot.recovery.max_reassignments} 次<br />
        任务尝试失败 {snapshot.metrics.attempt_failed_count ?? 0} 次 · 重派 {snapshot.metrics.reassigned_count ?? 0} 次 · 恢复后送达 {snapshot.metrics.recovered_delivered_count ?? 0} 单</p>}
      {!continuous && <details className="delivery-fleet-status"><summary>机队状态 · {snapshot.drones.length} 架</summary>
        <div className="delivery-runtime-fleet">{snapshot.drones.map(d => <span key={d.id}>
          <strong>{d.id}</strong><span>{d.phase}{d.fault_id ? ` · 故障 ${d.fault_id.slice(0, 8)}` : ''}</span><span>{d.order_id ? `阶段关联订单：${d.order_id}` : '无关联订单'}</span><em>{d.battery.toFixed(1)}%</em></span>)}</div>
        {!snapshot.drones.length && <p className="delivery-runtime-note">{frozen ? '没有可执行的任务，请核对未派出原因。' : '当前场景没有飞行器，请检查机队配置。'}</p>}
      </details>}
      {allowInputs && <>
      {!continuous && <details className="delivery-fault-setup"><summary>故障仿真 · {snapshot.faults?.length ?? 0} 条</summary>
        <p className="delivery-runtime-note">仅软件仿真。按仿真秒数触发，暂停时不会执行。建议先暂停安排故障，再继续运行；应急下降 30 秒是模型假设。</p>
        <form className="delivery-config" onSubmit={async event => {
          event.preventDefault()
          const [targetType, ...targetParts] = faultTarget.split(':')
          const targetId = targetParts.join(':')
          await mutate('faults', {
            kind: faultKind, at: faultAt,
            order_id: targetType === 'order' ? targetId : null,
            drone_id: targetType === 'drone' ? targetId : null,
          })
        }}>
          <label>模拟故障类型<select value={faultKind} onChange={event => setFaultKind(event.target.value as DeliveryFault['kind'])}>
            <option value="DRONE_FAILURE">飞行中无人机故障</option><option value="ROUTE_UNREACHABLE">起飞前路线不可达</option>
          </select></label>
          <label>故障目标<select required value={faultTarget} onChange={event => setFaultTarget(event.target.value)}>
            <option value="">请选择订单或无人机</option>
            <optgroup label="按订单">{snapshot.orders.filter(order => order.accepted).map(order => <option key={order.id} value={`order:${order.id}`}>{order.id} · {order.drone_id}</option>)}</optgroup>
            <optgroup label="按无人机">{snapshot.drones.map(drone => <option key={drone.id} value={`drone:${drone.id}`}>{drone.id}</option>)}</optgroup>
          </select></label>
          <label>触发时刻（仿真秒）<input required type="number" min={snapshot.time} max="100000000" step="any" value={faultAt} onChange={event => setFaultAt(Number(event.target.value))} /></label>
          <p className="delivery-runtime-note">当前 {snapshot.time.toFixed(1)} 秒。路线故障须不晚于目标起飞时刻；阶段不匹配会记录为跳过。</p>
          <button type="submit" disabled={busy || snapshot.state === 'STOPPED'}>安排模拟故障</button>
        </form>
        {snapshot.faults?.map(fault => <p className="delivery-runtime-note" key={fault.id}>
          {faultKindLabel[fault.kind]} · {fault.order_id ?? fault.drone_id} · {fault.at.toFixed(1)} 秒 · {faultStatusLabel[fault.status]}
          {fault.reason ? `：${fault.reason}` : ''}
        </p>)}
      </details>}
      <div hidden={tab !== 'new'}>
      <form className="delivery-config" onSubmit={async e => {
        e.preventDefault()
        try {
          if (business && !target) throw new Error('当前推演没有可用的取餐站')
          const body = { pickup: parsePoint(pickup), dropoff: business ? target.dropoff : parsePoint(dropoff), payload_kg: payload,
            deadline_minutes: deadline,
            ...(continuous ? { priority } : {}),
            ...(snapshot.dispatch_mode === 'rolling' ? { order_id: externalOrderId.trim() || undefined,
              release_at: releaseAt === '' ? undefined : Number(releaseAt), deadline_at: deadlineAt === '' ? undefined : Number(deadlineAt) } : {}) }
          const updated = await mutate('orders', body)
          if (updated) {
            setTab('orders')
            const newest = continuous ? updated.orders.find(order => order.id === updated.submitted?.order_id) : updated.orders.at(-1)
            if (newest?.accepted) onSelect(newest.id)
          }
        } catch (cause) { setError(cause instanceof Error ? cause.message : '坐标无效') }
      }}>
        <h2>新增配送订单</h2>
        <p className="delivery-runtime-note">{continuous && '新增订单只参与本次仿真。'}坐标相对城市中心，单位为米。向东为正、向北为正。</p>
        <label>取货点（东向,北向）<input required value={pickup} onChange={e => setPickup(e.target.value)} /></label>
        <button type="button" onClick={() => onRequestPoint('pickup')}>地图选择取货点</button>
        {business ? <label>已核对的取餐站<select required value={target?.order_id ?? ''} onChange={e => setTargetId(e.target.value)}>
          {destinations.map(event => <option key={event.order_id} value={event.order_id}>
            {linked?.sources.find(item => item.task === event.order_id)?.station ?? '送达点'} · {event.order_id}</option>)}
        </select></label> : <>
          <label>送货点（东向,北向）<input required value={dropoff} onChange={e => setDropoff(e.target.value)} /></label>
          <button type="button" onClick={() => onRequestPoint('dropoff')}>地图选择送货点</button>
        </>}
        {continuous && <label>新单优先级<select value={priority} onChange={e => setPriority(Number(e.target.value))}>
          <option value={0}>普通</option><option value={1}>优先</option><option value={2}>加急</option>
        </select></label>}
        <label>货物重量（千克）<input required type="number" min="0.1" max="100" step="0.1" value={payload} onChange={e => setPayload(Number(e.target.value))} /></label>
        <label>送达时限（分钟）<input required type="number" min="1" max="1440" value={deadline} onChange={e => setDeadline(Number(e.target.value))} /></label>
        {snapshot.dispatch_mode === 'rolling' && <>
          <label>订单编号（可选）<input maxLength={64} value={externalOrderId} onChange={e => setExternalOrderId(e.target.value)} /></label>
          <label>释放时刻（仿真秒，留空为当前）<input type="number" min="0" max="100000000" step="any" value={releaseAt} onChange={e => setReleaseAt(e.target.value)} /></label>
          <label>截止时刻（仿真秒，留空使用送达时限）<input type="number" min="0" max="100086400" step="any" value={deadlineAt} onChange={e => setDeadlineAt(e.target.value)} /></label>
          <p className="delivery-runtime-note">到达后等待空闲机，已飞任务不抢占。暂停时仅登记输入，继续后调度；过去的释放时刻会被拒绝。</p>
        </>}
        <button className="delivery-primary" type="submit" disabled={busy || !canDispatchDeliveryOrder(snapshot)}>{snapshot.dispatch_mode === 'rolling' ? '登记配送订单' : '提交订单并派单'}</button>
      </form>
      </div>
      {!continuous && <div hidden={tab !== 'airspace'}>
      <section>
        <h2>临时禁飞区与重规划</h2>
        <p className="delivery-runtime-note">移除区域并重规划成功后仍保持暂停，检查路线后再继续运行。</p>
        {snapshot.zones.map(zone => <p className="delivery-runtime-note" key={zone.id}>临时区域 {zone.x},{zone.y} · 边长 {zone.half * 2} 米
          <button type="button" disabled={busy || snapshot.state === 'STOPPED'} onClick={() => void mutate('zones', { ...zone, remove: true })}>移除并重规划</button></p>)}
        <form onSubmit={async e => {
          e.preventDefault()
          await mutate('zones', { x: zoneX, y: zoneY, half: zoneHalf })
        }}>
          <div className="delivery-fields"><label>中心东向（米）<input type="number" min="-10000" max="10000" required value={zoneX} onChange={e => setZoneX(Number(e.target.value))} /></label>
            <label>中心北向（米）<input type="number" min="-10000" max="10000" required value={zoneY} onChange={e => setZoneY(Number(e.target.value))} /></label></div>
          <label>半边长（米）<input type="number" min="10" max="2000" required value={zoneHalf} onChange={e => setZoneHalf(Number(e.target.value))} /></label>
          <div className="delivery-runtime-actions"><button type="button" onClick={() => onRequestPoint('zone')}>地图选择区域中心</button>
            <button type="submit" disabled={busy || snapshot.state === 'STOPPED'}>新增禁飞区并重规划</button></div>
        </form>
      </section>
      </div>}
      </>}
      <div hidden={tab !== 'orders'}>
      {pending && <div className="dispatch-brief"><strong>{pending.order_id} · {active ? '尚未到达' : '未释放'}</strong>
        {focusedSource && <span>{focusedSource.store} → {focusedSource.station}</span>}
        <span>到达时刻 {min(pending.release_at)} · 截止 {min(pending.deadline_at)}</span>
      </div>}
      {focused && <section className="delivery-selected-order" aria-label="选中配送订单详情">
        <header><h2>{focused.id}</h2><span className={`workspace-state ${(focused.accepted || focused.dispatch_status === 'WAITING') && phase !== '已失败' ? '' : 'is-blocked'}`}>{phase}</span></header>
        {focusedSource && <p className="delivery-runtime-note">{transit ? '上报位置' : focusedSource.store} → {focusedSource.station}
          {'changed' in focusedSource && focusedSource.changed === true && ' · 原单已变更，请返回调度台核对。'}</p>}
        {continuous ? <p className="delivery-order-aircraft">{focusedDevice?.device ?? focused.drone_id ?? phase}
          {focusedDevice && focusedDevice.device !== focusedDevice.alias && '（' + focusedDevice.alias + '）'}
          {job?.round && ` · 第 ${job.round} 趟`}{focusedDrone && job && jobHasOrder(job, focusedDrone.order_id) && ' · 设备' + focusedDrone.phase}</p>
          : <p className="delivery-order-aircraft">{focused.drone_id ?? (frozen ? '未派出' : '等待可行方案')}{focusedDrone ? ` · ${!frozen && snapshot.state === 'READY' ? '待执行' : focusedDrone.phase}` : ''}</p>}
        {job?.manifest && <div className="coord-manifest" role="group" aria-label="同趟订单">
          <strong>双单合送 · 合重 {Number(job.payload_kg.toFixed(3))} 千克</strong>
          {job.manifest.map((stop, index) => {
            const order = snapshot.orders.find(o => o.id === stop.id)
            const route = routeName(stop.id)
            return <button type="button" key={stop.id} aria-pressed={stop.id === focused.id} onClick={() => onSelect(stop.id)}>
              <strong>第 {index + 1} 站 · {stop.id}{route && ' · ' + route.station}</strong>
              <span>{order && deliveryOrderStatusLabel(order)} · 计划交付 {dispatchDuration(stop.delivered_at)} · {stop.payload_kg} 千克</span>
            </button>
          })}
        </div>}
        {!!job?.separation_seconds && <p className="delivery-runtime-note">错峰起飞 · 延后 {dispatchDuration(job.separation_seconds)}
          {job.separation_reason && ' · ' + job.separation_reason}</p>}
        {job?.review_reason && <p className="delivery-recovered-note">{job.review_reason}</p>}
        {(focused.manual_review || continuous?.coordinated && focused.outcome === 'FAILED') &&
          <p className="delivery-recovered-note">需人工复核 · 请在调度台核实设备与货物状态。</p>}
        {focused.reassigned_from && <p className="delivery-runtime-note">故障原机 {focused.reassigned_from} · {focused.drone_id ? '改派至 ' + focused.drone_id : '等待重新派单'}</p>}
        {focused.accepted && phase !== '已失败' && phase !== '已停止' && <div className={transit ? 'delivery-progress-stages is-transit' : 'delivery-progress-stages'} aria-label={`配送阶段：${phase}`}>
          {stages.map((label, index) => <span key={label} className={index < stage ? 'is-done' : index === stage ? 'is-current' : ''}><i />{index === 0 && phase === '待执行' ? transit ? '从途中继续' : '待执行' : label}</span>)}
        </div>}
        <dl className="delivery-order-metrics"><div><dt>{frozen ? '快照起预计用时' : '下单后预计送达'}</dt><dd>{min(focused.estimated_delivery_at === null ? null : focused.estimated_delivery_at - focused.created_at)}</dd></div>
          <div><dt>{frozen ? focused.deadline_at < 0 ? '快照时已超时' : '快照时剩余时限' : '送达时限'}</dt><dd>{min(frozen ? Math.abs(focused.deadline_at) : focused.deadline_at - focused.created_at)}</dd></div>
          <div><dt>{frozen ? '仿真剩余电量' : '当前剩余电量'}</dt><dd>{focusedDrone ? `${focusedDrone.battery.toFixed(1)}%` : '—'}</dd></div>
          <div><dt>货物重量</dt><dd>{focused.payload_kg} 千克</dd></div></dl>
        <div className="delivery-dispatch-reason"><h3>为什么这样派单？</h3><p>{focused.explanation}</p></div>
        <OrderRecovery order={focused} />
        {snapshot.dispatch && <p className="delivery-runtime-note">{focused.dispatch_status === 'WAITING'
          ? `已等待 ${(snapshot.dispatch.waiting_seconds_by_order[focused.id] ?? 0).toFixed(1)} 仿真秒`
          : `到达到实际起飞：${focused.start_wait_seconds == null ? '尚未起飞／不可计算' : `${focused.start_wait_seconds.toFixed(1)} 秒`}`}</p>}
        {focused.candidates.length > 0 && <details className="delivery-candidate-details"><summary>查看派单时的候选评估</summary>{focused.candidates.map(candidate => <p key={candidate.drone_id}>{candidate.drone_id}：{candidate.reason}</p>)}</details>}
        {job && <p className="delivery-runtime-note">{frozen ? '快照至送达' : job.manifest ? '合送全趟往返' : '往返'} {(job.distance_m / 1000).toFixed(2)} 公里</p>}
        {continuous && job && <p className="delivery-runtime-note">
          {snapshot.time >= job.return_at ? '已返站' : snapshot.state === 'STOPPED' ? '未返站' : '预计返站'} · 仿真 {min(job.return_at)}<br />
          起飞 {job.battery_before.toFixed(1)}%{deliveryBattery != null && ' → 本单送达 ' + deliveryBattery.toFixed(1) + '%'} → 返站 {job.battery_after.toFixed(1)}%
        </p>}
      </section>}
      {!snapshot.orders.length && !pending && !pendingSync?.length && <div className="delivery-empty"><strong>机队已就绪，等待第一单</strong><p>新增取送货任务，查看派单原因与航线。</p></div>}
      {allowInputs && <button type="button" className="delivery-primary" disabled={snapshot.state === 'STOPPED' || snapshot.blocked} onClick={() => setTab('new')}>新增配送订单</button>}
      <section className="delivery-orders"><h2>订单与派单解释</h2>
        {pendingSync?.map(input => <div className="delivery-runtime-order" key={input.order_id}>
          <button type="button" aria-pressed={selectedId === input.order_id} onClick={() => onSelect(input.order_id)}>
            <span><strong>{input.order_id}</strong><em>{active ? '已同步 · 待释放' : '已同步 · 未释放'}</em></span>
            <span>{synced.get(input.order_id)?.store} → {synced.get(input.order_id)?.station}</span>
            <span>到达时刻 {min(input.release_at)} · 截止 {min(input.deadline_at)}</span>
          </button>
        </div>)}
        {[...snapshot.orders].reverse().map(order => <div className="delivery-runtime-order" key={order.id}>
          <button type="button" aria-pressed={focused?.id === order.id} onClick={() => onSelect(order.id)}>
            <span><strong>{order.id}</strong><em>{!frozen && snapshot.state === 'READY' && order.accepted ? '待执行' : deliveryOrderStatusLabel(order)}</em></span>
            <span>{linked?.devices?.find(device => device.alias === order.drone_id)?.device ?? order.drone_id ?? '暂无可用机体'} · {order.payload_kg} 千克
              {synced.has(order.id) && ' · 业务同步'}{pooled.has(order.id) && ' · 双单合送'}
              {order.manual_review ? ' · 需人工复核' : order.reassigned_from && ' · 故障改派'}</span>
            {order.estimated_delivery_at !== null && <span>预计仿真 {min(order.estimated_delivery_at)} 送达 · {frozen && order.deadline_at < 0 ? '快照时已超时 ' + min(-order.deadline_at) : '时限 ' + min(order.deadline_at)}</span>}
          </button>
        </div>)}
      </section>
      </div>
      <section hidden={tab !== 'events'} className="delivery-runtime-events"><h2>运行事件 <small>最近 200 条</small></h2>
        {!snapshot.events.length && <p>暂无事件。启动运行或提交订单后，调度与配送消息会显示在这里。</p>}
        {[...snapshot.events].reverse().map(event => <p key={event.id}><time>{min(event.time)}</time> {event.message}</p>)}
      </section>
      <div className="delivery-scene-actions"><button type="button" disabled={busy} onClick={async () => {
          try {
            const documentData = await session.exportScene()
            if (!documentData) return
            const url = URL.createObjectURL(new Blob([JSON.stringify(documentData, null, 2)], { type: 'application/json' }))
            const link = document.createElement('a'); link.href = url; link.download = `配送场景-${snapshot.id.slice(0, 8)}.json`; link.click()
            window.setTimeout(() => URL.revokeObjectURL(url), 1000)
          } catch (cause) { setError(cause instanceof Error ? cause.message : '场景导出失败') }
        }}>导出场景文件</button><button type="button" onClick={() => {
          setTab(tab === 'settings' ? 'orders' : 'settings')
          window.requestAnimationFrame(() => document.querySelector('.delivery-sidebar')?.scrollTo({ top: 0 }))
        }}>运行设置</button></div>
    </>}
  </div>
}
