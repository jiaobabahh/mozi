"""Deterministic batch evaluation shared by the workbench and offline research."""
import math
import copy
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument
from backend.delivery_policy import DEFAULT_DISTANCE_TOLERANCE


def _experiment_document(document):
    doc = ScenarioDocument.model_validate(document)
    if doc.dispatch_snapshot:
        raise ValueError('调度快照已确定派单和航线，不能作为策略实验输入')
    return doc


def evaluate_recovery_scenario(document, method, *, fault_plan=(), release_schedule=None,
                               max_reassignments=2, max_sim_seconds=14400, step_seconds=5, store=None):
    """Explicit new protocol; legacy evaluate_scenario/benchmark results stay unchanged."""
    from backend.delivery_benchmark import benchmark_metrics, FaultPlan
    if not 1 <= step_seconds <= 60 or not 0 < max_sim_seconds <= 86400 or math.ceil(max_sim_seconds/step_seconds)>20000:
        raise ValueError('恢复实验推进参数超出范围')
    document = _experiment_document(copy.deepcopy(document)).model_dump(mode='json')
    releases = validate_release_schedule(document, release_schedule) if release_schedule is not None else None
    clock = [0.0]
    run = DeliveryRun(document['center']['lon'], document['center']['lat'], seed=document['seed'],
        city_name=document['city_name'], scenario=document, method=method, clock=lambda:clock[0],
        dispatch_mode='rolling', release_schedule=releases, recovery_enabled=True, max_reassignments=max_reassignments)
    for value in fault_plan:
        f = FaultPlan.model_validate(value)
        run.schedule_fault(f.id,f.kind,f.at,f.order_id,f.drone_id)
    run.control('start',1)
    for step in range(1,math.ceil(max_sim_seconds/step_seconds)+1):
        clock[0]=min(step*step_seconds,max_sim_seconds);run.sync()
        if run.state=='STOPPED':break
    status='COMPLETED' if run.end_reason=='COMPLETED' else 'TIME_LIMIT'
    if run.state!='STOPPED':run.control('stop')
    if store is not None:store.save(run)
    return {'protocol':'delivery-recovery-evaluation-v1','associated_run_id':run.id,'completion_status':status,
        'metrics':benchmark_metrics(run,len(document['orders'])),'recovery_metrics':run.metrics(),
        'snapshot':run._snapshot_current(),'events':copy.deepcopy(run.events),'recovery':copy.deepcopy(run.recovery),
        'faults':copy.deepcopy(run.faults)}


def validate_release_schedule(document, release_schedule):
    doc = _experiment_document(document)
    if not isinstance(release_schedule, list) or len(release_schedule) != len(doc.orders):
        raise ValueError('Release schedule must contain every order exactly once')
    result, previous = [], 0.0
    for order, entry in zip(doc.orders, release_schedule):
        if not isinstance(entry, dict) or set(entry) != {'order_id', 'released_at'} or entry['order_id'] != order.id:
            raise ValueError('Release schedule must preserve the frozen order IDs and sequence')
        value = entry['released_at']
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not previous <= value <= 100000000:
            raise ValueError('Release times must be finite, nonnegative and nondecreasing')
        previous = float(value)
        result.append({'order_id': order.id, 'released_at': previous})
    return result


def evaluate_scenario(document, method, distance_tolerance=DEFAULT_DISTANCE_TOLERANCE, *, release_schedule=None):
    doc = _experiment_document(document)
    arrivals = validate_release_schedule(doc, release_schedule) if release_schedule is not None else None
    clock = [0.0]
    run = DeliveryRun(doc.center.lon, doc.center.lat, seed=doc.seed, city_name=doc.city_name,
                      method=method, clock=lambda: clock[0], scenario=doc.model_dump(mode='json'),
                      distance_tolerance=distance_tolerance, include_scenario_orders=arrivals is None,
                      pending_order_count=len(arrivals) if arrivals is not None else 0)
    run.control('start', 1)
    if arrivals is not None:
        for order, arrival in zip(doc.orders, arrivals):
            clock[0] = arrival['released_at']
            run.add_order(order.pickup, order.dropoff, order.payload_kg, order.deadline_minutes * 60, order_id=order.id)
    clock[0] = max(clock[0], max((job['return_at'] for job in run.jobs), default=0)) + 1
    snapshot = run.snapshot()
    metrics = {**snapshot['metrics'], 'order_count': len(doc.orders),
               'average_wait_seconds': sum(job['start'] - job['created_at'] for job in run.jobs) / len(run.jobs) if run.jobs else None,
               'on_time_rate_all': snapshot['metrics']['on_time'] / len(doc.orders) if doc.orders else None,
               'on_time_rate_accepted': snapshot['metrics']['on_time'] / len(run.jobs) if run.jobs else None}
    return {'strategy': method, **({'distance_tolerance': distance_tolerance} if method == 'distance_eta' else {}),
            **({'release_schedule': arrivals} if arrivals is not None else {}),
            'metrics': metrics, 'orders': snapshot['orders'],
            'events': snapshot['events'], 'plan': snapshot['plan']}
