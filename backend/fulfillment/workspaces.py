"""Read one authorized snapshot. Exercise data never substitutes for a live write."""

from dataclasses import dataclass

from .advisor import advisor, review_report
from .charging import charge_sites, energy_snapshot
from .coordination import coordination, peak_example
from .dispatching import Planner, attach_forecasts, policy
from .fleet import fleet_plan
from .geography import geography
from .operations import operations
from .routing import remaining_range
from .store import digest
from .trial import fleet_exercise, incident_exercise, peak_report
from .views import daily_view, dispatch_overview, incident_view, order_view
from .workflow import ROLES, require, resources

_REPORTS = ('fleet', 'advisor', 'operations')


@dataclass(frozen=True, kw_only=True)
class WorkspaceQuery:
    portal: str
    screen: str
    phase: str
    status: str
    page: int
    q: str
    oid: str
    store: str
    station: str
    pending_key: str
    compact: bool
    scenario: str
    level: str
    days: int
    focus: int
    archive: bool
    objective: str

    def __post_init__(self):
        require(self.page >= 1, '页码必须为正数', 422)
        simulation = self.screen in _REPORTS or self.screen == 'coordination'
        require(
            (not simulation or self.portal == 'dispatch') and (self.scenario == 'live' or simulation),
            '此视图仅适用于调度台',
            422,
        )


def read_workspace(db, actor, query: WorkspaceQuery, *, stamp, scanner):
    role = actor['role']
    identity = dict(as_of=stamp, name=actor['name'], role=role, role_label=ROLES[role])
    if query.screen in _REPORTS:
        data = _report(db, actor, query, stamp)
        view = dict(
            identity,
            screen=query.screen,
            policy=policy(db),
            scanner=scanner,
            open_count=db.execute('SELECT count(*) FROM incidents WHERE closed IS NULL').fetchone()[0],
        )
        view[query.screen] = data
        if query.screen == 'operations':
            view['map_tiles'] = data['tiles']
        return view

    planner = Planner(db, stamp) if role == 'carrier' else None
    if query.portal == 'dispatch' and query.screen == 'overview' and query.compact:
        view = dispatch_overview(db, actor, stamp)
        view['daily'] = daily_view(db, stamp)
    else:
        view = order_view(db, actor, query, stamp, planner)
    view.update(identity)
    if query.portal == 'customer':
        _add_catalog(db, actor, view, query.pending_key)
    elif query.portal == 'partner':
        view['scope'] = actor['scope']
        if role == 'carrier':
            view['devices'] = [d for d in planner.devices if d['carrier'] == actor['scope']]
    else:
        planner = _add_dispatch(db, actor, query, view, stamp, scanner)
    attach_forecasts(db, view['orders'], role, stamp, planner)
    return view


def _report(db, actor, query, stamp):
    peak = query.scenario == 'peak'
    if query.screen == 'fleet':
        return (
            fleet_exercise(stamp, query.objective)
            if peak
            else fleet_plan(db, actor, stamp, query.objective)
        )
    if query.screen == 'advisor':
        require(not (query.archive and peak), '演练不产生业务复盘记录', 422)
        if peak:
            return incident_exercise(stamp, query.focus)
        if query.archive:
            return dict(scenario='live', report=review_report(db, stamp, query.page))
        return advisor(db, actor, stamp, query.page, query.focus)
    require(query.days in (1, 7, 30), '请选择今天、近 7 天或近 30 天', 422)
    if peak:
        return peak_report(stamp, query.days, query.station, query.page)
    return operations(db, stamp, query.days, query.station, query.page)


def _add_catalog(db, actor, view, pending_key):
    # Stable across sessions without including an account name or credential.
    view['receipt_scope'] = digest('mozi-receipts-v1:' + actor['digest'])[:24]
    view['products'] = [dict(row) for row in db.execute('SELECT * FROM products ORDER BY id')]
    view['stations'] = [s['id'] for s in db.execute('SELECT id FROM stations ORDER BY id')]
    if pending_key:
        receipt = db.execute(
            'SELECT id FROM orders WHERE customer=? AND request_key=?', (actor['name'], pending_key)
        ).fetchone()
        view['receipt'] = receipt['id'] if receipt else None


def _add_dispatch(db, actor, query, view, stamp, scanner):
    screen = query.screen
    devices, stations = resources(db, stamp)
    view.update(incident_view(db, query, stamp))
    view.update(devices=devices, stations=stations, screen=screen, policy=policy(db), scanner=scanner)
    # Avoid rescanning devices and station occupancy for each part of the same response.
    planner = None
    if any(o['stage'] in ('queued', 'assigned', 'transit') for o in view['orders']) or (
        screen == 'coordination' and query.scenario == 'live'
    ):
        planner = Planner(db, stamp, (devices, stations))
    if view['policy']['mode'] == 'auto' and (query.compact or screen == 'tasks'):
        for order in view['orders']:
            if order['stage'] == 'queued' and not order['manual_hold']:
                order['dispatch_note'] = planner.waiting_reason(order)
    if screen != 'overview':
        view['map_tiles'] = geography([], [])['tiles']
    if screen == 'resources':
        view['energy'] = energy_snapshot(db, stamp)
        for device in devices:
            device['range_km'] = remaining_range(device)
    elif screen == 'coordination':
        view['batch'] = (
            peak_example(stamp) if query.scenario == 'peak' else coordination(db, planner, stamp)
        )
        if actor['role'] != 'dispatch':
            view['batch']['token'] = None
    elif screen == 'overview':
        view['stores'] = [
            row['store'] for row in db.execute('SELECT DISTINCT store FROM products ORDER BY store')
        ]
        if query.compact:
            view['geography'] = geography(view['stores'], stations)
            charging = {s['id']: s for s in charge_sites(db)}
            for site in view['geography']['sites']:
                if site['field'] == 'station' and site['name'] in charging:
                    site['charging'] = charging[site['name']]
        else:
            view['backlog'] = sum(o['stage'] in ('pending', 'preparing', 'queued') for o in view['orders'])
    return planner
