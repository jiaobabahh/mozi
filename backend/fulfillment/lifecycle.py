"""Pure order policy. Visibility and command validation share the same clock and rules."""

from dataclasses import dataclass
from types import MappingProxyType

FRESH = 300
PICKUP_TIMEOUT = 1800


@dataclass(frozen=True)
class Transition:
    role: str
    sources: tuple[str, ...]
    target: str | None  # None keeps the current stage.
    event: str
    milestone: str = ''  # Only these public labels may appear on a customer timeline.


# Insertion order is the button order on the workstations.
_DISPATCHABLE = ('queued', 'assigned')
TRANSITIONS = MappingProxyType(
    {
        'cancel': Transition(
            'customer', ('reserved', 'pending'), 'cancelled', '客户取消订单', '已取消订单'
        ),
        'accept': Transition('merchant', ('pending',), 'preparing', '商家接单', '商家接单'),
        'reject': Transition('merchant', ('pending',), 'rejected', '商家拒单', '商家未接单'),
        'ready': Transition('merchant', ('preparing',), 'queued', '备餐完成', '备餐完成'),
        'assign': Transition('dispatch', _DISPATCHABLE, 'assigned', '分配任务', '已安排配送'),
        'priority': Transition('dispatch', _DISPATCHABLE, None, '调整优先级'),
        'takeover': Transition('dispatch', _DISPATCHABLE, None, '人工接管'),
        'resume': Transition('dispatch', _DISPATCHABLE, None, '恢复调度'),
        'load': Transition('carrier', ('assigned',), 'transit', '配送方接货', '已接货，正在配送'),
        'record_load': Transition('dispatch', ('assigned',), 'transit', '调度补录接货', '已确认接货'),
        'arrive': Transition('carrier', ('transit',), 'arrived', '配送到站', '已送达取餐站'),
        'handover': Transition('station', ('arrived',), 'ready', '站点确认交接', '站点已收餐，可以领取'),
        'collect': Transition('customer', ('ready',), None, '客户反馈已领取', '已反馈领取'),
        'undo_collect': Transition('customer', ('ready',), None, '客户撤回领取反馈', '已撤回领取反馈'),
        'verify_pickup': Transition('station', ('ready',), 'collected', '站点核验取餐', '取餐已核验'),
        'resolve_pickup': Transition('dispatch', ('ready',), 'collected', '调度复核已取餐', '已确认取餐'),
    }
)


def online(row, stamp):
    return bool(row['enabled'] and row['heartbeat'] and stamp - row['heartbeat'] <= FRESH)


def _enabled(action, order, stamp):
    if action in ('collect', 'undo_collect'):
        return bool(order['pickup_reported']) == (action == 'undo_collect')
    if action in ('resume', 'takeover'):
        return bool(order['manual_hold']) == (action == 'resume')
    if action == 'resolve_pickup':
        return stamp - order['changed'] >= PICKUP_TIMEOUT
    if action == 'record_load':
        return not online(order, stamp)
    return True


def actions(actor, order, stamp):
    """Scope is checked when loading the order. Resource checks use the locked planner."""
    return [
        key
        for key, rule in TRANSITIONS.items()
        if rule.role == actor['role'] and order['stage'] in rule.sources and _enabled(key, order, stamp)
    ]
