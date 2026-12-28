"""Translate authorized fulfillment observations into a portable rolling run.

Business labels are resolved only for the authenticated platform UI. The runtime
and exported checkpoints contain synthetic aliases and local coordinates.
"""
import time
from dataclasses import dataclass
from math import dist

from fastapi import HTTPException

from algorithms.city_delivery import LocalFrame
from backend.city_airways import VERSION as AIRWAY_VERSION, cruise_altitude
from backend.delivery_rolling import advance
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument, fingerprint
from backend.fulfillment.geography import geography
from backend.fulfillment.lifecycle import FRESH
from backend.platform_decisions import device_ref


@dataclass
class Cycle:
    document: ScenarioDocument
    data: dict
    devices: list
    interval: int = 0
    battery: int | None = None
    station_refs: dict | None = None

    def cooperate(self, rows):
        self.data['coordinated'] = True
        # Co-located merchants remain separate. Only scoped aliases enter a scene.
        merchants = {}
        for row in rows:
            self.data['tasks'][row['task']]['merchant'] = merchants.setdefault(
                row['store'], f'取货点-{len(merchants)+1}')

    def signature(self):
        signature = dict(document=fingerprint(self.document), data=self.data, devices=self.devices)
        if self.data.get('city_network'):
            signature['airway_version'] = AIRWAY_VERSION
        return signature

    def describe(self):
        doc = self.document
        frame = LocalFrame(doc.center.lon, doc.center.lat)
        homes = {s.id:(s.x,s.y) for s in doc.stations}
        devices = []
        for i,d in enumerate(self.devices):
            altitude = cruise_altitude(i) if self.data.get('city_network') else 120+i*40
            devices.append(dict(d, origin=frame.to_geo(self.data['origins'][d['alias']],altitude),
                                home=frame.to_geo(homes[doc.drones[i].station_id],altitude)))
        return dict(fleet_size=len(self.devices), charging_slots=sum(self.data['slots'].values()),
                    **({'city_network':True} if self.data.get('city_network') else {}),
                    coordinated=self.data.get('coordinated', False),
                    release_interval=self.interval, initial_battery=self.battery, devices=devices,
                    releases=[dict(task=k, at=v['at']) for k,v in self.data['tasks'].items()])

    def receipt(self):
        return [dict(alias=d['alias'], device_ref=device_ref(d['device']), battery=d['battery'],
                     base_ref=device_ref(d['base'])) for d in self.devices]

    def build(self, method, *, preview=False):
        doc = self.document
        run = DeliveryRun(doc.center.lon, doc.center.lat, doc.seed, 0, doc.city_name,
                          scenario=doc.model_dump(mode='json'), method=method, dispatch_mode='rolling',
                          continuous=self.data, clock=(lambda: 0) if preview else time.monotonic)
        if preview:
            # Only the simulation clock advances. Do not sample a throwaway
            # archive or leave a running experiment in the registry.
            run.recording.preview = True
            run.control('start')
            if run.state == 'RUNNING':
                advance(run, 1_000_000)
            if run.end_reason != 'COMPLETED':
                raise ValueError('连续调度预演未能自然结束')
        return run


def demo(document, selection):
    # One shared charging base, offset from the delivery stations. A return
    # trip is visible even when all orders are going to the same handoff point.
    raw = document.model_dump(mode='json')
    raw['name'] = 'MOZI 连续调度示例'
    if selection.city_network:
        raw['name'] = 'MOZI 城市航网示例'
        raw['obstacles'] = [
            dict(id='模拟楼群',x=-820,y=320,half_x=170,half_y=180),
            dict(id='模拟禁飞区',x=840,y=-300,half_x=210,half_y=230),
        ]
    raw['stations'] = [dict(id='基地-1', name='充电基地', x=0, y=0, charging_slots=1)]
    for drone in raw['drones']:
        drone.update(station_id='基地-1', battery_percent=selection.initial_battery)
    doc = ScenarioDocument.model_validate(raw)
    tasks = {}
    for i, order in enumerate(doc.orders):
        at = i * selection.release_interval
        tasks[order.id] = dict(at=at, deadline=at + order.deadline_minutes * 60)
    data = dict(source='sample', tasks=tasks, origins={d.id:[0, 0] for d in doc.drones},
                slots={'基地-1':1}, free={})
    return Cycle(doc, data, [dict(alias=d.id, device=d.id, battery=d.battery_percent, base='充电基地')
                             for d in doc.drones], selection.release_interval, selection.initial_battery)


