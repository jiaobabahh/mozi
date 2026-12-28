"""The only link from a fulfillment snapshot to a SkyMind experiment.

Every read of the order book is authorized and query-only. The experiment
contains synthetic identifiers and a virtual fleet. Its receipt is committed
alongside the SkyMind run, with no write in the opposite direction.
"""

import json
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from algorithms.city_delivery import LocalFrame
from backend import delivery_api, platform_continuous as cycles, platform_decisions as decisions
from backend.fulfillment.forecast import forecast
from backend.delivery_inputs import RunRequest, build_run
from backend.delivery_scenarios import ScenarioDocument, fingerprint
from backend.fulfillment.app import authorized
from backend.fulfillment.dispatching import Planner
from backend.fulfillment.geography import geography
from backend.fulfillment.store import digest, now
from backend.fulfillment.workflow import resources

router = APIRouter(prefix='/api/platform')
READERS = ('dispatch', 'observer')
SOURCE = 'platform:'
METHODS = ('shortest', 'nearest', 'distance_eta')
ACTIVE = ('pending', 'preparing', 'queued', 'assigned', 'transit')
SAMPLES = [
    ('禾田厨房', '海棠站', 500),
    ('南街面馆', '南门站', 400),
    ('禾田厨房', '南门站', 500),
]
CITY_SAMPLES = SAMPLES + [
    ('禾田厨房', '海棠站', 1900),
    ('禾田厨房', '南门站', 1900),
    ('南街面馆', '海棠站', 1400),
]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class Preference(Input):
    goal: Literal['time','distance','energy']
    closed: Literal['','express','direct','eco']


class Corridor(Preference):
    battery: int = Field(ge=0, le=100)


class Item(Input):
    id: str = Field(min_length=1, max_length=80)
    version: int = Field(ge=1)
    proposal: Preference | None = None
    trial_device: str | None = Field(default=None, min_length=1, max_length=64)


class Route(Input):
    pickup: str = Field(pattern=r'^[a-f0-9]{64}$')
    dropoff: str = Field(pattern=r'^[a-f0-9]{64}$')
    grams: int = Field(ge=1, le=100_000)


class Selection(Input):
    source: Literal['orders', 'sample', 'route']
    mode: Literal['snapshot','sandbox','continuous'] | None = None
    coordinated: bool = False
    city_network: bool = False
    initial_battery: int | None = Field(default=None, ge=0, le=100)
    release_interval: int | None = Field(default=None, ge=0, le=3600)
    corridor: Corridor | None = None
    route: Route | None = None
    items: list[Item] = Field(default_factory=list, max_length=8)
    fleet_size: int = Field(default=2, ge=1, le=4)
    speed_mps: int = Field(default=14, ge=5, le=25)
    deadline_minutes: int = Field(default=20, ge=1, le=180)

    @model_validator(mode='after')
    def validate_items(self):
        if self.mode is None:
            self.mode = 'snapshot' if self.source=='orders' or self.corridor else 'sandbox'
        if self.city_network:
            if self.mode!='continuous':
                raise ValueError('城市航网仅适用于连续调度')
            self.coordinated = True
        if self.coordinated and self.mode != 'continuous':
            raise ValueError('协同调度仅适用于连续调度')
        if self.mode=='continuous' and self.source=='route':
            raise ValueError('连续调度请选择业务订单或多轮示例')
        if self.mode=='continuous' and self.source=='sample':
            if 'fleet_size' not in self.model_fields_set:
                self.fleet_size = 3 if self.city_network else 2 if self.coordinated else 1
            if 'deadline_minutes' not in self.model_fields_set:
                self.deadline_minutes = 45
            if self.initial_battery is None:
                self.initial_battery = 85 if self.city_network else 80 if self.coordinated else 43
            if self.release_interval is None:
                self.release_interval = 0 if self.coordinated else 90
        elif self.initial_battery is not None or self.release_interval is not None:
            raise ValueError('初始电量与到达间隔仅适用于多轮示例')
        if self.corridor and (self.source!='route' or self.mode!='snapshot'):
            raise ValueError('通道参数仅用于自选航线')
        if self.mode=='snapshot' and self.source!='orders' and not self.corridor:
            raise ValueError('调度快照需要业务订单或完整通道参数')
        if ((self.mode=='sandbox' and any(i.proposal for i in self.items))
                or (self.mode!='snapshot' and any(i.trial_device for i in self.items))):
            raise ValueError('试选设备仅适用于调度快照，虚拟试算不支持业务航线调整')
        if (self.route is not None) != (self.source == 'route'):
            raise ValueError('只有自选航线可以指定门店、取餐站和试算重量')
        if bool(self.items) != (self.source == 'orders') or len({i.id for i in self.items}) != len(
            self.items
        ):
            raise ValueError('业务推演需要选择不重复的订单，示例不能混入业务订单')
        return self


