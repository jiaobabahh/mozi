"""Frozen release-time bindings, separate from the backwards-compatible scene schema."""
import math

from backend.delivery_evaluation import validate_release_schedule
from experiments.graduation_scenarios import canonical_hash


def release_fingerprint(input_fingerprint, arrivals):
    return canonical_hash({'input_fingerprint': input_fingerprint, 'arrivals': arrivals})


def make_release_schedules(records, interval):
    if isinstance(interval, bool) or not math.isfinite(interval) or interval < 0:
        raise ValueError('Release interval must be finite and nonnegative')
    schedules = []
    for record in records:
        arrivals = validate_release_schedule(record['document'], [
            {'order_id': order['id'], 'released_at': float(index * interval)}
            for index, order in enumerate(record['document']['orders'])])
        schedules.append({'config_id': record['config_id'], 'seed': record['seed'],
                          'input_fingerprint': record['input_fingerprint'], 'arrivals': arrivals,
                          'release_fingerprint': release_fingerprint(record['input_fingerprint'], arrivals)})
    return {'format': 'delivery-release-schedules-v1', 'interval_seconds': float(interval), 'schedules': schedules}


def validate_release_schedules(document, records, interval):
    """Both raw content and the complete schedule/configuration matrix must match."""
    if document != make_release_schedules(records, interval):
        raise ValueError('Release schedules do not match the frozen scene/interval matrix')
    return {(r['config_id'], r['seed']): r for r in document['schedules']}