def _available(state, stamp):
    retained = {}
    for task in state['tasks']:
        # Never release an occupied aircraft on an unrelated, split or stale leg.
        if task['device'] and task['candidates']:
            candidate = next((c for c in task['candidates'] if c['device']==task['device'] and c.get('path')), None)
            if candidate:
                retained[task['device']] = candidate['path'][0]
    for device in state['devices']:
        name = device['id']
        if (not device['online'] or not device['telemetry_fresh'] or not device['max_payload_g']
                or device['battery'] is None or device['charging'] or device['charge_station']):
            continue
        if device['busy']:
            if name in retained:
                yield device, retained[name]
        elif (device['fix_at'] and stamp-device['fix_at'] <= FRESH
              and None not in (device['latitude'],device['longitude'])):
            yield device, device


def business(rows, state, stamp):
    fleet = list(_available(state, stamp))
    if not fleet:
        raise HTTPException(422, '没有可用于连续调度的设备，请核对原任务、在线状态、电量和本航段位置上报')
    if len(fleet) > 20:
        raise HTTPException(422, '当前连续调度最多支持 20 架设备')
    known = {s['id']:s for s in state['stations']}
    locations = {p['name']:p for p in geography([], state['stations'])['sites']}
    if not locations:
        raise HTTPException(422, '缺少可用于返航的站点坐标')
    points = list(locations.values()) + [r['pickup'] for r in rows] + [p for _,p in fleet]
    def center(key):
        values = [p[key] for p in points]
        return (min(values) + max(values)) / 2
    frame = LocalFrame(center('longitude'), center('latitude'))
    east, north = frame.scales()
    def local(point):
        return [(point['longitude']-frame.lon)*east, (point['latitude']-frame.lat)*north]

    sites, slots, free, names = [], {}, {}, {}
    for i, (name,point) in enumerate(sorted(locations.items()),1):
        station = known[name]
        alias = names[name] = f'站点-{i}'
        x,y = local(point)
        slots[alias] = max(0, station['charging_slots'] - station['charging_used'] - station['charging_waiting'])
        free[alias] = max(0, station['capacity']-station['load'])
        sites.append(dict(id=alias, name=alias, x=x, y=y, charging_slots=max(1,station['charging_slots'])))
    bases = [s for s in names if known[s]['charging_slots']] or list(names)
    devices, drones, origins, aliases = [], [], {}, {}
    for i,(device,point) in enumerate(fleet,1):
        alias = aliases[device['id']] = f'SIM-{i:02}'
        origin = origins[alias] = local(point)
        base = min(bases, key=lambda s: (dist(origin,local(locations[s])), names[s]))
        devices.append(dict(device=device['id'], alias=alias, battery=device['battery'], base=base))
        drones.append(dict(id=alias, station_id=names[base], battery_percent=device['battery'],
                           capacity_kg=device['max_payload_g']/1000))

    orders, tasks = [], {}
    for i,(row, task) in enumerate(zip(rows,state['tasks'],strict=True),1):
        tid = f'任务-{i:02}'
        bound = aliases.get(task['device'])
        # A busy device may become free and a battery can be replenished.
        # Missing custody, holds and non-dispatchable stages cannot be simulated away.
        block = task['reason'] if not task['candidates'] else ''
        if task['device'] and not bound:
            block = block or '原设备不可用，须回调度台核实'
        deadline = max(0, task['remaining_seconds'])
        tasks[tid] = dict(at=0, deadline=deadline, priority=task['priority'], station=names[row['station']],
                          bound=bound, loaded=bool(bound and task['stage']=='transit'), block=block,
                          goal=task['goal'], closed=task['closed'])
        orders.append(dict(id=tid, pickup=local(row['pickup']), dropoff=local(row['dropoff']),
                           payload_kg=row['grams']/1000, deadline_minutes=max(1,min(1440,deadline/60))))
    try:
        doc = ScenarioDocument(name='MOZI 连续调度', city_name='业务连续推演', center=dict(lon=frame.lon,lat=frame.lat),
                               stations=sites, drones=drones, orders=orders, obstacles=[])
    except ValueError as exc:
        raise HTTPException(422,'站点或设备超出连续推演范围，请检查坐标与可用资源') from exc
    return Cycle(doc, dict(source='orders', tasks=tasks, origins=origins, slots=slots, free=free), devices,
                 station_refs={device_ref(name):alias for name,alias in names.items()})