class Start(Selection):
    as_of: int | None = Field(default=None, ge=0)
    strategy: Literal['shortest', 'nearest', 'distance_eta']
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')
    request_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,100}$')


def _order_ref(oid):
    # Do not copy fulfillment identifiers to the experiment store.
    return digest('mozi-order/' + oid)


def _read_orders(db, items=None, *, queued_only=False):
    fields = """SELECT o.id,o.version,o.stage,o.store,o.station,o.priority,o.device,o.product,o.manual_hold,
                       o.created,o.scheduled,o.changed,w.grams
                FROM orders o LEFT JOIN parcel_weights w ON w.product=o.product"""
    if queued_only:
        return [dict(r) for r in db.execute(fields +
                " WHERE o.stage='queued' ORDER BY o.priority DESC,o.created,o.id LIMIT 300")]
    if items is None:
        marks = ','.join('?' for _ in ACTIVE)
        return [
            dict(r)
            for r in db.execute(
                fields + f' WHERE o.stage IN ({marks}) ORDER BY o.priority DESC,o.created,o.id LIMIT 100',
                ACTIVE,
            )
        ]
    rows = []
    for item in items:
        row = db.execute(fields + ' WHERE o.id=?', (item.id,)).fetchone()
        if not row or row['version'] != item.version or row['stage'] not in ACTIVE:
            raise HTTPException(409, '订单进度已变化，请刷新后重新选择任务')
        record = dict(row)
        if item.proposal:
            record['proposal'] = item.proposal.model_dump()
        if item.trial_device:
            record['trial_device'] = item.trial_device
        rows.append(record)
    # UI selection order controls neither business precedence nor drone placement.
    return sorted(rows, key=lambda r: (r['stage']!='transit', r['stage']!='assigned',
                                       -r['priority'], r['created'], r['id']))


def _catalog(rows, *, sample=False):
    info = geography([r['store'] for r in rows], [{'id': r['station']} for r in rows], example=sample)
    sites = {(s['field'], s['name']): s for s in info['sites']}
    for row in rows:
        row['pickup'] = sites.get(('store', row['store']))
        row['dropoff'] = sites.get(('station', row['station']))
        row['problem'] = (
            '缺少取送点坐标'
            if not row['pickup'] or not row['dropoff']
            else '缺少有效包裹重量'
            if not row['grams'] or row['grams'] > 100_000
            else ''
        )
    return info['demo']


def _samples(city_network=False):
    return [
        {'id': f'DEMO-{i:02}', 'store': start, 'station': end, 'grams': weight}
        for i, (start, end, weight) in enumerate(CITY_SAMPLES if city_network else SAMPLES, 1)
    ]


def _waypoints(db):
    # Round trips use catalog references. The client cannot submit coordinates,
    # and the run receipt never stores an original site label.
    shops = [r[0] for r in db.execute('SELECT DISTINCT store FROM products ORDER BY store')]
    stations = [r[0] for r in db.execute('SELECT id FROM stations ORDER BY id')]
    return {
        'stores': [{'name': name, 'ref': digest('mozi-store/' + name)} for name in shops],
        'stations': [{'name': name, 'ref': digest('mozi-station/' + name)} for name in stations],
    }


