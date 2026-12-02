"""Run paired simulator benchmarks: python -m experiments.run_comparison."""

import argparse
import csv
import json
import math
import platform
import random
import statistics
import time
from dataclasses import asdict
from pathlib import Path

from algorithms.a_star_3d import AStar3DPlanner, NoSafePathError, ObstacleCylinder
from algorithms.conflict_resolver import AirspaceConflictResolver
from algorithms.task_scheduler import ContractNetScheduler
from backend.compliance import FlightComplianceEngine
from backend.simulator import METERS_PER_DEGREE_LAT, METERS_PER_DEGREE_LON


def geo(x, y, z=100):
    return (114 + x / METERS_PER_DEGREE_LON, 22.5 + y / METERS_PER_DEGREE_LAT, z)


def coordinate(x, y, z=100):
    return dict(zip(("lon", "lat", "alt"), geo(x, y, z)))


def make_cases(seed, count):
    rng = random.Random(seed)
    cases = []
    for i in range(count):
        kind = ("clear", "blocked", "multiple", "invalid_goal")[i % 4]
        distance = rng.uniform(1400, 2200)
        obstacles = []
        if kind != "clear":
            obstacles.append(ObstacleCylinder(*geo(distance / 2, rng.uniform(-30, 30))[:2],
                                              rng.uniform(100, 180), 0, 240))
        if kind == "multiple":
            obstacles.append(ObstacleCylinder(*geo(distance * .75, -100)[:2], 100, 0, 260))
        if kind == "invalid_goal":
            obstacles.append(ObstacleCylinder(*geo(distance, 0)[:2], 100, 0, 240))
        candidates = []
        for j in range(6):
            candidates.append({"id": f"UAV-{j}", **coordinate(rng.uniform(-2500, 2500), rng.uniform(-1500, 1500)),
                               "battery": rng.uniform(15, 100), "speed": 20,
                               "uom_registration_id": f"SIM-UOM-{j}",
                               "airworthiness_cert_valid": rng.random() > .15,
                               "payload_capacity_kg": rng.choice([1, 3, 5]),
                               "task_load_penalty": rng.choice([0, 15, 30])})
        task = {"id": f"TASK-{i}", "payload_kg": rng.choice([1, 2, 4]),
                "waypoints": [coordinate(0, 0), coordinate(800, 0)]}
        encounter = ("head_on", "crossing", "parallel", "diverging", "vertical")[i % 5]
        separation = rng.uniform(400, 900)
        a = {"id": "A", **coordinate(0, 0), "heading": 90, "speed": 25}
        b = {"id": "B", **coordinate(separation, 0), "heading": 270, "speed": 25}
        if encounter == "crossing":
            b.update(coordinate(separation / 2, -separation / 2), heading=0)
        elif encounter == "parallel":
            b["heading"] = 90
        elif encounter == "diverging":
            a["heading"], b["heading"] = 270, 90
        elif encounter == "vertical":
            b["alt"] = 500
        cases.append({"id": i, "path_kind": kind, "start": geo(0, 0), "goal": geo(distance, 0),
                      "obstacles": [asdict(o) for o in obstacles], "task": task,
                      "candidates": candidates, "encounter": encounter, "pair": [a, b]})
    return cases


def path_length(route):
    return sum(math.sqrt(((b[0]-a[0])*METERS_PER_DEGREE_LON)**2 +
                         ((b[1]-a[1])*METERS_PER_DEGREE_LAT)**2 + (b[2]-a[2])**2)
               for a, b in zip(route, route[1:]))


def future_min_distance(a, b, horizon=20):
    # Independent constant-velocity reference, bounded to the observation window.
    position = [(b["lon"]-a["lon"])*METERS_PER_DEGREE_LON,
                (b["lat"]-a["lat"])*METERS_PER_DEGREE_LAT, b["alt"]-a["alt"]]
    velocity = [b["speed"]*math.sin(math.radians(b["heading"]))-a["speed"]*math.sin(math.radians(a["heading"])),
                b["speed"]*math.cos(math.radians(b["heading"]))-a["speed"]*math.cos(math.radians(a["heading"])), 0]
    squared = sum(v*v for v in velocity)
    closest = min(horizon, max(0, -sum(p*v for p, v in zip(position, velocity))/squared)) if squared else 0
    return math.sqrt(sum((p+v*closest)**2 for p, v in zip(position, velocity)))


