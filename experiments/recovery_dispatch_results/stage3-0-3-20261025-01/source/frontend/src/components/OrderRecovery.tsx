import { cargoLabel, recoveryLabel, type RuntimeOrder, type DeliveryAttempt } from '../services/deliveryRuntime'

const status: Record<DeliveryAttempt['status'], string> = { ASSIGNED: '已分配', ACTIVE: '执行中', DELIVERED: '已送达',
  RETURNED: '已返站', FAILED: '尝试失败', INTERRUPTED_AFTER_DELIVERY: '送达后返站中断' }

export function OrderRecovery({ order }: { order: Partial<RuntimeOrder> }) {
  if (!order.recovery_status) return null
  return <section className="delivery-runtime-note" aria-label={`任务恢复 ${order.id}`}>
    <p>{recoveryLabel(order)} · 货物：{cargoLabel(order.cargo)}</p>
    <p>当前尝试：{order.current_attempt_id ?? '无，等待或已终止'} · 当前负责：{order.drone_id ?? '暂无'}</p>
    {!!order.attempts?.length && <details><summary>任务尝试记录 · {order.attempts.length} 次</summary>
      {order.attempts.map(a => <p key={a.id}>{a.id} · {a.drone_id} · {status[a.status]}<br />
        分配于 {a.assigned_at.toFixed(1)} 仿真秒{a.ended_at == null ? '' : ` · 结束于 ${a.ended_at.toFixed(1)} 秒`}
        {a.cargo_at_failure && ` · 中断时货物：${cargoLabel(a.cargo_at_failure)}`}</p>)}
    </details>}
  </section>
}
