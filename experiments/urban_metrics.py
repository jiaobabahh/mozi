"""Calculate service, queue and cost metrics from the observed city trip ledger."""
from collections import Counter, defaultdict
from math import fsum
from statistics import mean

from backend.trip_coordination import parcels
from experiments.performance_benchmark import percentile


def series(events, window, end):
    # One sample after all events with the same simulation timestamp. A request
    # assigned immediately never occupies the backlog, even for a single tick.
    changes = defaultdict(Counter)
    for t, kind, _ in events:
        changes[t][kind] += 1
    counts = Counter()
    result = []
    for t in sorted({0, window, end, *changes}):
        counts.update(changes[t])
        waiting = counts["ORDER_ARRIVED"] - counts["ASSIGNED"] - counts["REJECTED"]
        result.append(dict(t=t, arrived=counts["ORDER_ARRIVED"], queue=waiting,
                           delivered=counts["DELIVERED"], rejected=counts["REJECTED"]))
    return result


def cost(trips, fleet, end, delivered, config):
    # A joint delivery has two receipts but only one physical round trip.
    km = fsum(j["distance_m"] for j in trips) / 1000
    battery = fsum(j["battery_before"] - j["battery_after"] for j in trips)
    kwh = battery * config["pack_kwh"] / 100 / config["charge_efficiency"]
    hours = max(end, config["duration_s"]) * fleet / 3600
    total = km * config["km_cost"] + kwh * config["kwh_price"] + hours * config["fleet_hour_cost"]
    return dict(distance_km=km, energy_kwh=kwh, fleet_hours=hours, cost_yuan=total,
                cost_per_delivery=total / delivered if delivered else None)


def summarize(record):
    c = record["config"]
    trips, waves = record["trips"], record["waves"]
    end, fleet = record["elapsed_s"], record["fleet"]
    samples = series(record["events"], c["duration_s"], end)
    close = next(s for s in samples if s["t"] == c["duration_s"])
    delivered = samples[-1]["delivered"]
    waits = [j["assigned_at"] - p["created_at"] for j in trips for p in parcels(j)]
    lengths = [p["delivered_at"] - p["created_at"] for j in trips for p in parcels(j)]
    active = peak_active = 0
    for _, delta in sorted((j[key], change) for j in trips
                           for key, change in [("start", 1), ("return_at", -1)]):
        active += delta
        peak_active = max(active, peak_active)
    times = [w["ms"] for w in waves]
    metrics = cost(trips, fleet, end, delivered, c)
    busy = fsum(j["return_at"] - j["start"] for j in trips)
    metrics.update(
        engine=record.get("engine", "original"), orders=len(record["inputs"]),
        delivered=delivered, on_time=record["metrics"]["on_time"], rejected=samples[-1]["rejected"],
        backlog_end=close["queue"], delivered_end=close["delivered"],
        peak_queue=max(s["queue"] for s in samples), series=samples,
        tail_s=max(0, end - c["duration_s"]), wait_p95_s=percentile(waits),
        delivery_p95_s=percentile(lengths), waves=len(waves), dispatch_p95_ms=percentile(times),
        dispatch_max_ms=max(times, default=None), limited_waves=sum(w.get("limited", False) for w in waves),
        evaluated=sum(w.get("evaluated", 0) for w in waves),
        trips=len(trips), pooled_trips=sum(bool(j.get("manifest")) for j in trips),
        staggered_trips=sum(bool(j.get("separation_seconds")) for j in trips),
        charge_count=sum(j["charge_seconds"] > 0 for j in trips),
        peak_active=peak_active, utilization_pct=busy / (36 * metrics["fleet_hours"]),
        active_drones=len({j["drone_id"] for j in trips}),
        orders_per_hour=delivered * 3600 / max(end, c["duration_s"]),
        on_time_pct=100 * record["metrics"]["on_time"] / len(record["inputs"]),
    )
    keys = ("fleet", "profile", "seed", "geometry", "wall_s", "cpu_s", "peak_rss_mb",
            "nodes", "edges", "input_sha256", "result_sha256", "violations")
    return {**{k: record[k] for k in keys}, **metrics}


def aggregate(rows):
    """Pool costs and receipts across seeds. Never pool engines, loads or geometry."""
    groups = defaultdict(list)
    for row in rows:
        groups[row["engine"], row["geometry"], row["profile"], row["fleet"]].append(row)
    for (engine, geometry, profile, fleet), batch in sorted(groups.items()):
        delivered = sum(r["delivered"] for r in batch)
        on_time = sum(r["on_time"] for r in batch)
        orders = sum(r["orders"] for r in batch)
        yield dict(engine=engine, geometry=geometry, profile=profile, fleet=fleet,
                   seeds=" ".join(str(n) for n in sorted(r["seed"] for r in batch)), trials=len(batch),
                   orders=orders, delivered=delivered, on_time=on_time,
                   delivered_end=sum(r["delivered_end"] for r in batch),
                   on_time_pct=100 * on_time / orders, min_pct=min(r["on_time_pct"] for r in batch),
                   max_pct=max(r["on_time_pct"] for r in batch),
                   cost_per_delivery=fsum(r["cost_yuan"] for r in batch) / delivered if delivered else None,
                   mean_peak_queue=mean(r["peak_queue"] for r in batch),
                   mean_utilization_pct=mean(r["utilization_pct"] for r in batch),
                   mean_dispatch_p95_ms=mean(r["dispatch_p95_ms"] for r in batch),
                   mean_wait_p95_s=mean(r["wait_p95_s"] for r in batch) if all(r["delivered"] for r in batch) else None)
