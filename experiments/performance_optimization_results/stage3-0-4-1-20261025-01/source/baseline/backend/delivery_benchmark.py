"""Frozen benchmark protocol over the existing software-only delivery runtime.

No live-run registry, wall-time driver, global RNG, or alternative dispatcher.
"""
import copy
import hashlib
import importlib.metadata
import json
import math
import platform
from threading import BoundedSemaphore
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import Field, model_validator

from backend.build_info import capture_build_info
from backend.delivery_evaluation import validate_release_schedule
from backend.delivery_policy import DEFAULT_DISTANCE_TOLERANCE, METHODS, validate_policy
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument, ScenarioModel

ENGINE_VERSION = 'delivery-benchmark-v1'
# Match /api/build semantics: identify loaded source, never relabel an old
# Python process with files edited on disk after that process imported code.
_SOURCE_BUILD = capture_build_info()
_execution_slot = BoundedSemaphore(1)

METRIC_DEFINITIONS = {
    **{key: {'unit': 'orders', 'scope': scope} for key, scope in {
        'order_count': 'All frozen scenario orders, including unreleased',
        'released_count': 'Orders released by observation cutoff',
        'unreleased_count': 'Frozen orders not yet released',
        'accepted_count': 'Accepted orders, including failed or unfinished',
        'delivered_count': 'Observed successful deliveries, including late',
        'rejected_count': 'Released orders rejected at dispatch',
        'failed_count': 'Accepted orders with observed FAILED outcome',
        'on_time_count': 'Successful deliveries at or before deadline',
        'late_delivered_count': 'Successful deliveries after deadline',
        'overdue_count': 'Accepted not-yet-delivered nonfailed orders past deadline',
        'pending_count': 'All orders minus delivered, rejected and failed',
        'delivery_sample_count': 'Denominator for delivery duration statistics',
        'departed_count': 'Observed DEPARTED orders, denominator for waiting time',
    }.items()},
    **{f'on_time_rate_{name}': {'unit': 'ratio_0_to_1', 'numerator': 'on_time_count', 'denominator': denominator}
       for name, denominator in [('all', 'order_count'), ('accepted', 'accepted_count'), ('delivered', 'delivered_count')]},
    'average_delivery_seconds': {'unit': 'simulation_seconds', 'scope': 'Mean delivery minus release time; successful delivered only'},
    'p95_delivery_seconds': {'unit': 'simulation_seconds', 'scope': 'Nearest-rank ceil(0.95*N), successful delivered only'},
    'average_wait_seconds': {'unit': 'simulation_seconds', 'scope': 'Mean actual departure minus release, observed departures only'},
    'executed_horizontal_distance_m': {'unit': 'm', 'scope': 'Executed piecewise model trajectory, truncated at fault/cutoff; excludes emergency vertical descent'},
    'planned_distance_m': {'unit': 'm', 'scope': 'Full accepted round-trip plans, INCLUDING cancelled/unexecuted legs; not executed distance'},
    'observed_sim_seconds': {'unit': 'simulation_seconds', 'scope': 'Last observed clock, including incomplete runs'},
    'simulation_end_time_seconds': {'unit': 'simulation_seconds', 'scope': 'Natural completion time, zero for empty; null if time-limited'},
    'fault_event_count': {'unit': 'events', 'scope': 'FAULT_TRIGGERED only; excludes planned/skipped'},
    'energy_consumption_wh': {'unit': 'Wh', 'scope': 'Unsupported: always null; battery percent plus recharging is insufficient'},
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False, separators=(',', ':')).encode()).hexdigest()


class FaultPlan(ScenarioModel):
    id: str = Field(min_length=1, max_length=100)
    kind: Literal['DRONE_FAILURE', 'ROUTE_UNREACHABLE']
    at: float = Field(ge=0, le=100000000, strict=True)
    order_id: str | None = None
    drone_id: str | None = None


class Release(ScenarioModel):
    order_id: str
    released_at: float = Field(ge=0, le=100000000, strict=True)


