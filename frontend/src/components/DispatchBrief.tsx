import type { Link } from '../hooks/usePlatformRun'
import type { DeliveryJob } from '../services/deliveryPlayback'
import type { RuntimeOrder } from '../services/deliveryRuntime'

const goalLabel = { time: '用时优先', distance: '距离优先', energy: '节能优先' }
const laneLabel = { direct: '直连线', express: '快线', eco: '经济线' }
const actionLabel = { continue: '继续配送', assign: '派单', reassign: '改派' }
const captureTime = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})
const duration = (seconds: number) => Math.abs(seconds) < 60
  ? Math.ceil(Math.abs(seconds)) + ' 秒' : (Math.abs(seconds) / 60).toFixed(1) + ' 分钟'

/** Business names come from the protected link only, never the portable plan. */
export function DispatchBrief({ linked, order, job }: {
  linked: Link | null; order: RuntimeOrder; job?: DeliveryJob
}) {
  const source = linked?.sources.find(item => item.task === order.id)
  const names = source ?? linked?.labels?.find(item => item.task === order.id)
  const remaining = source?.remaining_seconds ?? order.deadline_at
  const margin = job ? remaining - job.delivered_at : null
  const transit = source?.snapshot_stage === 'transit' || job?.depart_at === 0
  const action = source?.action && actionLabel[source.action]
  const device = source?.assigned_device ?? job?.drone_id

  return <div className="dispatch-brief" aria-label="选中任务的调度快照">
    <strong>{order.id}{names && ` · ${transit && linked?.source !== 'route' ? '上报位置' : names.store} → ${names.station}`}</strong>
    {linked?.as_of && linked.source === 'orders' ? <span>采集于 {captureTime.format(linked.as_of * 1000)}</span> : null}
    {source?.changed && <b role="status">原单已变更，请返回调度台核对最新状态。</b>}
    {job ? <>
      <span>{action || (linked?.source === 'route' ? '试算' : '推演')} · {source?.action === 'reassign' && source.device && `${source.device} → `}{device}
        {names?.goal && ' · ' + goalLabel[names.goal]}
        {names?.closed && ' · ' + laneLabel[names.closed] + '已关闭'}
      </span>
      <span>预计用时 {duration(job.delivered_at)}
        {margin !== null && <b className={margin < 0 ? 'is-late' : 'is-on-time'}>
          {margin < 0 ? '预计晚 ' : '可提前 '}{duration(margin)}
        </b>}
      </span>
      <span>电量 {job.battery_before.toFixed(1)}% → {job.battery_after.toFixed(1)}%</span>
    </> : <b>{order.explanation || '当前条件下无法派出，请返回调度台核对。'}</b>}
  </div>
}
