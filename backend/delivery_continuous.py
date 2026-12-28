"""Linked rolling simulation. All coordinates and identifiers here are anonymous.

The rolling runtime owns time, decisions, charging reservations and persistence.
This module supplies the frozen resource constraints and the business cost model.
"""
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from algorithms.city_delivery import DRAIN_PER_KM
from backend.charging_queue import station_charging_reservations


class Task(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    at: float = Field(ge=0, le=100000000)
    deadline: float = Field(ge=0, le=100086400)
    priority: int = Field(default=0, ge=0, le=2)
    station: str | None = None
    merchant: str | None = Field(default=None, max_length=64)
    bound: str | None = None
    loaded: bool = False
    goal: Literal['time', 'energy', 'distance'] = 'time'
    closed: Literal['', 'direct', 'express', 'eco'] = ''
    block: str = Field(default='', max_length=200)


class Fleet(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    source: Literal['sample', 'orders']
    coordinated: bool = False
    city_network: bool = False
    origins: dict[str, tuple[float, float]]
    slots: dict[str, int]
    free: dict[str, int]
    tasks: dict[str, Task] = Field(max_length=200)


def initialize(run):
    """Check both freshly linked inputs and restored, portable checkpoints."""
    data = Fleet.model_validate(run.continuous)
    sites = set(run.scene['station_ids'])
    fleet = {d['id'] for d in run.scene['drones']}
    if (run.recovery or run.zones or (run.faults and not data.coordinated) or run.dispatch_snapshot
            or data.origins.keys() != fleet or data.slots.keys() != sites
            or any(not 0 <= n <= 16 for n in data.slots.values())
            or any(abs(n) > 10000 for point in data.origins.values() for n in point)
            or data.source == 'orders' and (data.free.keys() != sites or any(n < 0 for n in data.free.values()))):
        raise ValueError('连续调度的设备位置或站点资源不一致')
    seen = set()
    for task in data.tasks.values():
        if data.source == 'orders' and task.station not in sites:
            raise ValueError('连续调度任务缺少取餐站')
        if task.bound:
            if task.bound not in fleet or task.bound in seen:
                raise ValueError('已有任务的设备重复或不存在')
            seen.add(task.bound)
        if task.loaded and not task.bound:
            raise ValueError('配送中的订单必须使用原设备')
    inputs = {e['order_id'] for e in run.rolling['inputs']}
    if inputs and (inputs != data.tasks.keys() or len(inputs) != len(run.rolling['inputs'])):
        raise ValueError('连续调度检查点与登记订单不一致')
    if data.coordinated:
        from backend.trip_coordination import validate_checkpoint
        validate_checkpoint(run, data, fleet)
    elif any(j.get('manifest') for j in run.jobs):
        raise ValueError('普通连续调度不能导入合送航程')
    run.rolling['continuous'] = data.model_dump(mode='json')
    if data.city_network:
        from backend.city_airways import initialize as initialize_airways
        initialize_airways(run)
    elif 'airways' in run.rolling:
        raise ValueError('航网与调度模式不一致')
    # ScenarioDocument requires positive *installed* capacity. Here we expose
    # only the capacity left after external reservations, which can be zero.
    run.scene['station_charging_slots'] = data.slots


def register_input(run, event, priority, template_id):
    config = run.continuous
    if event['order_id'] in config['tasks']:
        return
    task = Task(at=event['release_at'], deadline=event['deadline_at'], priority=priority)
    if template_id is not None:
        template = next((e for e in run.rolling['inputs'] if e['order_id']==template_id), None)
        if not template or any(math.dist(template[k],event[k]) > 0.01 for k in ('pickup','dropoff')):
            raise ValueError('所选模板不存在或取送点不匹配，请重新选择插单航线')
        rule = config['tasks'][template_id]
        task.station, task.goal, task.closed = rule['station'], rule['goal'], rule['closed']
        task.merchant = rule.get('merchant')
        event['template_id'] = template_id
    elif config['source'] == 'orders':
        # An inserted order never inherits custody, a reserved pickup slot,
        # a manual hold or a device assignment from a previous parcel.
        sites = [s for s, point in zip(run.scene['station_ids'], run.scene['homes'])
                 if math.dist(point, event['dropoff']) < 1]
        if not sites:
            raise ValueError('业务连续推演仅支持已核对的取餐站，请选择已有航线')
        if len(sites) > 1:
            raise ValueError('多个取餐站位置重叠，请选择具体的插单航线')
        task.station = sites[0]
        choices = set()
        for initial in run.scene['orders']:
            rule = config['tasks'][initial['id']]
            if rule['station'] == task.station and math.dist(initial['pickup'], event['pickup']) < 1:
                choices.add((rule['goal'], rule['closed']))
        if len(choices)>1:
            raise ValueError('相同取送点有不同的通道限制，请选择具体的插单航线')
        if choices:
            task.goal, task.closed = choices.pop()
    config['tasks'][event['order_id']] = task.model_dump(mode='json')


def rank(run, order):
    rule = run.continuous['tasks'][order['id']]
    return (not rule['loaded'], not rule['bound'], -rule['priority'], order['deadline_at'],
            order['created_at'], order['arrival_sequence'], order['id'])


def business_route(run, drone, order, ready, battery, tail):
    from backend.continuous_routes import route
    config = run.continuous
    rules = config['tasks']
    rule = rules[order['id']]
    if rule['block']:
        raise ValueError(rule['block'])
    if rule['bound'] and drone['id'] != rule['bound']:
        raise ValueError('已有任务锁定原设备')
    if not tail and not rule['bound'] and any(t['bound'] == drone['id'] for t in rules.values()):
        raise ValueError('原任务未能执行，保留原设备等待核实')
    if not rule['bound']:
        from backend.trip_coordination import occupied
        used = occupied(run,rule['station'])
        if used >= config['free'][rule['station']]:
            raise ValueError('取餐位已满，未收到真实取餐确认，不预测站位释放')
    base = drone['station_id']
    origin = drone['home'] if tail else config['origins'][drone['id']]
    reservations = station_charging_reservations([j for j in run.jobs if 'cancelled_at' not in j], run.scene['drones'], base)
    job = route(run, drone, order, ready, battery, origin, rule['loaded'], rule['goal'],
                rule['closed'], config['slots'][base], reservations)
    # The UI uses geographic lengths. For interpolation use the very same
    # projected meters as _flight, so neither handoff nor return jumps in charge.
    path = job['timeline']
    lengths = [(b['time'], math.dist(run._geo_to_local(a), run._geo_to_local(b)))
               for a, b in zip(path, path[1:])]
    job['outbound_m'] = sum(m for at, m in lengths if at <= job['delivered_at'])
    job['total_m'] = sum(m for _, m in lengths)
    return job


def inflight_battery(job, traveled, at):
    if 'battery_at_delivery' not in job:
        return max(0, job['battery_before'] - traveled / 1000 * DRAIN_PER_KM)
    before, handoff, after = job['battery_before'], job['battery_at_delivery'], job['battery_after']
    out = job['outbound_m']
    if at < job['delivered_at']:
        ratio = traveled / out if out > 0 else (at - job['start']) / (job['delivered_at'] - job['start'])
        return before + (handoff - before) * min(1, max(0, ratio))
    ratio = (traveled - out) / max(1e-9, job['total_m'] - out)
    return handoff + (after - handoff) * min(1, max(0, ratio))


def stamp_battery(run, job):
    traveled = 0.
    previous = job['timeline'][0]
    for point in job['timeline']:
        traveled += math.dist(run._geo_to_local(previous), run._geo_to_local(point))
        point['battery'] = inflight_battery(job, traveled, point['time'])
        previous = point
    job['timeline'][-1]['battery'] = job['battery_after']


def summary(run, drones):
    events = run.rolling['inputs']
    pending = run.rolling['pending']
    return dict(source=run.continuous['source'],
                **({'city_network':True} if run.city_network else {}),
                **({'coordinated':True} if run.coordinated else {}),
                rounds=max((j['round'] for j in run.jobs if 'cancelled_at' not in j), default=0),
                returned=sum('cancelled_at' not in j and j['return_at'] <= run.elapsed for j in run.jobs),
                charging=sum(d['phase'] == '充电中' for d in drones),
                queued=sum(d['phase'] == '等待充电' for d in drones),
                charge_seconds=sum(min(j['charge_seconds'],max(0,min(run.elapsed,j.get('cancelled_at',run.elapsed))-
                                   j['charge_start'])) for j in run.jobs),
                next_release_at=min((events[n-1]['release_at'] for n in pending), default=None))
