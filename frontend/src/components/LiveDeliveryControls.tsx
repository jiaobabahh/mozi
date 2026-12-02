import { useCallback, useEffect, useRef, useState } from 'react'
import { requestJson } from '../services/api'
import type { DeliveryPlan } from '../services/deliveryPlayback'
import { DeliveryHistory } from './DeliveryHistory'
import { OrderRecovery } from './OrderRecovery'
import { faultKindLabel, faultStatusLabel, deliveryOrderStatusLabel, type DeliveryFault } from '../services/deliveryRuntime'
import { isDeliverySnapshot, deliveryRunStateLabel, shouldPollDelivery, deliveryFleetSummary, canDispatchDeliveryOrder, type DeliveryRunSnapshot, type DeliveryMapPick, type DeliveryPickKind } from '../services/deliveryRuntime'

interface Props {
  restoreSavedRun?: boolean
  config: { city_id: string; seed: number; order_count: number; lon?: number; lat?: number }
  onFrame: (frame: DeliveryRunSnapshot) => void
  onSelect: (id: string) => void
  selectedId: string | null
  registerMapPicker: (handler: ((point: DeliveryMapPick) => void) | null) => void
  onRequestPoint: (kind: DeliveryPickKind) => void
}
const min = (seconds: number | null) => seconds === null ? '—' : `${(seconds / 60).toFixed(1)} 分钟`
const storageKey = 'mozi-delivery-run'
const savedTime = (value: string) => {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '时间未知' : date.toLocaleString('zh-CN', { hour12: false })
}

