"""A bounded set-packing search for a single rolling dispatch decision.

Flights are immutable quotes until the caller commits the winning list. Each
reservation order is replayed against a temporary suffix of the actual flight
ledger, so a charger, slot or airspace hold cannot be counted twice.
"""
from dataclasses import dataclass
from inspect import signature
from itertools import permutations
from math import dist, inf

from backend.delivery_policy import DEFAULT_DISTANCE_TOLERANCE, select_candidate

# Deterministic work budgets, not elapsed-time cutoffs (important for replay).
_TOTAL_QUOTES = 800
_SEARCH_NODES = 6000
_RECHECKS = 1200


@dataclass(slots=True)
class _Offer:
    drone: dict
    members: list
    orders: int
    vehicle: int
    base: dict
    key: int


def _cost(job, method):
    return job.get('pickup_m', job['distance_m']) if method == 'nearest' else job['distance_m']


def _compatible(a, b, left, right):
    if left.get('bound') or right.get('bound') or left.get('loaded') or right.get('loaded'):
        return False
    if left.get('merchant') != right.get('merchant'):
        return False
    for field, limit in (('pickup_local', 1), ('dropoff_local', 2500)):
        if field in a and field in b and dist(a[field], b[field]) > limit:
            return False
    return True


class _Round:
    def __init__(self, run, queue, build):
        self.run, self.build = run, build
        self.templates = 'base' in signature(build).parameters
        self.method = run.method
        self.tolerance = getattr(run, 'distance_tolerance', DEFAULT_DISTANCE_TOLERANCE)
        self.initial = len(run.jobs)
        busy = {j['drone_id'] for j in run.jobs
                if 'cancelled_at' not in j and j['return_at'] > run.elapsed}
        unavailable = busy.union(getattr(run, 'emergencies', {}))
        self.fleet = sorted((d for d in run.scene['drones'] if d['id'] not in unavailable),
                            key=lambda d: d['id'])
        tasks = run.continuous['tasks']
        # A later return can face hundreds of waiting orders and many live
        # trajectories. Each quote then needs several conflict checks. During
        # such a wave keep two ranked orders per idle aircraft (at least 12).
        # Deferred orders stay in the caller's queue, never marked infeasible.
        self.crowded = bool(busy) and len(queue) > 40
        self.limited = False
        self.max_quotes = _TOTAL_QUOTES
        if self.crowded:
            width = max(12, 2 * len(self.fleet))
            eligible = [o for o in queue if not tasks[o['id']].get('block')
                        and tasks[o['id']].get('bound') not in unavailable]
            queue = eligible[:width]
            self.limited = len(eligible) > width
            self.max_quotes = 4 * width
        self.queue = queue
        self.rules = [tasks[o['id']] for o in queue]
        self.priority = [r.get('priority', o.get('priority', 0)) for r, o in zip(self.rules, queue)]
        self.masks = [sum(1 << i for i, rule in enumerate(self.rules) if rule.get(key))
                      for key in ('loaded', 'bound')]
        self.masks.extend(sum(1 << i for i, p in enumerate(self.priority) if p == level) for level in (2, 1))
        self.offers = [[] for _ in queue]
        self.cache = {}
        self.evaluated = self.nodes = 0
        self.merit, self.plans = (), []
        self.shortest = inf
        self.large = self.crowded or len(queue) * len(self.fleet) > 80

    def _quote(self, i, j=None):
        members = [self.queue[i]] if j is None else [self.queue[i], self.queue[j]]
        rules = [self.rules[i]] if j is None else [self.rules[i], self.rules[j]]
        if any(rule.get('block') for rule in rules):
            return
        mask = (1 << i) | (0 if j is None else 1 << j)
        weight = sum(o.get('payload_kg', 0) for o in members)
        vehicles = [(k, d) for k, d in enumerate(self.fleet)
                    if weight <= d.get('capacity', inf) + 1e-10
                    and all(not r.get('bound') or r['bound'] == d['id'] for r in rules)]
        # Spread a large queue's quote allowance across all ranks and aircraft.
        # A bound task always keeps its sole admissible vehicle.
        cap = max(2, self.max_quotes // (2 * len(self.queue)))
        if len(vehicles) > cap:
            offset = i % len(vehicles)
            vehicles = (vehicles[offset:] + vehicles[:offset])[:cap]
            self.limited = True
        for k, drone in vehicles:
            if self.evaluated >= self.max_quotes:
                self.limited = True
                return
            self.evaluated += 1
            try:
                job = self.build(drone, members)
            except ValueError:
                continue
            offer = _Offer(drone, members, mask, 1 << k, job, self.evaluated)
            self.offers[i if j is None else min(i, j)].append(offer)

    def enumerate(self):
        for i in range(len(self.queue)):
            self._quote(i)
        # Try adjacent ranks first when not all O(n^2) pairs fit the budget.
        for gap in range(1, len(self.queue)):
            for i in range(len(self.queue) - gap):
                j = i + gap
                if not _compatible(self.queue[i], self.queue[j], self.rules[i], self.rules[j]):
                    continue
                if self.evaluated >= self.max_quotes:
                    self.limited = True
                    return
                self._quote(i, j)
                if self.priority[i] == self.priority[j]:
                    self._quote(j, i)

    def _recheck(self, prefix, offer):
        if not prefix:
            return offer.base
        key = (*prefix, offer.key)
        if key not in self.cache:
            if len(self.cache) >= self.max_checks:
                self.limited = True
                return None
            self.evaluated += 1
            try:
                options = {'base': offer.base} if self.templates else {}
                self.cache[key] = self.build(offer.drone, offer.members, **options)
            except ValueError:
                self.cache[key] = None
        return self.cache[key]

    def greedy(self):
        """Same ranked queue and quotes. Take the first feasible partner, then best vehicle."""
        mask = used = 0
        prefix = ()
        self.max_checks = 40 if self.crowded else 160 if self.large else _RECHECKS
        for i, offers in enumerate(self.offers):
            if mask & (1 << i):
                continue
            if used.bit_count() == len(self.fleet):
                break
            groups = {}
            for offer in offers:
                if not (mask & offer.orders or used & offer.vehicle):
                    groups.setdefault(offer.orders, []).append(offer)
            for pair in sorted(groups, key=lambda m: (-m.bit_count(), m)):
                feasible = []
                for offer in groups[pair]:
                    job = self._recheck(prefix, offer)
                    if job is not None:
                        feasible.append((_cost(job, self.method), job['delivered_at'],
                                         job['drone_id'], (offer, job)))
                if feasible:
                    offer, job = select_candidate(feasible, self.method, self.tolerance)[3]
                    self.run.jobs.append(job)
                    prefix += (offer.key,)
                    mask |= offer.orders
                    used |= offer.vehicle
                    break
        jobs = self.run.jobs[self.initial:]
        self._consider(jobs, self._priority(mask))
        del self.run.jobs[self.initial:]
        return jobs, mask.bit_count()

    def _priority(self, mask):
        return tuple((mask & m).bit_count() for m in self.masks) + (mask.bit_count(),)

    def _consider(self, jobs, priority):
        stops = [p for j in jobs for p in (j.get('manifest') or [j])]
        lateness = [s['delivered_at'] - s['deadline_at'] for s in stops if s['delivered_at'] > s['deadline_at']]
        merit = (*priority, -len(lateness), -sum(lateness), -sum(bool(j.get('review_reason')) for j in jobs))
        if merit < self.merit:
            return
        if merit > self.merit:
            self.merit, self.plans, self.shortest = merit, [], inf
        cost = sum(_cost(j, self.method) for j in jobs)
        self.shortest = min(self.shortest, cost)
        if cost > self._limit():
            return
        eta = sum(p['delivered_at'] for p in stops)
        # The final distance_eta shortlist must use the shortest distance over
        # the whole round, not a chain of pairwise percentage comparisons.
        self.plans.append((cost, eta, jobs))

    def _limit(self):
        return self.shortest * (1 + self.tolerance) if self.method == 'distance_eta' else self.shortest

    def _schedule(self, chosen, priority):
        # Never queue an already airborne commitment behind a fresh departure.
        locked = sum(bool(c.orders & (self.masks[0] | self.masks[1])) for c in chosen)
        fixed, rest = chosen[:locked], chosen[locked:]
        if len(rest) <= 3 and not self.large:
            variants = permutations(rest)
        else:
            variants = [rest]
            if len(rest) > 1:
                self.limited = True
        for variant in variants:
            prefix = ()
            try:
                for offer in (*fixed, *variant):
                    job = self._recheck(prefix, offer)
                    if job is None:
                        break
                    self.run.jobs.append(job)
                    prefix += (offer.key,)
                else:
                    self._consider(self.run.jobs[self.initial:], priority)
            finally:
                del self.run.jobs[self.initial:]
            if len(self.cache) >= self.max_checks:
                self.limited = True
                return

    def search(self):
        self.max_checks = len(self.cache) + (40 if self.crowded else 180 if self.large else _RECHECKS)
        for offers in self.offers:
            offers.sort(key=lambda c: (-len(c.members), _cost(c.base, self.method),
                                       c.base['delivered_at'], c.key))
        available = sum(1 << i for i in range(len(self.queue)))
        self._visit(available, 0, 0, (), 0)

    def _visit(self, left, assigned, used, chosen, cost):
        self.nodes += 1
        seats = 2 * (len(self.fleet) - used.bit_count())
        current = self._priority(assigned)
        upper = tuple(a + min(seats, b) for a, b in zip(current, self._priority(left)))
        target = self.merit[:len(current)]
        if upper < target:
            return
        if upper == target and not any(self.merit[len(current):]) and cost > self._limit():
            return
        if not left or not seats:
            if current >= target:
                self._schedule(chosen, current)
            return
        first = left & -left
        i = first.bit_length() - 1
        for offer in self.offers[i]:
            if used & offer.vehicle or left & offer.orders != offer.orders:
                continue
            self._visit(left ^ offer.orders, assigned | offer.orders, used | offer.vehicle,
                        (*chosen, offer), cost + _cost(offer.base, self.method))
            if self.nodes >= _SEARCH_NODES or len(self.cache) >= self.max_checks:
                self.limited = True
                return
        # Skipping an earlier request can free the only feasible aircraft
        # for a better combination. Never force a locally attractive match.
        self._visit(left ^ first, assigned, used, chosen, cost)

    def winner(self):
        feasible = (p for p in self.plans if p[0] <= self._limit())
        return min(feasible, key=lambda p: (p[1], p[0]))[2]


def optimize(run, queue, build):
    """Return uncommitted flights in reservation order and a same-wave baseline."""
    selection = _Round(run, queue, build)
    try:
        if queue and selection.fleet:
            selection.enumerate()
        greedy, count = selection.greedy()
        if queue and selection.fleet:
            selection.search()
        jobs = selection.winner()
        stats = dict(evaluated=selection.evaluated, limited=selection.limited,
                     assigned=sum(len(j.get('manifest') or [j]) for j in jobs),
                     greedy_assigned=count, distance_m=sum(j['distance_m'] for j in jobs),
                     greedy_distance_m=sum(j['distance_m'] for j in greedy))
        return jobs, stats
    finally:
        del run.jobs[selection.initial:]
