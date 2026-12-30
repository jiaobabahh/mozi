"""Run one isolated, simulated city workload and retain the evidence for re-analysis."""
import gzip
import hashlib
import json
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from backend import city_dispatch, delivery_rolling
from experiments.performance_benchmark import rss_peak_bytes
from experiments.urban_audit import audit
from experiments.urban_scenario import CONFIG, prepare, read_city


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def measure(fleet, profile, seed, geometry, engine="original"):
    if engine == "filtered":
        from experiments.urban_separation import accelerated
        mode = accelerated()
    elif engine == "original":
        mode = nullcontext()
    else:
        raise ValueError("未知的冲突检查方式")
    city = read_city()
    run, inputs = prepare(city, fleet, profile, seed, geometry)
    dispatch = city_dispatch.dispatch_wave
    waves = []

    def timed(instance, queue, reasons):
        before = len(instance.events)
        start = time.perf_counter_ns()
        dispatch(instance, queue, reasons)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        stats = next((e["optimization"] for e in instance.events[before:]
                      if e["kind"] == "GLOBAL_DISPATCH"), {})
        waves.append(dict(t=instance.elapsed, queued=len(queue), ms=elapsed, **stats))

    # Only instrument this single-use worker. The simulation follows the same
    # event clock, including release, return, deadline and resource checks.
    with mode, patch.object(city_dispatch, "dispatch_wave", timed):
        wall, cpu = time.perf_counter(), time.process_time()
        run.control("start")
        if run.state == "RUNNING":
            delivery_rolling.advance(run, CONFIG["duration_s"] + CONFIG["deadline_s"] + 3600)
        wall, cpu = time.perf_counter() - wall, time.process_time() - cpu
    rss = rss_peak_bytes()
    violations = audit(run)
    events = [(e["time"], e["kind"], e["order_id"]) for e in run.events
              if e["kind"] in ("ORDER_ARRIVED", "ASSIGNED", "REJECTED", "DELIVERED", "RETURNED")]
    rejected = {o["id"]: o["explanation"] for o in run.orders if o["dispatch_status"] == "REJECTED"}
    return dict(fleet=fleet, profile=profile, seed=seed, geometry=geometry, config=CONFIG, engine=engine,
                city_sha256=digest(city), input_sha256=digest(inputs), inputs=inputs,
                scene=run.scenario_document.model_dump(mode="json"),
                nodes=len(run.airways.points), edges=len(run.airways.edges), waves=waves,
                elapsed_s=run.elapsed, end_reason=run.end_reason, metrics=run.metrics(),
                events=events, trips=run.jobs, rejected=rejected, violations=violations,
                result_sha256=digest([run.jobs, events, rejected]), wall_s=wall, cpu_s=cpu,
                peak_rss_mb=rss / 2**20 if rss is not None else None)


if __name__ == "__main__":
    _, output, size, profile, seed, geometry, *mode = sys.argv
    record = measure(int(size), profile, int(seed), geometry, *mode)
    payload = gzip.compress(encode(record), compresslevel=5, mtime=0)
    with Path(output).open("xb") as stream:
        stream.write(payload)
    print(Path(output).name, record["metrics"]["delivered"], round(record["wall_s"], 2),
          "s", len(record["violations"]), "violations", flush=True)
