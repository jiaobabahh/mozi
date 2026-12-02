"""Deterministic batch evaluation shared by the workbench and offline research."""
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import ScenarioDocument


def evaluate_scenario(document, method):
    if method not in ('shortest', 'nearest'):
        raise ValueError('Unknown delivery strategy')
    doc = ScenarioDocument.model_validate(document)
    clock = [0.0]
    run = DeliveryRun(doc.center.lon, doc.center.lat, seed=doc.seed, city_name=doc.city_name,
                      method=method, clock=lambda: clock[0], scenario=doc.model_dump(mode='json'))
    run.control('start', 1)
    clock[0] = max((job['return_at'] for job in run.jobs), default=0) + 1
    snapshot = run.snapshot()
    metrics = {**snapshot['metrics'], 'order_count': len(doc.orders),
               'average_wait_seconds': sum(job['start'] for job in run.jobs) / len(run.jobs) if run.jobs else None,
               'on_time_rate_all': snapshot['metrics']['on_time'] / len(doc.orders) if doc.orders else None,
               'on_time_rate_accepted': snapshot['metrics']['on_time'] / len(run.jobs) if run.jobs else None}
    return {'strategy': method, 'metrics': metrics, 'orders': snapshot['orders'],
            'events': snapshot['events'], 'plan': snapshot['plan']}
