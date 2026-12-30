"""Recheck a frozen urban benchmark ledger without running the scheduler."""
import argparse
import gzip
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from backend.trip_coordination import parcels
from experiments.urban_audit import audit
from experiments.urban_benchmark import digest
from experiments.urban_scenario import CONFIG, prepare, read_city


def _number(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def _match(actual, expected):
    if type(expected) is float:
        return _number(actual) and math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-6)
    return type(actual) is type(expected) and actual == expected


def _restore(run, record):
    """prepare() already emitted ORDER_SUBMITTED. Append only the five saved event kinds."""
    run.jobs = record["trips"]
    run.elapsed = record["elapsed_s"]
    run.state, run.end_reason = "STOPPED", record["end_reason"]
    arrivals = set()
    deadlines = {o["order_id"]: o["deadline_at"] for o in run.rolling["inputs"]}
    previous = 0
    for at, kind, key in record["events"]:
        if kind not in ("ORDER_ARRIVED", "ASSIGNED", "REJECTED", "DELIVERED", "RETURNED"):
            raise ValueError("未知事件")
        if not _number(at) or at < previous or not isinstance(key, str):
            raise ValueError("事件时间或订单编号无效")
        if kind == "REJECTED" and at > deadlines[key] + 1e-6:
            raise ValueError("拒单时间超过截止时刻")
        previous = at
        run.events.append(dict(time=at, kind=kind, order_id=key))
        if kind == "ORDER_ARRIVED":
            arrivals.add(key)
    if not _match(run.elapsed, float(previous)):
        raise ValueError("结束时间与末次事件不符")
    run.rolling["pending"] = []
    jobs = {p["id"]: job for job in run.jobs for p in parcels(job)}
    for item in run.rolling["inputs"]:
        key = item["order_id"]
        if key not in arrivals:
            run.rolling["pending"].append(item["sequence"])
            continue
        job = jobs.get(key)
        order = dict(id=key, created_at=item["release_at"], deadline_at=item["deadline_at"],
                     accepted=job is not None, dispatch_status="REJECTED")
        if job:
            order.update(dispatch_status="ASSIGNED", drone_id=job["drone_id"],
                         trip_id=job["id"], assigned_at=job["assigned_at"])
        run.orders.append(order)
    run.pending_order_count = len(run.rolling["pending"])
    rejected = {o["id"] for o in run.orders if not o["accepted"]}
    if rejected != record["rejected"].keys() or not all(
            isinstance(text, str) and text.strip() for text in record["rejected"].values()):
        raise ValueError("拒单明细与航程不符")


def _check_waves(run, record):
    """Rebuild pre-dispatch queue sizes at arrival, return and expiration boundaries."""
    counts = defaultdict(Counter)
    for at, kind, _ in record["events"]:
        counts[at][kind] += 1
    distance = Counter()
    for job in run.jobs:
        distance[job["assigned_at"]] += job["distance_m"]
    rows = iter(record["waves"])
    deadlines = {o["deadline_at"] for o in run.rolling["inputs"]}
    queued = 0
    for at, events in sorted(counts.items()):
        queued += events["ORDER_ARRIVED"]
        assigned, rejected = events["ASSIGNED"], events["REJECTED"]
        if queued and (events["ORDER_ARRIVED"] or events["RETURNED"] or rejected and at in deadlines):
            row = next(rows, None)
            if (not row or not _match(row["t"], float(at)) or not _match(row["queued"], queued)
                    or not _match(row.get("assigned", 0), assigned)
                    or not _match(row.get("distance_m", 0), float(distance[at]))
                    or not _number(row["ms"]) or type(row.get("limited", False)) is not bool):
                raise ValueError(f"仿真 {at:g} 秒的调度轮次或队列不符")
            if "evaluated" in row or assigned:
                if (type(row["evaluated"]) is not int or row["evaluated"] < 1
                        or type(row["greedy_assigned"]) is not int or not 0 <= row["greedy_assigned"] <= queued
                        or not _number(row["greedy_distance_m"]) or type(row["limited"]) is not bool):
                    raise ValueError("候选搜索统计无效")
        elif assigned or rejected:
            raise ValueError("无调度触发事件")
        queued -= assigned + rejected
    if queued or next(rows, None) is not None:
        raise ValueError("队列未清空或调度轮次重复")
    rss = record["peak_rss_mb"]
    # The archive cannot reproduce the original machine's timing or memory measurements.
    if (not _number(record["wall_s"]) or not _number(record["cpu_s"])
            or rss is not None and not _number(rss)
            or sum(w["ms"] for w in record["waves"]) > record["wall_s"] * 1000 + 1e-3):
        raise ValueError("耗时或内存读数无效")


def _metrics(record):
    releases = {o["id"]: o["release_s"] for o in record["inputs"]}
    durations = sorted(at - releases[key] for at, kind, key in record["events"] if kind == "DELIVERED")
    on_time = sum(t <= CONFIG["deadline_s"] + 1e-6 for t in durations)
    n = len(durations)
    return dict(accepted=n, rejected=len(record["rejected"]), failed=0, delivered=n,
                on_time=on_time, late_delivered=n - on_time, overdue=0,
                average_delivery_seconds=math.fsum(durations) / n if n else None,
                p95_delivery_seconds=durations[math.ceil(n * .95) - 1] if n else None,
                planned_distance_m=math.fsum(t["distance_m"] for t in record["trips"]))


def verify(record: dict) -> list[str]:
    """Return provenance, ledger, timing and metric errors. No dispatch or persistence."""
    errors = []
    try:
        fleet, seed = record["fleet"], record["seed"]
        if type(fleet) is not int or not 1 <= fleet <= 100 or type(seed) is not int:
            raise ValueError("机队数量或随机种子无效")
        city = read_city()
        run, inputs = prepare(city, fleet, record["profile"], seed, record["geometry"])
        if record["city_sha256"] != digest(city) or digest(record["config"]) != digest(CONFIG):
            errors.append("城市输入或实验参数不符")
        if record["input_sha256"] != digest(inputs) or digest(record["inputs"]) != digest(inputs):
            errors.append("需求指纹不符")
        if (digest(record["scene"]) != digest(run.scenario_document.model_dump(mode="json"))
                or not _match(record["nodes"], len(run.airways.points))
                or not _match(record["edges"], len(run.airways.edges))):
            errors.append("场景或航网与冻结输入不符")
        if record["result_sha256"] != digest([record["trips"], record["events"], record["rejected"]]):
            errors.append("产出指纹不符")
        _restore(run, record)
        problems = audit(run)
        errors.extend(problems)
        if problems != record["violations"]:
            errors.append("存档审计结论与复核不符")
        _check_waves(run, record)
        for key, expected in _metrics(record).items():
            if not _match(record["metrics"][key], expected):
                errors.append(f"指标 {key} 与事件或航程不符")
    except (KeyError, ValueError, TypeError, AttributeError, IndexError, ArithmeticError) as error:
        errors.append(f"原始记录缺失或无效，{error}")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="单份 .json.gz 或存放原始记录的目录")
    path = parser.parse_args().path
    files = sorted(path.glob("*.json.gz")) if path.is_dir() else [path]
    if not files:
        parser.error("未找到 .json.gz 记录")
    failed = 0
    for file in files:
        try:
            with gzip.open(file, "rt", encoding="utf-8") as stream:
                errors = verify(json.load(stream))
        except (OSError, EOFError, ValueError) as exc:
            errors = [str(exc)]
        failed += bool(errors)
        print(file.name, " / ".join(errors) if errors else "通过")
    print(f"共 {len(files)} 份，{failed} 份未通过")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