def _route_row(route, catalog):
    def resolve(key, ref):
        return next((point['name'] for point in catalog[key] if point['ref'] == ref), None)

    store = resolve('stores', route['pickup'])
    station = resolve('stations', route['dropoff'])
    if not store or not station:
        return None
    return {'id': 'ROUTE-01', 'store': store, 'station': station, 'grams': route['grams']}


def _readiness(row, planner):
    """Use the live dispatch rules, separately from the virtual fleet forecast."""
    station = planner.stations[row['station']]
    if row['device']:
        return '业务设备 ' + row['device']
    if station['load'] >= station['capacity']:
        return '取餐站已满'
    if row['stage'] != 'queued':
        return '尚未进入待派队列'
    if row['manual_hold']:
        return '已由人工接管'
    result = planner.compare(row)
    if result['recommended']:
        return '业务推荐 ' + result['recommended']
    choices = [item for item in result['devices'] if item['selectable']]
    if choices:
        return '候选设备需人工核实'
    reasons = list(dict.fromkeys(item['reason'] for item in result['devices']))
    return '、'.join(reasons[:2]) or '尚未登记配送设备'


def _receipts(run_id=None):
    return delivery_api.initialize_storage().linked_runs(SOURCE, run_id=run_id)


def _sources(db, receipts):
    refs = {i['ref'] for _, entry in receipts for i in entry['items']}
    if not refs:
        return {}
    # Match only the indexed creation seconds of the selected orders. The digest
    # verifies identity when several orders arrived during the same second.
    stamps = {i['at'] for _, entry in receipts for i in entry['items']}
    marks = ','.join('?' for _ in stamps)
    found = {}
    for row in db.execute(
        f'SELECT id,version,stage,store,station FROM orders WHERE created IN ({marks})', tuple(stamps)
    ):
        ref = _order_ref(row['id'])
        if ref in refs:
            found[ref] = dict(row)
            if len(found) == len(refs):
                break
    return found


def _history(authorization, run_id=None):
    # Never hold a business transaction while waiting for the simulation lock.
    receipts = _receipts(run_id)
    with authorized(authorization, READERS) as (db, _):
        known = _sources(db, receipts)
        devices = {decisions.device_ref(d[0]): d[0] for d in db.execute('SELECT id FROM devices')}
        bases = {decisions.device_ref(s[0]): s[0] for s in db.execute('SELECT id FROM stations')}
        catalog = _waypoints(db) if any(r['source'] == 'route' for _, r in receipts) else None
    history = []
    for summary, receipt in receipts:
        sources = []
        review = receipt.get('_review', {})
        cycle = {}
        if receipt.get('city_network'):
            cycle.update(city_network=True,optimization=summary.get('optimization'))
        if receipt.get('coordinated'):
            cycle.update(coordinated=True,coordination=summary.get('coordination'))
            if review.get('stations'):
                cycle['station_names'] = {alias:bases[ref] for ref,alias in review['stations'].items()
                                          if ref in bases}
        if receipt.get('mode')=='continuous':
            sample = receipt['source']=='sample'
            cycle.update(initial_battery=receipt.get('initial_battery'), release_interval=receipt.get('release_interval',0),
                         devices=[dict(alias=d['alias'], battery=d['battery'],
                                       device=d['alias'] if sample else devices.get(d['device_ref'],d['alias']),
                                       base='充电基地' if sample else bases.get(d['base_ref'],'返航基地'))
                                  for d in review.get('devices',[])])
        legs = {r['ref']:r for r in review.get('legs',[])}
        route = receipt.get('route')
        row = _route_row(route, catalog) if route else None
        for n, item in enumerate(receipt['items'], 1):
            current = known.get(item['ref'])
            if current:
                leg = legs.get(item['ref'],{})
                info = {k:v for k,v in leg.items() if k not in ('ref','assigned_ref','device_ref')}
                if item.get('synced'):
                    info.update(synced=True, snapshot_stage='queued',
                                **{k:item[k] for k in ('task','goal','closed','remaining_seconds')})
                if 'proposal' in item:
                    info['proposal'] = item['proposal']
                if 'trial_ref' in item:
                    info['trial_device'] = devices.get(item['trial_ref'])
                if 'assigned_ref' in leg:
                    info.update(assigned_device=devices.get(leg['assigned_ref']), device=devices.get(leg['device_ref']))
                sources.append({**current, 'task': f'任务-{n:02}', **info,
                                'changed': current['version'] != item['version']})
        history.append(
            {
                **{
                    key: summary[key]
                    for key in (
                        'id',
                        'state',
                        'end_reason',
                        'time',
                        'order_count',
                        'delivered',
                        'failed',
                        'method',
                        'saved_at',
                        'late_delivered',
                    )
                },
                'source': receipt['source'],
                'mode': receipt.get('mode','sandbox'),
                'as_of': receipt.get('as_of'),
                'corridor': receipt.get('corridor'),
                'sources': sources,
                'route': route,
                'labels': [{'task': '任务-01', 'store': row['store'], 'station': row['station'],
                            **(receipt.get('corridor') or {})}]
                if row
                else [{'task': f'任务-{n:02}', 'store': start, 'station': end}
                      for n, (start, end, _) in enumerate(CITY_SAMPLES if receipt.get('city_network') else SAMPLES, 1)]
                if receipt['source']=='sample' else [],
                'fleet_size': review.get('fleet_size',receipt['fleet_size']),
                'speed_mps': receipt['speed_mps'],
                'deadline_minutes': receipt['deadline_minutes'],
                'planned': receipt['count'],
                **cycle,
            }
        )
    return history