class BenchmarkScenario(ScenarioModel):
    schema_version: Literal[1] = 1
    scenario_id: str = Field(min_length=1, max_length=100)
    scenario_version: Literal['delivery-scenario-v1'] = 'delivery-scenario-v1'
    document: ScenarioDocument
    release_schedule: list[Release] | None = None
    fault_plan: list[FaultPlan] = Field(default_factory=list, max_length=100)
    simulation_start_seconds: Literal[0] = 0
    step_seconds: float = Field(default=5, ge=1, le=60, strict=True)
    max_sim_seconds: float = Field(default=14400, gt=0, le=86400, strict=True)
    distance_tolerance: float = Field(default=DEFAULT_DISTANCE_TOLERANCE, ge=0, le=1, strict=True)

    @model_validator(mode='after')
    def validate_protocol(self):
        if self.release_schedule is None:
            self.release_schedule = [Release(order_id=o.id, released_at=0) for o in self.document.orders]
        validate_release_schedule(self.document, [r.model_dump() for r in self.release_schedule])
        if math.ceil(self.max_sim_seconds / self.step_seconds) > 20000:
            raise ValueError('At most 20000 clock steps per strategy')
        releases = {r.order_id: r.released_at for r in self.release_schedule}
        drones = {d.id for d in self.document.drones}
        if len({f.id for f in self.fault_plan}) != len(self.fault_plan):
            raise ValueError('Fault IDs must be unique')
        for fault in self.fault_plan:
            if bool(fault.order_id) == bool(fault.drone_id):
                raise ValueError('Fault must target exactly one order or drone')
            if fault.order_id:
                if fault.order_id not in releases or fault.at < releases[fault.order_id]:
                    raise ValueError('Fault order must exist and be released by its trigger time')
                # The runtime emits equal-time takeoff before a subsequently
                # registered fault. Do not silently promise a preflight injection.
                if fault.kind == 'ROUTE_UNREACHABLE' and fault.at == releases[fault.order_id] > 0:
                    raise ValueError('Delayed preflight fault must be after release (or use a drone target)')
            elif fault.drone_id not in drones:
                raise ValueError('Fault drone does not exist')
        return self


def runtime_version():
    return {'engine': ENGINE_VERSION, 'runtime_source_sha256': _SOURCE_BUILD['runtime_source_sha256'],
            'source_files': copy.deepcopy(_SOURCE_BUILD['source_files']), 'python': platform.python_version(),
            'packages': {name: importlib.metadata.version(name) for name in ('pydantic', 'fastapi')}}


def benchmark_metrics(run, order_count):
    """Observed outcomes; future planned deliveries are never observations."""
    observed = run.metrics()
    departed = {e['order_id'] for e in run.events if e['kind'] == 'DEPARTED'}
    waits = [j['start'] - j['created_at'] for j in run.jobs if j['id'] in departed]
    if run.recovery is not None:
        first = {}
        for event in run.events:
            if event['kind'] == 'DEPARTED':
                first.setdefault(event['order_id'], event['time'])
        waits = [first[o['id']] - o['created_at'] for o in run.orders if o['id'] in first]
    east, north = run.frame.scales()
    flown = 0.0
    # Integrate executed portions of the runtime's recorded piecewise trajectory,
    # not straight chords between sparse samples or future planned legs.
    distance_jobs = [a['job'] for a in run.recovery['attempts']] if run.recovery is not None else run.jobs
    for job in distance_jobs:
        until = min(run.elapsed, job.get('cancelled_at', run.elapsed))
        for a, b in zip(job['timeline'], job['timeline'][1:]):
            if until <= a['time']:
                break
            fraction = min(1, (until - a['time']) / max(1e-9, b['time'] - a['time']))
            flown += math.hypot((b['lon'] - a['lon']) * east, (b['lat'] - a['lat']) * north) * fraction
    return {
        'order_count': order_count, 'released_count': len(run.orders),
        'unreleased_count': order_count - len(run.orders), 'accepted_count': observed['accepted'],
        'delivered_count': observed['delivered'], 'rejected_count': observed['rejected'],
        'failed_count': observed['failed'], 'on_time_count': observed['on_time'],
        'late_delivered_count': observed['late_delivered'], 'overdue_count': observed['overdue'],
        'pending_count': order_count - observed['delivered'] - observed['failed'] - observed['rejected'],
        'on_time_rate_all': observed['on_time'] / order_count if order_count else None,
        'on_time_rate_accepted': observed['on_time'] / observed['accepted'] if observed['accepted'] else None,
        'on_time_rate_delivered': observed['on_time'] / observed['delivered'] if observed['delivered'] else None,
        'delivery_sample_count': observed['delivered'],
        'average_delivery_seconds': observed['average_delivery_seconds'],
        'p95_delivery_seconds': observed['p95_delivery_seconds'],
        'departed_count': len(waits), 'average_wait_seconds': sum(waits) / len(waits) if waits else None,
        'executed_horizontal_distance_m': flown, 'planned_distance_m': observed['planned_distance_m'],
        'observed_sim_seconds': run.elapsed,
        'simulation_end_time_seconds': run.elapsed if run.end_reason == 'COMPLETED' or not order_count else None,
        'fault_event_count': sum(e['kind'] == 'FAULT_TRIGGERED' for e in run.events),
        'energy_consumption_wh': None,
    }


