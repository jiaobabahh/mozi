"""Profile a bounded hot interval or compare an original-engine prefix to a finished trial."""
import argparse
import cProfile
import gzip
import json
import pstats
import time
from pathlib import Path

from backend.delivery_rolling import advance
from experiments.urban_benchmark import digest, encode
from experiments.urban_scenario import prepare, read_city
from experiments.urban_verify import verify


def prefix(path, until):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        record = json.load(stream)
    if verify(record) or record.get("engine") != "filtered" or not 0 < until < record["elapsed_s"]:
        raise ValueError("请指定通过校验的加速版记录及有效截点")
    run, _ = prepare(read_city(), record["fleet"], record["profile"], record["seed"], record["geometry"])
    start = time.perf_counter()
    run.control("start")
    advance(run, until)
    wall = time.perf_counter() - start
    actual = [(e["time"], e["kind"], e["order_id"]) for e in run.events
              if e["kind"] in ("ORDER_ARRIVED", "ASSIGNED", "REJECTED", "DELIVERED", "RETURNED")]
    expected = [event for event in record["events"] if event[0] <= until]
    jobs = [job for job in record["trips"] if job["assigned_at"] <= until]
    observed = digest([run.jobs, actual])
    if observed != digest([jobs, expected]):
        raise ValueError("相同时间内的航程或事件存在差异")
    return dict(case=path.name, original_wall_s=wall, until_s=until, arrivals=len(run.orders),
                trips=len(jobs), events=len(actual), prefix_sha256=observed, matched=True)


def profile():
    run, _ = prepare(read_city(), 50, "peak", 42, "city")
    run.control("start")
    advance(run, 535)
    timer = cProfile.Profile()
    timer.runcall(advance, run, 645)
    stats = pstats.Stats(timer)
    entries = []
    for (file, line, name), (_, calls, own, cumulative, _) in stats.stats.items():
        if name in ("_conflict", "_clip", "separate", "dispatch_wave", "candidate", "advance"):
            entries.append(dict(file=Path(file).name, function=name, line=line, calls=calls,
                                own_s=own, cumulative_s=cumulative, cumulative_fraction=cumulative / stats.total_tt))
    return dict(fleet=50, profile="peak", seed=42, geometry="city", start_s=535, end_s=645,
                observed_s=stats.total_tt, functions=entries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--compare", type=Path, help="Check the initial period against a filtered .json.gz")
    parser.add_argument("--until", type=int, default=240)
    args = parser.parse_args()
    result = prefix(args.compare, args.until) if args.compare else profile()
    with args.output.open("xb") as file:
        file.write(encode(result))
    print(result)