def _incident_count(db):
    return db.execute('SELECT count(*) FROM incidents WHERE closed IS NULL').fetchone()[0]


@router.get('/session')
def identity(authorization: str = Header(default='')):
    with authorized(authorization, READERS) as (db, actor):
        return {'role': actor['role'], 'name': actor['name'], 'incidents': _incident_count(db)}


@router.get('/runs/{run_id}')
def link(run_id: str, authorization: str = Header(default='')):
    # A standalone experiment has no business source to return to.
    actor = identity(authorization)
    rows = _history(authorization, run_id)
    return {**actor, 'linked': rows[0] if rows else None, 'map_tiles': geography([], [])['tiles']}


@router.get('/snapshot')
def snapshot(authorization: str = Header(default=''), focus: str = ''):
    with authorized(authorization, READERS) as (db, actor):
        stamp = now()
        devices, stations = resources(db, stamp)
        waypoints = _waypoints(db)
        counts = dict(db.execute('SELECT stage,count(*) FROM orders GROUP BY stage'))
        incidents = _incident_count(db)
        rows = _read_orders(db)
        if focus and not any(r['id'] == focus for r in rows):
            match = db.execute('SELECT version,stage FROM orders WHERE id=?', (focus,)).fetchone()
            if match and match['stage'] in ACTIVE:
                rows[:0] = _read_orders(db, [Item(id=focus, version=match['version'])])
        demo = _catalog(rows)
        if rows:
            planner = Planner(db, stamp, (devices, stations))
            for row in rows:
                row['readiness'] = _readiness(row, planner)
        identity = {'role': actor['role'], 'name': actor['name']}
    history = _history(authorization)
    return dict(
        **identity,
        as_of=stamp,
        dispatch_snapshots=True,
        continuous_dispatch=True,
        coordinated_dispatch=True,
        city_network=True,
        orders=rows,
        demo_coordinates=demo,
        history=history,
        waypoints=waypoints,
        backlog=sum(counts.get(k, 0) for k in ('pending', 'preparing', 'queued')),
        in_flight=sum(counts.get(k, 0) for k in ('assigned', 'transit')),
        queued=counts.get('queued', 0),
        active=sum(counts.get(k, 0) for k in ACTIVE),
        handover=counts.get('arrived', 0),
        devices=len(devices),
        available=sum(d['available'] for d in devices),
        stations=stations,
        incidents=incidents,
    )


