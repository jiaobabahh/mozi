"""Deterministic selection over candidates that already satisfy delivery constraints."""
import math

METHODS = ('shortest', 'nearest', 'distance_eta')
DEFAULT_DISTANCE_TOLERANCE = .05


def validate_policy(method, distance_tolerance):
    if method not in METHODS:
        raise ValueError('Unknown delivery strategy')
    if not math.isfinite(distance_tolerance) or not 0 <= distance_tolerance <= 1:
        raise ValueError('Distance tolerance must be finite and within 0..1')


def select_candidate(feasible, method, distance_tolerance=DEFAULT_DISTANCE_TOLERANCE):
    """Tuple layout: (distance/nearest score, delivered_at, stable drone ID, job)."""
    validate_policy(method, distance_tolerance)
    if not feasible:
        return None
    if method != 'distance_eta':
        return min(feasible, key=lambda item: item[:3])
    shortest = min(item[0] for item in feasible)
    limit = shortest * (1 + distance_tolerance)
    shortlist = [item for item in feasible if item[0] <= limit]
    return min(shortlist, key=lambda item: (item[1], item[0], item[2]))
