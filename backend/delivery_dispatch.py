"""Fixed, one-way dispatch legs. Only the fulfillment planner chooses a device and route."""
from math import dist
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DispatchRejection(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False, str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=1000)
    drone_id: None = None
    remaining_seconds: float | None = None


class DispatchLeg(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    reason: Literal['']
    drone_id: str = Field(min_length=1, max_length=64)
    path: list[tuple[float, float]] = Field(min_length=2, max_length=128)
    times: list[float] = Field(min_length=2, max_length=128)
    pickup_at: float = Field(ge=0)
    depart_at: float = Field(ge=0)
    battery_after: float = Field(ge=0, le=100)
    distance_m: float = Field(ge=0)
    remaining_seconds: float

    @property
    def path_length_m(self):
        return sum(dist(a, b) for a, b in zip(self.path, self.path[1:]))

    @model_validator(mode='after')
    def validate_path(self):
        if len(self.times) != len(self.path) or self.times[0] != 0:
            raise ValueError('调度快照航点与时刻必须一一对应且从零开始')
        if not (self.pickup_at <= self.depart_at < self.times[-1] <= 86400):
            raise ValueError('调度快照取货、出发与送达时刻不一致')
        if any(abs(v) > 10000 for point in self.path for v in point):
            raise ValueError('调度快照航点超出城市中心 ±10 公里范围')
        for i in range(1, len(self.times)):
            elapsed = self.times[i] - self.times[i - 1]
            if elapsed < 0 or (elapsed == 0 and self.path[i] != self.path[i - 1]):
                raise ValueError('调度快照航线时间倒退或出现瞬移')
        # Route lengths use rounded great-circle distance, while playback is
        # projected into the local tangent plane. They need not be identical.
        if abs(self.path_length_m - self.distance_m) > max(3, 0.02 * self.distance_m):
            raise ValueError('调度快照航程与实际航线不一致')
        return self


def validate_dispatch(document):
    """A resource can be committed once. Rejections do not create dummy aircraft."""
    fleet = {d.id: d for d in document.drones}
    stations = {s.id: (s.x, s.y) for s in document.stations}
    if document.obstacles:
        raise ValueError('调度快照不能附加未参与原规划的障碍')
    for order in document.orders:
        leg = order.dispatch
        if leg is None:
            raise ValueError('调度快照与独立仿真订单不能混用')
        if isinstance(leg, DispatchRejection):
            continue
        drone = fleet.pop(leg.drone_id, None)
        if drone is None:
            raise ValueError('调度快照设备未登记或已被其他任务占用')
        if drone.battery_percent < leg.battery_after or drone.capacity_kg < order.payload_kg:
            raise ValueError('调度快照电量或载重不一致')
        # The fulfillment planner rounds coordinates to seven decimal places.
        if dist(leg.path[-1], order.dropoff) > 1 or dist(stations[drone.station_id], order.dropoff) > 1:
            raise ValueError('调度快照航线终点与交付站点不一致')
        if leg.depart_at > 0:
            for instant in (leg.pickup_at, leg.depart_at):
                if instant not in leg.times or dist(leg.path[leg.times.index(instant)], order.pickup) > 1:
                    raise ValueError('调度快照取货位置与时刻不一致')
    if fleet:
        raise ValueError('调度快照包含没有任务的设备')


def install_dispatch(run, document):
    """Project the reviewed itineraries into the regular clock, recorder and plan format."""
    fleet = {d['id']: d for d in run.scene['drones']}
    for order in document.orders:
        leg = order.dispatch
        remaining = leg.remaining_seconds
        common = dict(id=order.id, created_at=0, payload_kg=order.payload_kg,
                      deadline_at=remaining if remaining is not None else order.deadline_minutes * 60)
        row = dict(**common, pickup_local=list(order.pickup), dropoff_local=list(order.dropoff),
                   candidates=[], accepted=isinstance(leg, DispatchLeg))
        if isinstance(leg, DispatchRejection):
            text = leg.reason
        else:
            d = fleet[leg.drone_id]
            timeline = [dict(time=t, **run.frame.to_geo(point, d['alt']))
                        for t, point in zip(leg.times, leg.path)]
            transit = leg.depart_at == 0
            end = leg.times[-1]
            handoff_at = leg.times[-2] if leg.path[-2] == leg.path[-1] else end
            # return_at is the existing protocol's vehicle-release boundary. A
            # snapshot ends at handoff, with no synthetic return or recharge.
            job = dict(**common, drone_id=d['id'], start=0, charge_start=0, charge_seconds=0,
                       pickup_at=leg.pickup_at, depart_at=leg.depart_at, delivered_at=end,
                       return_at=end, distance_m=leg.distance_m, detour_m=0, timeline=timeline,
                       battery_at_charge=d['battery'], battery_before=d['battery'],
                       battery_after=leg.battery_after, dispatch_snapshot=True,
                       path_length_m=leg.path_length_m, handoff_at=handoff_at,
                       pickup=run.frame.to_geo(leg.path[0] if transit else order.pickup, d['alt']),
                       dropoff=run.frame.to_geo(leg.path[-1], d['alt']))
            run.jobs.append(job)
            row['drone_id'] = d['id']
            action = '从当前配送位置继续' if transit else '从当前设备位置取货配送'
            text = f"沿用调度快照 · {d['id']}{action}，预计 {end / 60:.1f} 分钟后到站，余电 {leg.battery_after:.1f}%"
        row.update(explanation=text, dispatch_explanation=text)
        run.orders.append(row)
        run.revision += 1
        run._event('ASSIGNED' if row['accepted'] else 'REJECTED', text, order.id)