def _document(selection, authorization):
    sample = selection.source == 'sample'
    with authorized(authorization, ('dispatch',) if isinstance(selection, Start) else READERS) as (db, _):
        if selection.route:
            row = _route_row(selection.route.model_dump(), _waypoints(db))
            if not row:
                raise HTTPException(409, '门店或取餐站已变更，请重新选择航线')
            rows = [row]
        else:
            rows = _samples(selection.city_network) if sample else _read_orders(db, selection.items)
        demo = _catalog(rows, sample=sample)
    if error := next((r['problem'] for r in rows if r['problem']), None):
        raise HTTPException(422, error + '，请检查履约配置')
    points = [row[field] for row in rows for field in ('pickup', 'dropoff')]

    def center(field):
        values = [p[field] for p in points]
        return (min(values) + max(values)) / 2

    frame = LocalFrame(center('longitude'), center('latitude'))
    east, north = frame.scales()

    def local(p):
        return [(p['longitude'] - frame.lon) * east, (p['latitude'] - frame.lat) * north]

    positions = {r['station']: local(r['dropoff']) for r in rows}
    if not sample:
        positions = dict(sorted(positions.items(),key=lambda pair:(pair[1],pair[0])))
    sites = [
        {'id': f'站点-{n}', 'name': f'站点-{n}', 'x': x, 'y': y, 'charging_slots': 1}
        for n, (x, y) in enumerate(positions.values(), 1)
    ]
    fleet = [
        {
            'id': f'SIM-{i + 1:02}',
            'station_id': sites[i % len(sites)]['id'],
            'speed_mps': selection.speed_mps,
        }
        for i in range(selection.fleet_size)
    ]
    # Stable tie break for simultaneous orders, independent of random order IDs.
    if selection.source=='orders':
        rows.sort(key=lambda r:(-r['priority'],r['created'],local(r['dropoff']),local(r['pickup']),r['id']))
    orders = [
        {
            'id': f'任务-{i:02}',
            'pickup': local(row['pickup']),
            'dropoff': local(row['dropoff']),
            'payload_kg': row['grams'] / 1000,
            'deadline_minutes': selection.deadline_minutes,
        }
        for i, row in enumerate(rows, 1)
    ]
    try:
        doc = ScenarioDocument(
            name='MOZI 联动推演',
            city_name='深圳示例' if sample else '自选航线' if selection.route else '订单快照',
            center={'lon': frame.lon, 'lat': frame.lat},
            stations=sites,
            drones=fleet,
            orders=orders,
            obstacles=[],
        )
    except ValueError as error:
        raise HTTPException(
            422, '取送点超出仿真范围，请选择相邻站点，确保各点在场景中心十公里内'
        ) from error
    return doc, rows, demo


def _build(doc, method):
    return build_run(
        RunRequest(request_id='platform', strategy=method, order_count=0), doc.model_dump(mode='json')
    )


