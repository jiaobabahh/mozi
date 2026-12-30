"""Optional broad phase for isolated, fixed-altitude urban study workers.

The production scheduler, delay grid, clipping test and final ledger audit are
unchanged. Only enable this context around a single offline simulation.
"""
from contextlib import contextmanager
from math import dist
from unittest.mock import patch

from backend import trip_coordination as trips


_PAD = '相邻起降或交接时隙'
_AIR = '航段接近'
_DELAYS = range(0, trips.MAX_HOLD + 1, 5)
_ORIGINAL = trips.separate


def _segments(line):
    for segment in line:
        (start, (x, y, z)), (end, (u, v, w)) = segment
        if z != w:
            raise ValueError("城市压测加速仅支持平飞")
        yield (start, end, min(x, u), max(x, u), min(y, v), max(y, v), z, segment)


def _relative(one, two, t, delay):
    # Preserve the interpolation expression and the original operation order.
    (ta, a), (tb, b) = one
    (tc, c), (td, d) = two
    f, g = (t - delay - ta) / (tb - ta), (t - tc) / (td - tc)
    return (a[0] + (b[0] - a[0]) * f - (c[0] + (d[0] - c[0]) * g),
            a[1] + (b[1] - a[1]) * f - (c[1] + (d[1] - c[1]) * g),
            a[2] - c[2])


def _flights(segments, others):
    gap = trips.HORIZONTAL + 1e-6
    for a, b, x0, x1, y0, y1, z, own in segments:
        latest = b + trips.MAX_HOLD
        for key, (c, d, u0, u1, v0, v1, w, other) in others:
            if (latest < c or a > d or abs(z-w) > trips.VERTICAL or
                    u0 > x1 + gap or v0 > y1 + gap or u1 < x0 - gap or v1 < y0 - gap):
                continue
            yield key, a, b, c, d, own, other


def _blocked(pairs, delay, skip):
    for key, a, b, c, d, one, two in pairs:
        if key in skip or b + delay < c or a + delay > d:
            continue
        first = _relative(one, two, max(a + delay, c), delay)
        last = _relative(one, two, min(b + delay, d), delay)
        if trips._clip(first, last, trips.HORIZONTAL, trips.VERTICAL) is not None:
            return True
    return False


def _choose(own, others):
    # In _conflict a pad hit takes precedence for that particular pair. Retain
    # the opposing job identities so the secondary reason is also exact.
    blocked = {}
    for a, b, p in own[0]:
        for key, (pads, _) in others:
            for c, d, q in pads:
                if (b + trips.MAX_HOLD <= c - trips.PAD_GAP or a >= d + trips.PAD_GAP
                        or dist(p, q) >= 10):
                    continue
                for delay in _DELAYS:
                    if b + delay > c - trips.PAD_GAP and a + delay < d + trips.PAD_GAP:
                        blocked.setdefault(delay, set()).add(key)
    if len(blocked) == len(_DELAYS):
        return None
    altitude = own[1][0][0][1][2]
    same_layer = [(key, segment) for key, (_, line) in others
                  if line and abs(line[0][6] - altitude) <= trips.VERTICAL for segment in line]
    pairs = list(_flights(_segments(own[1]), same_layer))
    air = False
    for delay in _DELAYS:
        if delay in blocked:
            continue
        if _blocked(pairs, delay, ()):
            air = True
            continue
        if not delay:
            return 0, ''
        pad = any(t < delay for t in blocked)
        if pad and not air:
            air = any(_blocked(pairs, t, skip) for t, skip in blocked.items() if t < delay)
        return delay, '、'.join(sorted(([ _PAD ] if pad else []) + ([ _AIR ] if air else [])))
    return None


class _Wave:
    def __init__(self):
        self.clock = None
        self.ledger = {}
        self.memo = {}

    def __call__(self, run, job):
        if (not run.city_network or run.continuous['source'] != 'sample' or run.faults
                or run.rolling['airways']['closed'] or job.get('loaded')):
            return _ORIGINAL(run, job)
        if self.clock != (run, run.elapsed):
            self.clock = run, run.elapsed
            self.ledger.clear()
            self.memo.clear()
        others = []
        for peer in run.jobs:
            if (peer['drone_id'] == job['drone_id'] or 'cancelled_at' in peer
                    or peer['return_at'] + trips.PAD_GAP <= job['start']):
                continue
            key = id(peer)
            if key not in self.ledger:
                pads, line = trips._geometry(run, peer)
                # Keep the object alive as the optimizer appends and removes
                # trial reservations during the same wave, preventing id reuse.
                self.ledger[key] = peer, (pads, list(_segments(line)))
            others.append((key, self.ledger[key][1]))
        if not others:
            return
        own = trips._geometry(run, job)
        if not own[1]:
            return _ORIGINAL(run, job)
        key = (tuple(k for k, _ in others), tuple(own[0]), tuple(own[1]))
        if key not in self.memo:
            self.memo[key] = _choose(own, others)
        answer = self.memo[key]
        if answer is None:
            raise ValueError('三分钟内没有可用的错峰起飞时隙')
        delay, reason = answer
        if delay:
            job.update(separation_seconds=delay, separation_reason=reason)
            trips.shift(job, delay)


@contextmanager
def accelerated():
    """Scope the broad phase to a single-process, single-thread offline worker."""
    with patch.object(trips, 'separate', _Wave()):
        yield