def evaluate_strategy(scenario, algorithm, *, comparison_id, store=None, version=None):
    """Independent deterministic execution; optional archive uses existing history/export."""
    spec = BenchmarkScenario.model_validate(copy.deepcopy(
        scenario.model_dump(mode='json') if isinstance(scenario, BenchmarkScenario) else scenario))
    validate_policy(algorithm, spec.distance_tolerance)
    frozen = spec.model_dump(mode='json')
    clock = [0.0]
    run = DeliveryRun(spec.document.center.lon, spec.document.center.lat,
                      seed=spec.document.seed, city_name=spec.document.city_name, method=algorithm,
                      scenario=copy.deepcopy(frozen['document']), clock=lambda: clock[0],
                      include_scenario_orders=False, pending_order_count=len(spec.document.orders),
                      distance_tolerance=spec.distance_tolerance)
    run.id = uuid5(NAMESPACE_URL, f'mozi-benchmark:{comparison_id}:{algorithm}').hex
    initial_state_fingerprint = digest(run.to_record()['scene'])
    registered, released = set(), 0

    def release_due(at):
        nonlocal released
        # Reserve one external-work barrier until this release batch and its
        # fault registrations are complete. A last rejected order must not end
        # the run inside schedule_fault.sync() before its fault is registered.
        run.pending_order_count += 1
        try:
            while released < len(spec.document.orders) and spec.release_schedule[released].released_at <= at:
                order = spec.document.orders[released]
                run.add_order(order.pickup, order.dropoff, order.payload_kg,
                              order.deadline_minutes * 60, order_id=order.id)
                released += 1
            known = {o['id'] for o in run.orders}
            for fault in sorted(spec.fault_plan, key=lambda f: (f.at, f.id)):
                if fault.id not in registered and (fault.drone_id or fault.order_id in known):
                    run.schedule_fault(fault.id, fault.kind, fault.at, fault.order_id, fault.drone_id)
                    registered.add(fault.id)
        finally:
            run.pending_order_count -= 1

    release_due(0)
    if not spec.document.orders:
        status = 'EMPTY'
        run.control('stop')
    else:
        run.control('start', 1)
        # Event-aligned releases plus bounded integer-indexed steps: no sleeps,
        # accumulating floating error, or algorithm-dependent RNG consumption.
        boundaries = {min(i * spec.step_seconds, spec.max_sim_seconds)
                      for i in range(1, math.ceil(spec.max_sim_seconds / spec.step_seconds) + 1)}
        boundaries.update(r.released_at for r in spec.release_schedule if r.released_at <= spec.max_sim_seconds)
        for at in sorted(boundaries):
            if run.state == 'STOPPED':
                break
            clock[0] = at
            run.sync()
            if run.state != 'STOPPED':
                release_due(at)
                run.sync()
        status = 'COMPLETED' if run.end_reason == 'COMPLETED' else 'TIME_LIMIT'
        if run.state != 'STOPPED':
            # Keep runtime's compatible MANUAL stop reason; comparison explicitly
            # distinguishes the harness cutoff from natural completion/user input.
            run.control('stop')
    snapshot = run.snapshot()
    faults = copy.deepcopy(run.faults)
    faults += [{**f.model_dump(), 'status': 'NOT_REGISTERED', 'reason': 'Target order not released before cutoff'}
               for f in spec.fault_plan if f.id not in registered]
    warnings = ['Software simulation only; energy (Wh) is not supported; distances are horizontal model distances.']
    if status != 'COMPLETED':
        warnings.append(f'Benchmark harness stopped: {status}; runtime MANUAL is not a natural completion.')
    if any(f['status'] != 'TRIGGERED' for f in faults):
        warnings.append('Some planned faults did not trigger; inspect per-fault status and reason.')
    behavior = {'metrics': benchmark_metrics(run, len(spec.document.orders)), 'orders': snapshot['orders'],
                'drones': snapshot['drones'], 'faults': faults, 'events': copy.deepcopy(run.events),
                'plan': snapshot['plan'], 'completion_status': status, 'warnings': warnings}
    if store is not None:
        store.save(run)
    conditions = {k: v for k, v in frozen.items() if k != 'distance_tolerance'}
    return {'comparison_id': comparison_id, 'scenario_id': spec.scenario_id,
            'scenario_fingerprint': digest(frozen), 'initial_conditions_fingerprint': digest(conditions),
            'initial_state_fingerprint': initial_state_fingerprint,
            'seed': spec.document.seed, 'algorithm': algorithm,
            'policy_parameters': {'distance_tolerance': spec.distance_tolerance} if algorithm == 'distance_eta' else {},
            'runtime_version': copy.deepcopy(version or runtime_version()),
            'associated_run_id': run.id, 'runtime_end_reason': run.end_reason,
            'termination_source': 'runtime' if status == 'COMPLETED' else 'benchmark_harness',
            'result_fingerprint': digest(behavior), **behavior}