def _prepare(selection, authorization):
    stamp = now()
    state = None
    matches = {}
    cycle = None
    if selection.mode == 'sandbox' or selection.source == 'sample':
        document, rows, demo = _document(selection, authorization)
        if selection.mode=='continuous':
            cycle = cycles.demo(document,selection)
        documents = dict.fromkeys(METHODS,document)
    else:
        # Revalidate at the current clock. Timings shown in a reviewed run remain
        # relative to its observation, even when saving takes several seconds.
        observed = getattr(selection,'as_of',None)
        if isinstance(selection, Start) and selection.mode=='continuous' and observed is None:
            raise HTTPException(409,'连续调度请先核对业务数据和采集时间')
        if observed is not None and not 0 <= stamp-observed <= 60:
            raise HTTPException(409,'调度快照已超过 60 秒，请重新计算')
        with authorized(authorization, ('dispatch',) if isinstance(selection, Start) else READERS) as (db,_):
            if selection.route:
                row = _route_row(selection.route.model_dump(), _waypoints(db))
                if not row:
                    raise HTTPException(409,'取送点已变更，请重新选择')
                rows = [row]
            else:
                rows = _read_orders(db, selection.items)
            demo = _catalog(rows)
            if error := next((r['problem'] for r in rows if r['problem']),None):
                raise HTTPException(422,error+'，请检查履约配置')
            state = (decisions.manual(rows[0],selection.corridor,selection.deadline_minutes)
                     if selection.route else forecast(db,rows,stamp,selection.deadline_minutes))
            for row,task in zip(rows,state['tasks'],strict=True):
                if device := row.get('trial_device'):
                    task['trial_device'] = device
                    if not any(c['device']==device and c['eligible'] for c in task['candidates']):
                        task['reason'] = task['reason'] or '试选设备不可用，请恢复自动匹配'
        if observed is not None:
            for task in state['tasks']:
                if 'due' in task:
                    task['remaining_seconds'] = task['due']-observed
        if selection.mode=='continuous':
            cycle = cycles.business(rows, state, stamp)
            documents = dict.fromkeys(METHODS,cycle.document)
        else:
            documents = {}
            for method in METHODS:
                documents[method],matches[method] = decisions.compile_wave(rows,state,method,bool(selection.route))
    for index,row in enumerate(rows,1):
        row['task'] = f'任务-{index:02}'
    if selection.coordinated:
        cycle.cooperate(rows)
        if selection.city_network:
            cycle.data['city_network'] = True
    review = dict(source=selection.source,mode=selection.mode,rows=rows,
                  documents=[fingerprint(d) for d in documents.values()])
    if cycle:
        review['continuous'] = cycle.signature()
    if state:
        # Waiting time ticks down; the absolute charging release must stay the same.
        review['resources'] = {k:state[k] for k in ('devices','stations')}
        review['tasks'] = [{k:v for k,v in t.items() if k!='alternatives'} for t in state['tasks']]
        review['waits'] = [[dict(a, seconds=a['seconds']+stamp if a.get('seconds') is not None else None)
                            for a in t['alternatives']] for t in state['tasks']]
    revision = digest(json.dumps(review,ensure_ascii=False,sort_keys=True,allow_nan=False))
    return documents, rows, demo, state, matches, revision, stamp, cycle


@router.post('/preview')
def preview(body: Selection, authorization: str = Header(default='')):
    documents,rows,demo,state,matches,revision,stamp,cycle = _prepare(body,authorization)
    with delivery_api._run_errors():
        plans = [(cycle.build(method,preview=True) if cycle else _build(doc, method)).snapshot()['plan']
                 for method,doc in documents.items()]
    return {
        'revision':revision, 'as_of':stamp, 'mode':body.mode,
        'decision':{**state,'matches':matches} if state and not cycle else None,
        **({'continuous':cycle.describe()} if cycle else {}),
        'source': body.source,
        'routes': rows,
        'plans': [p['optimized'] for p in plans],
        **({'network':plans[0]['network'], 'obstacles':plans[0]['obstacles']} if body.city_network else {}),
        'demo_coordinates': demo,
        'map_tiles': geography([], [])['tiles'],
    }