export function LiveDeliveryControls({ config, onFrame, onSelect, selectedId, registerMapPicker, onRequestPoint, restoreSavedRun = true }: Props) {
  const [runId, setRunId] = useState(() => restoreSavedRun ? sessionStorage.getItem(storageKey) : null)
  const [snapshot, setSnapshot] = useState<DeliveryRunSnapshot | null>(null)
  const [strategy, setStrategy] = useState<
    'shortest' | 'nearest' | 'distance_eta'
  >('shortest')
  const [dispatchMode, setDispatchMode] = useState<'reserved' | 'rolling'>('rolling')
  const [recoveryEnabled, setRecoveryEnabled] = useState(true)
  const [releaseAt, setReleaseAt] = useState(''), [deadlineAt, setDeadlineAt] = useState(''), [externalOrderId, setExternalOrderId] = useState('')
  const [currentPlan, setCurrentPlan] = useState<DeliveryPlan | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [deadline, setDeadline] = useState(60)
  const [pickup, setPickup] = useState('-3400,100')
  const [dropoff, setDropoff] = useState('-3200,500')
  const [payload, setPayload] = useState(1)
  const [refresh, setRefresh] = useState(0)
  const [historyRefresh, setHistoryRefresh] = useState(0)
  const [replayOpen, setReplayOpen] = useState(false)
  const [tab, setTab] = useState<'orders' | 'new' | 'airspace' | 'events' | 'settings'>('orders')
  const [faultKind, setFaultKind] = useState<DeliveryFault['kind']>('DRONE_FAILURE')
  const [faultTarget, setFaultTarget] = useState('')
  const [faultAt, setFaultAt] = useState(10)
  const faultKey = useRef(crypto.randomUUID())
  const lastSnapshot = useRef<DeliveryRunSnapshot | null>(null)
  const [zoneX, setZoneX] = useState(-3300), [zoneY, setZoneY] = useState(300), [zoneHalf, setZoneHalf] = useState(60)
  const revision = useRef(-1)
  const poll = useRef<AbortController | null>(null)
  const pollTimer = useRef<number | undefined>(undefined)
  const mutation = useRef<AbortController | null>(null)
  const operation = useRef(false)
  const createKey = useRef(crypto.randomUUID())
  const orderKey = useRef(crypto.randomUUID())
  const zoneKey = useRef(crypto.randomUUID())
  const importKey = useRef(crypto.randomUUID())
  const alive = useRef(true)
  const currentRunId = useRef(runId)

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; window.clearTimeout(pollTimer.current); poll.current?.abort(); mutation.current?.abort() }
  }, [])

  const handleMapPick = useCallback((mapPick: DeliveryMapPick) => {
    const text = `${mapPick.x.toFixed(1)},${mapPick.y.toFixed(1)}`
    if (mapPick.kind === 'pickup') setPickup(text)
    else if (mapPick.kind === 'dropoff') setDropoff(text)
    else { setZoneX(Number(mapPick.x.toFixed(1))); setZoneY(Number(mapPick.y.toFixed(1))) }
    setTab(mapPick.kind === 'zone' ? 'airspace' : 'new')
  }, [])
  useEffect(() => {
    registerMapPicker(handleMapPick)
    return () => registerMapPicker(null)
  }, [registerMapPicker, handleMapPick])

  const acceptSnapshot = useCallback((result: DeliveryRunSnapshot) => {
    const changed = currentRunId.current !== result.id
    if (changed) {
      if (!result.plan) throw new Error('缺少该运行的完整航线，请重新打开')
      poll.current?.abort()
      revision.current = -1
      lastSnapshot.current = null
      setCurrentPlan(null)
      orderKey.current = crypto.randomUUID()
      zoneKey.current = crypto.randomUUID()
      faultKey.current = crypto.randomUUID()
      setFaultTarget(''); setFaultAt(10)
      currentRunId.current = result.id
      sessionStorage.setItem(storageKey, result.id)
      setRunId(result.id)
      setTab(result.blocked ? 'airspace' : 'orders')
      onSelect(result.plan.optimized.jobs[0]?.id ?? '')
      window.requestAnimationFrame(() => document.querySelector('.delivery-sidebar')?.scrollTo({ top: 0 }))
    }
    revision.current = result.revision
    if (result.blocked && !lastSnapshot.current?.blocked) setTab('airspace')
    lastSnapshot.current = result
    if (!shouldPollDelivery(result)) {
      window.clearTimeout(pollTimer.current)
      pollTimer.current = undefined
      poll.current?.abort()
    }
    if (result.plan) setCurrentPlan(result.plan)
    setSnapshot(result)
    onFrame(result)
  }, [onFrame, onSelect])

  useEffect(() => {
    if (!runId || replayOpen || (lastSnapshot.current?.id === runId && !shouldPollDelivery(lastSnapshot.current))) return
    let disposed = false
    const receive = async () => {
      if (operation.current) {
        if (shouldPollDelivery(lastSnapshot.current)) pollTimer.current = window.setTimeout(receive, 500)
        return
      }
      const controller = new AbortController()
      poll.current = controller
      try {
        const result = await requestJson(`/api/delivery/runs/${runId}?revision=${revision.current}`, { signal: controller.signal })
        if (!disposed && !controller.signal.aborted && currentRunId.current === runId) {
          if (!isDeliverySnapshot(result)) throw new Error('运行状态格式不正确')
          if (result.id !== runId) throw new Error('返回的运行实例不匹配，请重新打开')
          acceptSnapshot(result); setError(null)
        }
      } catch (cause) {
        if (!disposed && !controller.signal.aborted) setError(cause instanceof Error ? cause.message : '状态刷新失败')
      } finally {
        if (!disposed && shouldPollDelivery(lastSnapshot.current)) pollTimer.current = window.setTimeout(receive, 500)
      }
    }
    void receive()
    return () => { disposed = true; window.clearTimeout(pollTimer.current); poll.current?.abort() }
  }, [runId, refresh, acceptSnapshot, replayOpen])

  const mutate = async (path: string, body: unknown): Promise<boolean> => {
    if (operation.current || replayOpen) return false
    operation.current = true
    poll.current?.abort()
    const controller = new AbortController(); mutation.current = controller
    setBusy(true); setError(null)
    try {
      const result = await requestJson(path, { method: 'POST', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      if (!isDeliverySnapshot(result)) throw new Error('运行状态格式不正确')
      if (!alive.current || controller.signal.aborted) return false
      acceptSnapshot(result)
      setHistoryRefresh(value => value + 1)
      return true
    } catch (cause) {
      if (alive.current && !controller.signal.aborted) setError(cause instanceof Error ? cause.message : '操作失败，请刷新状态后确认结果')
      return false
    } finally {
      operation.current = false
      if (alive.current) setBusy(false)
    }
  }

  const openRun = async (id: string) => {
    if (operation.current) return
    operation.current = true
    poll.current?.abort()
    const controller = new AbortController(); mutation.current = controller
    setBusy(true); setError(null)
    try {
      const result = await requestJson(`/api/delivery/runs/${encodeURIComponent(id)}`, { signal: controller.signal })
      if (!isDeliverySnapshot(result) || result.id !== id || !result.plan) throw new Error('运行实例或航线格式不正确')
      if (!alive.current || controller.signal.aborted) return
      acceptSnapshot(result)
      setTab(result.blocked ? 'airspace' : 'orders')
    } catch (cause) {
      if (alive.current && !controller.signal.aborted) setError(cause instanceof Error ? cause.message : '打开运行失败')
    } finally {
      operation.current = false
      if (alive.current) setBusy(false)
    }
  }

  const control = (action: string, speed?: number) => void mutate(`/api/delivery/runs/${runId}/control`, { action, speed })
  const active = snapshot && snapshot.state !== 'STOPPED'
  const fleet = snapshot ? deliveryFleetSummary(snapshot) : null
  const mustPauseToCreate = snapshot?.state === 'RUNNING'
  const focused = snapshot?.orders.find(order => order.id === selectedId) ?? snapshot?.orders.at(-1)
  const focusedDrone = snapshot?.drones.find(drone => drone.id === focused?.drone_id)
  const job = currentPlan?.optimized.jobs.find(job => job.id === focused?.id)
  const phase = snapshot?.state === 'READY' && focused?.accepted ? '待执行' : focused?.state
  const stage = !focused?.accepted ? -1 : phase === '已送达' ? 3
    : phase === '配送中' || phase === '交付中' ? 2 : phase === '取货中' ? 1 : 0
  const parsePoint = (text: string): [number, number] => {
    const values = text.split(/[,，]/).map(v => Number(v.trim()))
    if (values.length !== 2 || text.split(/[,，]/).some(v => !v.trim()) || values.some(v => !Number.isFinite(v) || Math.abs(v) > 10000)) throw new Error('请输入两个米制坐标，例如 -3400,100，范围为 ±10000 米')
    return [values[0], values[1]]
  }

  return <div className="delivery-live-controls">
    <details open={!active || tab === 'settings'} className="delivery-run-setup"><summary>创建、导入与运行设置</summary><section>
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
        if (await mutate('/api/delivery/runs', {
          ...config,
          strategy,
          dispatch_mode: dispatchMode,
          recovery_enabled: dispatchMode === 'rolling' && recoveryEnabled,
          deadline_minutes: deadline,
          request_id: createKey.current
        })) {
          createKey.current = crypto.randomUUID()
        }
      }}>创建运行实例</button>
      <p className="delivery-runtime-note">使用上方城市与初始订单设置。{mustPauseToCreate ? '请先暂停当前运行，再创建或导入新运行。' : '新建会保留当前记录，可从“历史运行”再次打开。'}</p>
      <label>导入场景文件（JSON，新建运行）<input type="file" accept="application/json,.json" disabled={busy || mustPauseToCreate} onChange={async e => {
        const file = e.target.files?.[0]
        e.target.value = ''
        if (!file) return
        if (file.size > 2_000_000) { setError('场景文件不能超过 2 MB'); return }
        try {
          const scene: unknown = JSON.parse(await file.text())
          if (await mutate('/api/delivery/scenes/import', { scene, request_id: importKey.current })) importKey.current = crypto.randomUUID()
        } catch { setError('场景文件不是有效的 JSON') }
      }} /></label>
      {runId && !snapshot && <button type="button" disabled={busy} onClick={() => {
        poll.current?.abort(); currentRunId.current = null; lastSnapshot.current = null
        sessionStorage.removeItem(storageKey); setRunId(null); setCurrentPlan(null); revision.current = -1; setError(null)
      }}>清除失效实例引用</button>}
    </section></details>
    <DeliveryHistory refreshToken={historyRefresh} currentRunId={runId} disabled={busy} onOpenLive={openRun} onReplayActive={setReplayOpen} />
    {error && <div className="delivery-error" role="alert">{error}<button type="button" disabled={busy} onClick={() => setRefresh(v => v + 1)}>刷新运行状态</button></div>}
    {snapshot && <>
      <section aria-label="配送运行状态">
        <h2>配送运行 <span className={`workspace-state is-${snapshot.blocked ? 'blocked' : snapshot.state.toLowerCase()}`}>{deliveryRunStateLabel(snapshot)}</span></h2>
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
        <p className="delivery-runtime-note">已送达 {snapshot.metrics.delivered} / 已受理 {snapshot.metrics.accepted} · 未派出 {snapshot.metrics.rejected}</p>
        <p className="delivery-runtime-note">失败 {snapshot.metrics.failed ?? 0} · 准时送达 {snapshot.metrics.on_time} · 迟到送达 {snapshot.metrics.late_delivered ?? 0}（仍计入已送达）</p>
        {snapshot.state === 'STOPPED' && <div role="status" aria-label="本次运行摘要">
          <p className="delivery-runtime-note"><strong>{deliveryRunStateLabel(snapshot)}</strong> · 本次仿真 {min(snapshot.time)}。
            已送达 {snapshot.metrics.delivered} 单，未派出 {snapshot.metrics.rejected} 单，失败 {snapshot.metrics.failed ?? 0} 单，
            未送达 {Math.max(0, snapshot.metrics.accepted - snapshot.metrics.delivered - (snapshot.metrics.failed ?? 0))} 单。</p>
          <p className="delivery-runtime-note">{snapshot.end_reason === 'COMPLETED'
            ? '订单已处理且全部飞行任务已结束，仿真时间已冻结。新的订单请创建新运行。'
            : snapshot.end_reason === 'MANUAL' ? '运行由手动结束，未完成订单不会计入已送达。'
              : '此历史记录未保存结束原因，不能据此判断全部配送完成。'}</p>
        </div>}
        <p className="delivery-runtime-note delivery-save-state">{snapshot.persistence
          ? `已保存 · ${savedTime(snapshot.persistence.saved_at)}` : '尚未收到保存确认'}
          <button type="button" disabled={busy} onClick={() => void mutate(`/api/delivery/runs/${runId}/save`, {})}>立即保存</button></p>
        {snapshot.persistence?.recovered_at && snapshot.state === 'PAUSED' && <p className="delivery-recovered-note" role="status">已从最近保存时刻恢复，停机期间未推进仿真。请检查后点击“继续运行”。</p>}
        <p className="delivery-runtime-note">离开页面不会暂停运行，请使用“暂停运行”或“结束运行”。</p>
      </section>
      <button type="button" className="delivery-event-preview" onClick={() => setTab('events')} aria-label="查看运行事件">
        <span>最新事件 <small>{snapshot.events.length ? min(snapshot.events.at(-1)!.time) : '等待运行'}</small></span>
        <strong>{snapshot.events.at(-1)?.message ?? '尚无事件，启动配送后查看调度与执行过程。'}</strong>
      </button>
      {snapshot.blocked && <div className="delivery-risk-banner" role="alert"><strong>航线受阻，运行已暂停</strong><p>当前区域无法满足安全航线或返站储备要求，请处理临时禁飞区后重规划。</p>
        {snapshot.zones.length === 1 ? <button type="button" disabled={busy} onClick={() => void mutate(`/api/delivery/runs/${runId}/zones`, { ...snapshot.zones[0], remove: true })}>移除区域并重规划</button>
          : <button type="button" onClick={() => setTab('airspace')}>处理禁飞区</button>}</div>}
      <nav className="delivery-detail-tabs" aria-label="配送详情视图">
        {([['orders', '订单'], ['new', '新增'], ['airspace', '空域'], ['events', '事件'], ['settings', '设置']] as const).map(([key, label]) =>
          <button type="button" key={key} aria-pressed={tab === key} onClick={() => setTab(key)}>{label}{key === 'airspace' && snapshot.zones.length ? ` ${snapshot.zones.length}` : ''}</button>)}
      </nav>
      <div hidden={tab !== 'settings'} className="delivery-run-settings">
        <p className="delivery-runtime-note">平均送达 {min(snapshot.metrics.average_delivery_seconds)} · P95 {min(snapshot.metrics.p95_delivery_seconds)}</p>
        {(snapshot.stations?.length ?? 0) > 0 && (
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
      {fleet && <div className="delivery-runtime-note" role="status" aria-label="多机调度概况">
        <p>在途 {fleet.active}（返站 {fleet.returning}） · 空闲 {fleet.idle} · 预约／充电 {fleet.reserved} · 不可用 {fleet.unavailable}{fleet.unknown ? ` · 状态未知 ${fleet.unknown}` : ''}</p>
        <p>待起飞 {fleet.waitingOrders} 单 · 配送中 {fleet.executingOrders} 单 · 待分配 {fleet.unassignedOrders} 单{fleet.pendingReleases ? ` · 待释放 ${fleet.pendingReleases} 单` : ''}</p>
        {snapshot.state === 'PAUSED' && <p>{snapshot.dispatch_mode === 'rolling' ? '位置及调度已冻结；可以登记输入，继续后到达并调度。' : '位置及阶段已冻结，暂停期间不派单；继续运行后可提交订单。'}</p>}
      </div>}
      {snapshot.dispatch && <section aria-label="滚动调度状态" className="delivery-runtime-note">
        <h3>滚动调度 · 等待 {snapshot.dispatch.waiting_count} 单</h3>
        <p>已分配未送达 {snapshot.dispatch.assigned_unfinished_count} 单 · 待释放 {snapshot.dispatch.future_count} 单</p>
        <p>可用 {snapshot.dispatch.available_drone_count} 架 · 忙碌 {snapshot.dispatch.busy_drone_count} 架 · 故障停用 {snapshot.dispatch.unavailable_drone_count} 架</p>
        <p>平均到达到起飞 {min(snapshot.dispatch.average_start_wait_seconds)}（已起飞 {snapshot.dispatch.start_wait_sample_count} 单，含充电等待；未起飞不计）</p>
        <details><summary>已登记输入 · {snapshot.input_events?.length ?? 0} 条</summary>{snapshot.input_events?.map(e => <p key={e.sequence}>
          #{e.sequence} · {e.order_id} · {e.release_at.toFixed(1)} 秒到达 · 截止 {e.deadline_at.toFixed(1)} 秒 · {snapshot.orders.some(o => o.id === e.order_id) ? '已到达' : snapshot.state === 'STOPPED' ? '未释放，运行已结束' : '待释放'}</p>)}</details>
      </section>}
      {snapshot.recovery && <p className="delivery-runtime-note" role="status">恢复协议：未到取货点才可重派 · 最多 {snapshot.recovery.max_reassignments} 次<br />
        任务尝试失败 {snapshot.metrics.attempt_failed_count ?? 0} 次 · 重派 {snapshot.metrics.reassigned_count ?? 0} 次 · 恢复后送达 {snapshot.metrics.recovered_delivered_count ?? 0} 单</p>}
      <details className="delivery-fleet-status"><summary>机队状态 · {snapshot.drones.length} 架</summary>
        <div className="delivery-runtime-fleet">{snapshot.drones.map(d => <span key={d.id}>
          <strong>{d.id}</strong><span>{d.phase}{d.fault_id ? ` · 故障 ${d.fault_id.slice(0, 8)}` : ''}</span><span>{d.order_id ? `阶段关联订单：${d.order_id}` : '无关联订单'}</span><em>{d.battery.toFixed(1)}%</em></span>)}</div>
        {!snapshot.drones.length && <p className="delivery-runtime-note">当前场景没有飞行器，请检查机队配置。</p>}
      </details>
      <details className="delivery-fault-setup"><summary>故障仿真 · {snapshot.faults?.length ?? 0} 条</summary>
        <p className="delivery-runtime-note">仅软件仿真。按仿真秒数触发，暂停时不会执行。建议先暂停安排故障，再继续运行；应急下降 30 秒是模型假设。</p>
        <form className="delivery-config" onSubmit={async event => {
          event.preventDefault()
          const [targetType, ...targetParts] = faultTarget.split(':')
          const targetId = targetParts.join(':')
          if (await mutate(`/api/delivery/runs/${runId}/faults`, {
            id: faultKey.current, kind: faultKind, at: faultAt,
            order_id: targetType === 'order' ? targetId : null,
            drone_id: targetType === 'drone' ? targetId : null,
          })) faultKey.current = crypto.randomUUID()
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
      </details>
      <div hidden={tab !== 'new'}>
      <form className="delivery-config" onSubmit={async e => {
        e.preventDefault()
        try {
          const body = { pickup: parsePoint(pickup), dropoff: parsePoint(dropoff), payload_kg: payload,
            deadline_minutes: deadline, request_id: orderKey.current,
            ...(snapshot.dispatch_mode === 'rolling' ? { order_id: externalOrderId.trim() || undefined,
              release_at: releaseAt === '' ? undefined : Number(releaseAt), deadline_at: deadlineAt === '' ? undefined : Number(deadlineAt) } : {}) }
          if (await mutate(`/api/delivery/runs/${runId}/orders`, body)) {
            orderKey.current = crypto.randomUUID(); setTab('orders')
            const newest = lastSnapshot.current?.orders.at(-1)
            if (newest?.accepted) onSelect(newest.id)
          }
        } catch (cause) { setError(cause instanceof Error ? cause.message : '坐标无效') }
      }}>
        <h2>新增配送订单</h2>
        <p className="delivery-runtime-note">坐标相对城市中心，单位为米：向东为正、向北为正；默认值位于西侧站点附近。</p>
        <label>取货点（东向,北向）<input required value={pickup} onChange={e => setPickup(e.target.value)} /></label>
        <button type="button" onClick={() => onRequestPoint('pickup')}>地图选择取货点</button>
        <label>送货点（东向,北向）<input required value={dropoff} onChange={e => setDropoff(e.target.value)} /></label>
        <button type="button" onClick={() => onRequestPoint('dropoff')}>地图选择送货点</button>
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
      <div hidden={tab !== 'airspace'}>
      <section>
        <h2>临时禁飞区与重规划</h2>
        <p className="delivery-runtime-note">移除区域并重规划成功后仍保持暂停，检查路线后再继续运行。</p>
        {snapshot.zones.map(zone => <p className="delivery-runtime-note" key={zone.id}>临时区域 {zone.x},{zone.y} · 边长 {zone.half * 2} 米
          <button type="button" disabled={busy || snapshot.state === 'STOPPED'} onClick={() => void mutate(`/api/delivery/runs/${runId}/zones`, { ...zone, remove: true })}>移除并重规划</button></p>)}
        <form onSubmit={async e => {
          e.preventDefault()
          if (await mutate(`/api/delivery/runs/${runId}/zones`, { id: zoneKey.current, x: zoneX, y: zoneY, half: zoneHalf })) zoneKey.current = crypto.randomUUID()
        }}>
          <div className="delivery-fields"><label>中心东向（米）<input type="number" min="-10000" max="10000" required value={zoneX} onChange={e => setZoneX(Number(e.target.value))} /></label>
            <label>中心北向（米）<input type="number" min="-10000" max="10000" required value={zoneY} onChange={e => setZoneY(Number(e.target.value))} /></label></div>
          <label>半边长（米）<input type="number" min="10" max="2000" required value={zoneHalf} onChange={e => setZoneHalf(Number(e.target.value))} /></label>
          <div className="delivery-runtime-actions"><button type="button" onClick={() => onRequestPoint('zone')}>地图选择区域中心</button>
            <button type="submit" disabled={busy || snapshot.state === 'STOPPED'}>新增禁飞区并重规划</button></div>
        </form>
      </section>
      </div>
      <div hidden={tab !== 'orders'}>
      {focused && <section className="delivery-selected-order" aria-label="选中配送订单详情">
        <header><h2>{focused.id}</h2><span className={`workspace-state ${(focused.accepted || focused.dispatch_status === 'WAITING') && phase !== '已失败' ? '' : 'is-blocked'}`}>{phase}</span></header>
        <p className="delivery-order-aircraft">{focused.drone_id ?? '等待可行方案'}{focusedDrone ? ` · ${snapshot.state === 'READY' ? '待执行' : focusedDrone.phase}` : ''}</p>
        {focused.accepted && phase !== '已失败' && phase !== '已停止' && <div className="delivery-progress-stages" aria-label={`配送阶段：${phase}`}>
          {['前往取货', '取货中', '配送中', '已送达'].map((label, index) => <span key={label} className={index < stage ? 'is-done' : index === stage ? 'is-current' : ''}><i />{index === 0 && phase === '待执行' ? '待执行' : label}</span>)}
        </div>}
        <dl className="delivery-order-metrics"><div><dt>下单后预计送达</dt><dd>{min(focused.estimated_delivery_at === null ? null : focused.estimated_delivery_at - focused.created_at)}</dd></div>
          <div><dt>送达时限</dt><dd>{min(focused.deadline_at - focused.created_at)}</dd></div>
          <div><dt>当前剩余电量</dt><dd>{focusedDrone ? `${focusedDrone.battery.toFixed(1)}%` : '—'}</dd></div>
          <div><dt>货物重量</dt><dd>{focused.payload_kg} 千克</dd></div></dl>
        <div className="delivery-dispatch-reason"><h3>为什么这样派单？</h3><p>{focused.explanation}</p></div>
        <OrderRecovery order={focused} />
        {snapshot.dispatch && <p className="delivery-runtime-note">{focused.dispatch_status === 'WAITING'
          ? `已等待 ${(snapshot.dispatch.waiting_seconds_by_order[focused.id] ?? 0).toFixed(1)} 仿真秒`
          : `到达到实际起飞：${focused.start_wait_seconds == null ? '尚未起飞／不可计算' : `${focused.start_wait_seconds.toFixed(1)} 秒`}`}</p>}
        <details className="delivery-candidate-details"><summary>查看派单时的候选评估</summary>{focused.candidates.map(candidate => <p key={candidate.drone_id}>{candidate.drone_id}：{candidate.reason}</p>)}</details>
        {job && <p className="delivery-runtime-note">往返 {(job.distance_m / 1000).toFixed(2)} 公里</p>}
      </section>}
      {!snapshot.orders.length && <div className="delivery-empty"><strong>机队已就绪，等待第一单</strong><p>新增取送货任务，查看派单原因与航线。</p></div>}
      <button type="button" className="delivery-primary" disabled={snapshot.state === 'STOPPED' || snapshot.blocked} onClick={() => setTab('new')}>新增配送订单</button>
      <section className="delivery-orders"><h2>订单与派单解释</h2>
        {[...snapshot.orders].reverse().map(order => <div className="delivery-runtime-order" key={order.id}>
          <button type="button" aria-pressed={focused?.id === order.id} onClick={() => onSelect(order.id)}>
            <span><strong>{order.id}</strong><em>{snapshot.state === 'READY' && order.accepted ? '待执行' : deliveryOrderStatusLabel(order)}</em></span>
            <span>{order.drone_id ?? '暂无可用机体'} · {order.payload_kg} 千克</span>
            {order.estimated_delivery_at !== null && <span>预计仿真 {min(order.estimated_delivery_at)} 送达 · 时限 {min(order.deadline_at)}</span>}
          </button>
        </div>)}
      </section>
      </div>
      <section hidden={tab !== 'events'} className="delivery-runtime-events"><h2>运行事件 <small>最近 200 条</small></h2>
        {!snapshot.events.length && <p>暂无事件。启动运行或提交订单后，调度与配送消息会显示在这里。</p>}
        {[...snapshot.events].reverse().map(event => <p key={event.id}><time>{min(event.time)}</time> {event.message}</p>)}
      </section>
      <div className="delivery-scene-actions"><button type="button" onClick={async () => {
          try {
            const documentData = await requestJson(`/api/delivery/runs/${runId}/export`)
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