def run(cases):
    rows = []
    planner = AStar3DPlanner()
    scheduler = ContractNetScheduler(FlightComplianceEngine())
    resolver = AirspaceConflictResolver()
    for case in cases:
        obstacles = [ObstacleCylinder(**o) for o in case["obstacles"]]
        start, goal = tuple(case["start"]), tuple(case["goal"])
        for method in ("straight", "astar_3d"):
            began = time.perf_counter()
            error = ""
            try:
                route = [start, goal] if method == "straight" else planner.plan(start, goal, obstacles)
            except NoSafePathError as exc:
                route, error = [], str(exc)
            elapsed = (time.perf_counter()-began)*1000
            safe = planner.route_is_safe(route, obstacles)
            rows.append({"experiment": "path", "case_id": case["id"], "scenario": case["path_kind"],
                         "method": method, "runtime_ms": elapsed, "success": safe,
                         "route_returned": bool(route), "unsafe_route": bool(route) and not safe,
                         "path_m": path_length(route) if safe else None,
                         "detour_ratio": path_length(route)/path_length([start, goal]) if safe else None,
                         "error": error})
        began = time.perf_counter()
        result = scheduler.dispatch_tender(case["task"], case["candidates"], [])
        audit_ms = (time.perf_counter()-began)*1000
        eligible = [b for b in result["all_bids"] if b["qualified"]]
        for method in ("contract_net", "nearest_qualified"):
            began = time.perf_counter()
            winner = min(eligible, key=lambda b: (b["distance_km"], b["uav_id"])) if eligible else None
            if method == "contract_net":
                winner = next((b for b in eligible if b["uav_id"] == result["winner_id"]), None)
            rows.append({"experiment": "dispatch", "case_id": case["id"], "scenario": "mixed_fleet",
                         "method": method, "runtime_ms": audit_ms+(time.perf_counter()-began)*1000,
                         "success": winner is not None, "winner_id": winner["uav_id"] if winner else None,
                         "bid_cost": winner["bid_cost"] if winner else None,
                         "distance_km": winner["distance_km"] if winner else None})
        a, b = case["pair"]
        truth = future_min_distance(a, b) < resolver.ta_dist
        for method in ("predictive", "distance_only"):
            began = time.perf_counter()
            detected = resolver.evaluate_pair(a, b) is not None if method == "predictive" else math.dist(
                (a["lon"]*METERS_PER_DEGREE_LON, a["lat"]*METERS_PER_DEGREE_LAT, a["alt"]),
                (b["lon"]*METERS_PER_DEGREE_LON, b["lat"]*METERS_PER_DEGREE_LAT, b["alt"])) < resolver.ta_dist
            rows.append({"experiment": "conflict", "case_id": case["id"], "scenario": case["encounter"],
                         "method": method, "runtime_ms": (time.perf_counter()-began)*1000,
                         "success": detected == truth, "truth": truth, "detected": detected,
                         "tp": int(truth and detected), "fp": int(not truth and detected),
                         "fn": int(truth and not detected), "tn": int(not truth and not detected)})
    return rows


def summarize(rows):
    summary = []
    for experiment, method in sorted({(r["experiment"], r["method"]) for r in rows}):
        group = [r for r in rows if (r["experiment"], r["method"]) == (experiment, method)]
        item = {"experiment": experiment, "method": method, "samples": len(group),
                "success_rate": statistics.mean(r["success"] for r in group)}
        for metric in ("runtime_ms", "path_m", "detour_ratio", "bid_cost", "distance_km"):
            values = [r[metric] for r in group if r.get(metric) is not None]
            if values:
                item[metric+"_mean"] = statistics.mean(values)
                item[metric+"_std"] = statistics.stdev(values) if len(values) > 1 else 0
        if experiment == "path":
            item["unsafe_routes"] = sum(r["unsafe_route"] for r in group)
        if experiment == "conflict":
            for key in ("tp", "fp", "fn", "tn"):
                item[key] = sum(r[key] for r in group)
            item["precision"] = item["tp"]/(item["tp"]+item["fp"]) if item["tp"]+item["fp"] else None
            item["recall"] = item["tp"]/(item["tp"]+item["fn"]) if item["tp"]+item["fn"] else None
        summary.append(item)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261013)
    parser.add_argument("--cases", type=int, default=40)
    parser.add_argument("--output", type=Path, default=Path("experiments/results"))
    parser.add_argument("--input", type=Path, help="Replay a saved scenarios.json; overrides seed and cases")
    args = parser.parse_args()
    if args.cases < 1:
        parser.error("--cases must be positive")
    dataset = json.loads(args.input.read_text(encoding="utf-8")) if args.input else {
        "source": "synthetic_simulation", "seed": args.seed, "cases": make_cases(args.seed, args.cases)}
    rows = run(dataset["cases"])
    summary = summarize(rows)
    args.output.mkdir(parents=True, exist_ok=True)
    for name, value in (("scenarios.json", dataset), ("summary.json", {"python": platform.python_version(),
                         "platform": platform.platform(), "source": dataset["source"], "seed": dataset["seed"],
                         "statistics": summary})):
        (args.output/name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    with (args.output/"results.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=sorted({key for r in rows for key in r}))
        writer.writeheader()
        writer.writerows(rows)
    report = ["# 算法对比实验结果", "", f"数据来源：仿真生成；随机种子：{dataset['seed']}；每组场景数：{len(dataset['cases'])}。", "",
              "| 实验 | 方法 | 样本数 | 成功率/准确率 | 平均耗时 ms |", "| --- | --- | ---: | ---: | ---: |"]
    for s in summary:
        report.append(f"| {s['experiment']} | {s['method']} | {s['samples']} | {s['success_rate']:.1%} | {s['runtime_ms_mean']:.4f} |")
    report.extend(["", "路径成功率指返回且通过安全校验的航路比例，包含目标位于禁飞区的不可行场景；路径长度只统计安全结果。",
                   "调度两种方法共享同一次准入审查和候选报价，耗时包含共同审查开销；报价是模型评分，不是实际费用。",
                   "冲突准确率参考未来 20 秒恒速运动的最小三维距离是否小于 350 米，未模拟执行解脱动作。",
                   "这是单机仿真实验，耗时随运行环境变化；完整均值、样本标准差与混淆矩阵见 summary.json。"])
    (args.output/"report.md").write_text("\n".join(report)+"\n", encoding="utf-8")
    print(f"Saved {len(rows)} measurements to {args.output.resolve()}")


if __name__ == "__main__":
    main()