@router.post('/runs')
def save(body: Start, authorization: str = Header(default='')):
    with authorized(authorization, ('dispatch',)) as (db, actor):
        key = SOURCE + digest(actor['digest'] + '/' + body.request_id)
        items = []
        for item in body.items:
            row = db.execute('SELECT created FROM orders WHERE id=?', (item.id,)).fetchone()
            items.append({'ref': _order_ref(item.id), 'at': row['created'] if row else None,
                          **({'trial_ref':decisions.device_ref(item.trial_device)} if item.trial_device else {}),
                          **item.model_dump(exclude={'id','trial_device'},exclude_none=True)})
    content = {
        **body.model_dump(exclude={'items', 'request_id'}, exclude_none=True),
        'items': items,
        'count': len(CITY_SAMPLES if body.city_network else SAMPLES) if body.source == 'sample' else 1 if body.route else len(body.items),
    }

    review = {}
    if not body.city_network:
        content.pop('city_network',None)
    if not body.coordinated:
        content.pop('coordinated', None)  # Old idempotency receipts omitted this field.

    def build():
        documents, rows, _, state, matches, revision, stamp, cycle = _prepare(body,authorization)
        if revision != body.revision:
            raise HTTPException(409, '订单、设备、站位或航线已变化，请重新计算')
        document = documents[body.strategy]
        if cycle:
            predicted = cycle.build(body.strategy,preview=True)
            if not predicted.jobs:
                raise HTTPException(409,'没有可执行的往返任务，请核对电量、站位和配送时限')
            review.update(fleet_size=len(cycle.devices), devices=cycle.receipt())
            if body.items and body.coordinated:
                review.update(stations=cycle.station_refs, merchants={
                    decisions.device_ref(r['store']):cycle.data['tasks'][r['task']]['merchant'] for r in rows})
            if body.items:
                review['legs'] = [dict(task=row['task'],ref=_order_ref(row['id']),goal=t['goal'],closed=t['closed'],
                                       snapshot_stage=t['stage'], remaining_seconds=t['remaining_seconds'])
                                  for row,t in zip(rows,state['tasks'],strict=True)]
                delay = stamp-body.as_of
                from backend.trip_coordination import by_order
                if any(j['delivered_at'] <= j['deadline_at'] < j['delivered_at']+delay for j in by_order(predicted).values()):
                    raise HTTPException(409,'等待期间预计送达已超时，请重新评估连续调度')
            return cycle.build(body.strategy)
        if state and not document.drones:
            raise HTTPException(409,'当前没有可执行的航段，请先处理限制条件')
        if body.items:
            legs = (decisions.receipt(state,matches[body.strategy]) if state
                    else [{'task':row['task']} for row in rows])
            review.update(fleet_size=len(document.drones),
                          legs=[dict(leg,ref=_order_ref(row['id'])) for row,leg in zip(rows,legs,strict=True)])
        if state and body.source=='orders' and body.as_of and stamp>body.as_of:
            for assignment in matches[body.strategy]:
                if assignment['seconds'] is None:
                    continue
                task = next(t for t,r in zip(state['tasks'],rows) if r['task']==assignment['task'])
                if task['due']-stamp < assignment['seconds'] <= task['remaining_seconds']:
                    raise HTTPException(409,'剩余时间已不足，请重新评估送达时间')
        return _build(document, body.strategy)

    with delivery_api._run_errors():
        run_id = delivery_api.registry.create_linked(key, content, build, evidence=lambda:review)
    return {'id': run_id}


class SyncRequest(Input):
    request_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,100}$')


@router.post('/runs/{run_id}/sync')
def sync_orders(run_id: str, body: SyncRequest, authorization: str = Header(default='')):
    from backend.platform_sync import append_batch
    receipts = _receipts(run_id)
    with authorized(authorization, ('dispatch',)) as (db, actor):
        if not receipts or receipts[0][1]['source'] != 'orders' or not receipts[0][1].get('coordinated'):
            raise HTTPException(409, '仅运行中心创建的业务协同推演支持同步待派单')
        receipt = receipts[0][1]
        command = digest(actor['digest'] + '/' + body.request_id)
        known = {item['ref'] for item in receipt['items']}
        rows = [dict(row,ref=ref) for row in _read_orders(db,queued_only=True)
                if (ref:=_order_ref(row['id'])) not in known]
        _catalog(rows)
        valid = [r for r in rows if not (r['problem'] or r['device'] or r['manual_hold'])]
        state = forecast(db,valid,now(),receipt['deadline_minutes'])
    stations = {s['id']:s for s in state['stations']}
    candidates = list(zip(valid,state['tasks'],strict=True))
    run = delivery_api.get_run(run_id)
    result = {}
    def apply():
        result.update(append_batch(run,receipt,command,candidates,stations,len(rows)-len(valid)))
    delivery_api.persisted_response(run,action=apply,include_plan=False,error_status=409)
    return result
