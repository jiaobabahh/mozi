"""The only link from a fulfillment snapshot to a SkyMind experiment.

Every read of the order book is authorized and query-only. The experiment
contains synthetic identifiers and a virtual fleet. Its receipt is committed
alongside the SkyMind run, with no write in the opposite direction.
"""

from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from algorithms.city_delivery import LocalFrame
from backend import delivery_api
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


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class Item(Input):
    id: str = Field(min_length=1, max_length=80)
    version: int = Field(ge=1)


class Route(Input):
    pickup: str = Field(pattern=r'^[a-f0-9]{64}$')
    dropoff: str = Field(pattern=r'^[a-f0-9]{64}$')
    grams: int = Field(ge=1, le=100_000)


class Selection(Input):
    source: Literal['orders', 'sample', 'route']
    route: Route | None = None
    items: list[Item] = Field(default_factory=list, max_length=8)
    fleet_size: int = Field(default=2, ge=1, le=4)
    speed_mps: int = Field(default=14, ge=5, le=25)
    deadline_minutes: int = Field(default=20, ge=1, le=180)

    @model_validator(mode='after')
    def validate_items(self):
        if (self.route is not None) != (self.source == 'route'):
            raise ValueError('只有自选航线可以指定门店、取餐站和试算重量')
        if bool(self.items) != (self.source == 'orders') or len({i.id for i in self.items}) != len(
            self.items
        ):
            raise ValueError('业务推演需要选择不重复的订单，示例不能混入业务订单')
        return self


class Start(Selection):
    strategy: Literal['shortest', 'nearest', 'distance_eta']
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')
    request_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,100}$')


def _order_ref(oid):
    # Do not copy fulfillment identifiers to the experiment store.
    return digest('mozi-order/' + oid)


def _read_orders(db, items=None):
    fields = """SELECT o.id,o.version,o.stage,o.store,o.station,o.priority,o.device,o.product,o.manual_hold,w.grams
                FROM orders o LEFT JOIN parcel_weights w ON w.product=o.product"""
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
        rows.append(dict(row))
    return rows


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


def _samples():
    return [
        {'id': f'DEMO-{i:02}', 'store': start, 'station': end, 'grams': weight}
        for i, (start, end, weight) in enumerate(SAMPLES, 1)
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
        catalog = _waypoints(db) if any(r['source'] == 'route' for _, r in receipts) else None
    history = []
    for summary, receipt in receipts:
        sources = []
        route = receipt.get('route')
        row = _route_row(route, catalog) if route else None
        for n, item in enumerate(receipt['items'], 1):
            current = known.get(item['ref'])
            if current:
                sources.append(
                    {**current, 'task': f'任务-{n:02}', 'changed': current['version'] != item['version']}
                )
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
                'sources': sources,
                'route': route,
                'labels': [{'task': '任务-01', 'store': row['store'], 'station': row['station']}]
                if row
                else [],
                'fleet_size': receipt['fleet_size'],
                'speed_mps': receipt['speed_mps'],
                'deadline_minutes': receipt['deadline_minutes'],
                'planned': receipt['count'],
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
    if rows and rows[0]['source'] == 'sample':
        rows[0]['labels'] = [
            {'task': f'任务-{n:02}', 'store': start, 'station': end}
            for n, (start, end, _) in enumerate(SAMPLES, 1)
        ]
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
            rows = _samples() if sample else _read_orders(db, selection.items)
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


def _review_id(document, selection):
    # Two orders at the same shop can have identical waypoints and payload.
    # Bind approval to the ordered list of source versions as well as geometry.
    refs = '/'.join(f'{_order_ref(item.id)}:{item.version}' for item in selection.items)
    if selection.route:
        refs = selection.route.pickup + '/' + selection.route.dropoff
    return digest(f'{selection.source}/{fingerprint(document)}/{refs}')


@router.post('/preview')
def preview(body: Selection, authorization: str = Header(default='')):
    document, rows, demo = _document(body, authorization)
    with delivery_api._run_errors():
        plans = [_build(document, method).snapshot()['plan']['optimized'] for method in METHODS]
    return {
        'revision': _review_id(document, body),
        'source': body.source,
        'routes': rows,
        'plans': plans,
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
            items.append(
                {'ref': _order_ref(item.id), 'version': item.version, 'at': row['created'] if row else None}
            )
    content = {
        **body.model_dump(exclude={'items', 'request_id'}, exclude_none=True),
        'items': items,
        'count': len(SAMPLES) if body.source == 'sample' else 1 if body.route else len(body.items),
    }

    def build():
        document, _, _ = _document(body, authorization)
        if _review_id(document, body) != body.revision:
            raise HTTPException(409, '推演条件已变化，请按当前坐标、重量与参数重新计算')
        return _build(document, body.strategy)

    with delivery_api._run_errors():
        run_id = delivery_api.registry.create_linked(key, content, build)
    return {'id': run_id}
