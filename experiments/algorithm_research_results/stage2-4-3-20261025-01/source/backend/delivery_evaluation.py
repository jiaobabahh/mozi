"""Deterministic batch evaluation shared by the workbench and offline research."""
import math
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument
from backend.delivery_policy import DEFAULT_DISTANCE_TOLERANCE


def validate_release_schedule(document, release_schedule):
    doc = document if isinstance(document, ScenarioDocument) else ScenarioDocument.model_validate(document)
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
    doc = ScenarioDocument.model_validate(document)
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