class BenchmarkBusy(ValueError):
    pass


def create_comparison(store, request_id, scenario):
    """Idempotent single-task execution, isolated from the real-time registry.

    A retry returns the same report, including interrupted/failed reports. Starting
    a fresh repetition requires a new request ID, never overwrites a prior child.
    """
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
        raise ValueError('Request ID must contain 1..100 characters')
    spec = BenchmarkScenario.model_validate(copy.deepcopy(
        scenario.model_dump(mode='json') if isinstance(scenario, BenchmarkScenario) else scenario))
    frozen = spec.model_dump(mode='json')
    if not _execution_slot.acquire(blocking=False):
        raise BenchmarkBusy('Another benchmark is running; retry later')
    try:
        item, created = store.workbench_create('comparison', request_id, frozen, {
            'format': 'delivery-comparison-v1', 'status': 'PENDING', 'error': None,
            'scenario_id': spec.scenario_id, 'scenario_fingerprint': digest(frozen),
            'seed': spec.document.seed, 'document': frozen, 'algorithms': list(METHODS),
            'runtime_version': runtime_version(), 'metric_definitions': METRIC_DEFINITIONS,
            'null_semantics': 'No observations, zero denominator, unsupported, or unfinished end time; never imputed as zero',
            'result': [],
        })
        if not created:
            return item
        item = store.comparison_update(item['id'], status='RUNNING', comparison_id=item['id'])
        results = []
        try:
            for method in METHODS:
                results.append(evaluate_strategy(spec, method, comparison_id=item['id'],
                                                 store=store, version=item['runtime_version']))
                item = store.comparison_update(item['id'], result=copy.deepcopy(results))
            return store.comparison_update(item['id'], status='FINISHED')
        except Exception as error:
            # Previously committed runs remain available even if a later strategy
            # fails. Never replace missing observations with zeros.
            return store.comparison_update(item['id'], status='FAILED', error=f'{method}: {type(error).__name__}: {error}')
    finally:
        _execution_slot.release()
