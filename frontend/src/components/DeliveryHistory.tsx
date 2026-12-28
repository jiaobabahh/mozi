import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { requestJson } from '../services/api'
import { CoordinationMetrics } from './CoordinationPanel'
import { OptimizationComparison } from './CityAirwaysPanel'
import { deliveryOrderStatusLabel, deliveryRunStateLabel, faultKindLabel, faultStatusLabel } from '../services/deliveryRuntime'
import { historyAlgorithmLabel, historyTime, isExperimentHistoryList, isExperimentHistoryDetail,
  type ExperimentHistoryDetail, type ExperimentHistoryList } from '../services/deliveryHistory'
import { ExperimentExport } from './ExperimentExport'

// Defer the separate replay map, trail builder and conflict analysis until
// requested. Even a failed chunk load must let the user resume live polling.
const HistoryReplay = lazy(() => import('./HistoryReplay').then(module => ({ default: module.HistoryReplay }),
  () => ({ default: ({ onClose }: { runId: string; onClose: () => void }) => <p role="alert">回放组件加载失败，请刷新页面后重试。
    <button type="button" onClick={onClose}>退出回放</button></p> })))

interface Props { refreshToken: number; currentRunId: string | null; disabled: boolean; onOpenLive: (id: string) => Promise<void>; onReplayActive: (active: boolean) => void }
const seconds = (value: number | null) => value === null ? '—' : `${value.toFixed(1)} 秒`

export function DeliveryHistory({ refreshToken, currentRunId, disabled, onOpenLive, onReplayActive }: Props) {
  const [open, setOpen] = useState(false)
  const [offset, setOffset] = useState(0)
  const [refresh, setRefresh] = useState(0)
  const [list, setList] = useState<ExperimentHistoryList | null>(null)
  const [listBusy, setListBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<ExperimentHistoryDetail | null>(null)
  const [detailBusy, setDetailBusy] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [replayId, setReplayId] = useState<string | null>(null)
  const closeReplay = useCallback(() => { setReplayId(null); onReplayActive(false) }, [onReplayActive])
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const load = async () => {
      setListBusy(true); setError(null)
      try {
        const result = await requestJson(`/api/delivery/history?limit=20&offset=${offset}`, { signal: controller.signal })
        if (!isExperimentHistoryList(result)) throw new Error('实验历史格式不正确')
        if (!controller.signal.aborted) setList(result)
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : '读取历史失败')
      } finally { if (!controller.signal.aborted) setListBusy(false) }
    }
    void load()
    return () => controller.abort()
  }, [open, offset, refresh, refreshToken])
  useEffect(() => {
    if (!open || !selectedId) return
    const controller = new AbortController()
    const load = async () => {
      setDetailBusy(true); setDetailError(null)
      try {
        const result = await requestJson(`/api/delivery/history/${encodeURIComponent(selectedId)}`, { signal: controller.signal })
        if (!isExperimentHistoryDetail(result)) throw new Error('实验详情格式不正确')
        if (!controller.signal.aborted) setDetail(result)
      } catch (cause) {
        if (!controller.signal.aborted) setDetailError(cause instanceof Error ? cause.message : '读取详情失败')
      } finally { if (!controller.signal.aborted) setDetailBusy(false) }
    }
    void load()
    return () => controller.abort()
  }, [open, selectedId, refresh])
  return <details className="delivery-run-history" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>历史实验存档{list ? ` · ${list.total}` : ''}</summary>
    <p className="delivery-runtime-note">只读查看最近保存的检查点，不推进运行、不切换当前地图。运行中的数据可能随正常采样更新。</p>
    <button type="button" disabled={listBusy} onClick={() => setRefresh(value => value + 1)}>{listBusy ? '正在读取…' : '刷新历史实验'}</button>
    {error && <p className="delivery-error" role="alert">{error}</p>}
    {!listBusy && !error && list?.runs.length === 0 && <p className="delivery-runtime-note">暂无存档。创建运行后会自动保存。</p>}
    <ul aria-label="历史实验列表">{list?.runs.map(run => <li key={run.id}>
      <div><strong>{run.city_name}</strong><span>{deliveryRunStateLabel(run)}</span></div>
      <p>{historyAlgorithmLabel(run.method, run.dispatch_snapshot, run.continuous, run.coordinated, run.city_network)} · {run.order_count} 单<br />送达 {run.metrics.delivered} · 失败 {run.metrics.failed} · 拒单 {run.metrics.rejected} · 迟到送达 {run.metrics.late_delivered}</p>
      <small>创建 {historyTime(run.created_at)}<br />开始 {historyTime(run.started_at)}<br />结束 {historyTime(run.ended_at)}<br /><code>{run.id}</code></small>
      <button type="button" aria-pressed={selectedId === run.id} aria-label={`查看实验 ${run.id}`} onClick={() => { if (selectedId === run.id) setRefresh(value => value + 1); else setSelectedId(run.id); setDetail(null); setDetailError(null); setDetailBusy(true) }}>查看实验详情</button>
    </li>)}</ul>
    {list && list.total > 20 && <div className="delivery-runtime-actions">
      <button type="button" disabled={listBusy || offset === 0} onClick={() => setOffset(value => Math.max(0, value - 20))}>上一页</button>
      <span>{offset + 1}–{Math.min(offset + 20, list.total)} / {list.total}</span>
      <button type="button" disabled={listBusy || offset + 20 >= list.total} onClick={() => setOffset(value => value + 20)}>下一页</button>
    </div>}
    {detailBusy && <p role="status">正在读取存档详情…</p>}
    {detailError && <p className="delivery-error" role="alert">{detailError}</p>}
    {detail && !detailBusy && !detailError && <section className="delivery-history-detail" aria-label="历史实验详情（只读）">
      <h2>实验详情 <span className="workspace-state">只读存档</span></h2>
      <code className="delivery-history-id">{detail.id}</code>
      <dl className="delivery-history-meta">
        <div><dt>创建时间</dt><dd>{historyTime(detail.created_at)}</dd></div>
        <div><dt>开始时间</dt><dd>{historyTime(detail.started_at)}</dd></div>
        <div><dt>结束时间</dt><dd>{historyTime(detail.ended_at)}</dd></div>
        <div><dt>运行状态／结束原因</dt><dd>{deliveryRunStateLabel(detail)}</dd></div>
        <div><dt>{detail.snapshot.dispatch_snapshot ? '推演范围' : '配送算法'}</dt><dd>{historyAlgorithmLabel(detail.method, detail.snapshot.dispatch_snapshot, !!detail.snapshot.continuous, detail.snapshot.continuous?.coordinated, detail.city_network)}</dd></div>
        {detail.snapshot.continuous && <div><dt>机队进度</dt><dd>单机最多 {detail.snapshot.continuous.rounds} 趟 · 返站 {detail.snapshot.continuous.returned} 次 · 累计充电 {seconds(detail.snapshot.continuous.charge_seconds)}</dd></div>}
        <div><dt>算法版本</dt><dd>{detail.algorithm_version}</dd></div>
        <div><dt>保存时间</dt><dd>{historyTime(detail.saved_at)}</dd></div>
        <div><dt>仿真时刻</dt><dd>{seconds(detail.snapshot.time)}</dd></div>
      </dl>
      <p className="delivery-runtime-note">订单 {detail.order_count} · 受理 {detail.metrics.accepted} · 送达 {detail.metrics.delivered} · 失败 {detail.metrics.failed} · 拒单 {detail.metrics.rejected}<br />准时 {detail.metrics.on_time} · 迟到送达 {detail.metrics.late_delivered}（仍计入送达） · 进行中超时 {detail.metrics.overdue ?? 0}</p>
      <p className="delivery-runtime-note">平均送达 {seconds(detail.snapshot.metrics.average_delivery_seconds)} · P95 {seconds(detail.snapshot.metrics.p95_delivery_seconds)} · 计划航程 {(detail.snapshot.metrics.planned_distance_m / 1000).toFixed(2)} 公里</p>
      {detail.snapshot.coordination && <CoordinationMetrics stats={detail.snapshot.coordination} />}
      {detail.city_network && detail.optimization && <OptimizationComparison stats={detail.optimization} />}
      <h3>历史采样</h3>
      <p className="delivery-runtime-note">{detail.recording.frame_count} 帧 · {seconds(detail.recording.start_time)} → {seconds(detail.recording.end_time)}<br />常规间隔 {detail.recording.sample_interval_seconds} 仿真秒，另保留关键事件和转折点。</p>
      {detail.recording.frame_count > 0 ? <button type="button" disabled={disabled} onClick={() => { onReplayActive(true); setReplayId(detail.id) }}>查看回放</button>
        : <p className="delivery-runtime-note">没有有效历史轨迹，可查看详情，暂不能回放。</p>}
      {detail.recording.has_earlier_gap && <p className="delivery-recovered-note">{detail.recording.frame_count === 0 ? '旧记录只有检查点，没有历史轨迹。' : '仅保存升级或导入之后的状态；更早轨迹未记录。'}未补算或生成缺失轨迹。{detail.legacy ? ' 旧记录的开始、结束时间可能未知。' : ''}</p>}
      <ExperimentExport key={detail.id} runId={detail.id} disabled={disabled} />
      <h3>订单状态</h3><div className="delivery-history-scroll">{detail.snapshot.orders.map(order => <p key={order.id}><strong>{order.id}</strong> · {deliveryOrderStatusLabel(order)} · {order.drone_id ?? '未派出'}
        {order.trip_id && ' · 航程 ' + order.trip_id}{order.manual_review && ' · 需人工复核'}
        {order.reassigned_from && ' · 原机 ' + order.reassigned_from}</p>)}</div>
      <h3>无人机状态</h3><div className="delivery-history-scroll">{detail.snapshot.drones.map(drone => <p key={drone.id}><strong>{drone.id}</strong> · {drone.phase}<br />{drone.position.lon.toFixed(6)}, {drone.position.lat.toFixed(6)} · 高度 {drone.position.alt.toFixed(1)} 米 · 电量 {drone.battery.toFixed(1)}%</p>)}</div>
      <h3>故障记录 · {detail.faults.length}</h3>{!detail.faults.length && <p className="delivery-runtime-note">本次没有安排模拟故障。</p>}
      <div className="delivery-history-scroll">{detail.faults.map(fault => <p key={fault.id}>{faultKindLabel[fault.kind]} · {faultStatusLabel[fault.status]} · {seconds(fault.at)}<br /><code>{fault.id}</code></p>)}</div>
      <details><summary>事件记录 · {detail.event_count} 条</summary><div className="delivery-history-scroll">{detail.events.map(event => <p key={event.id}>{seconds(event.time)} · {event.message}</p>)}</div><p className="delivery-runtime-note">此处显示最近 200 条，完整事件及轨迹可通过只读接口分页读取。</p></details>
      <div className="delivery-runtime-actions"><button type="button" onClick={() => { setSelectedId(null); setDetail(null) }}>关闭详情</button>
        <button type="button" disabled={disabled || detail.id === currentRunId} onClick={() => void onOpenLive(detail.id)}>进入该运行的实时控制</button></div>
      <p className="delivery-runtime-note">“进入实时控制”会切换地图并接入实时查询；存档详情自身不会控制运行。</p>
    </section>}
    {replayId && <Suspense fallback={<p role="status">正在加载历史回放…<button type="button" onClick={closeReplay}>取消</button></p>}>
      <HistoryReplay key={replayId} runId={replayId} onClose={closeReplay} />
    </Suspense>}
  </details>
}
