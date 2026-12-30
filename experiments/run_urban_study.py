"""Run or re-summarize reproducible city workload experiments outside the live service."""
import argparse
import csv
import gzip
import itertools
import json
import platform
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from experiments.urban_benchmark import digest, encode
from experiments.urban_metrics import aggregate, summarize
from experiments.urban_report import render
from experiments.urban_scenario import CONFIG, PROFILES, read_city
from experiments.urban_verify import verify


def key(row):
    return row["geometry"], row["profile"], row["fleet"], row["seed"]


def signature(row):
    return "-".join(map(str, key(row))) + ".json.gz"


def run_one(folder, case, timeout):
    path = folder / signature(case)
    marker = path.with_suffix(path.suffix + ".timeout")
    if path.exists() or marker.exists():
        return
    command = [sys.executable, "-m", "experiments.urban_benchmark", str(path), str(case["fleet"]),
               case["profile"], str(case["seed"]), case["geometry"], folder.name]
    try:
        subprocess.run(command, check=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        marker.write_text(str(timeout), encoding="utf-8")
        print("超过运行预算", path.name, timeout, flush=True)


def collect(folder):
    runs, timeouts = [], []
    originals = {}
    for engine in ("original", "filtered"):
        directory = folder / engine
        for path in sorted(directory.glob("*.json.gz")):
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                record = json.load(stream)
            if path.name != signature(record) or record.get("engine", "original") != engine:
                raise ValueError(f"归档与试验条件不符 {path.name}")
            errors = verify(record)
            if errors:
                raise ValueError(f"{path.name} 复核失败 {errors[:5]}")
            row = summarize(record)
            if engine == "original":
                originals[key(row)] = row
            elif key(row) in originals:
                reference = originals[key(row)]
                if any(reference[k] != row[k] for k in ("input_sha256", "result_sha256")):
                    raise ValueError(f"原版与加速试验结果不相同 {path.name}")
                row["matched_original"] = True
            runs.append(row)
        for path in sorted(directory.glob("*.json.gz.timeout")):
            if path.with_suffix("").exists():
                raise ValueError(f"超时记录与完成记录重复 {path.name}")
            g, p, f, s = path.name.removesuffix(".json.gz.timeout").split("-")
            timeouts.append(dict(engine=engine, geometry=g, profile=p, fleet=int(f), seed=int(s),
                                 timeout_s=int(path.read_text(encoding="utf-8"))))
    if not runs:
        raise ValueError("没有可复核的完成记录")
    demands = {}
    for row in runs:
        group = row["profile"], row["seed"]
        if row["input_sha256"] != demands.setdefault(group, row["input_sha256"]):
            raise ValueError(f"订单流不同，无法配对 {group}")
    return dict(city=read_city(), config=CONFIG, runs=runs, timeouts=timeouts, groups=list(aggregate(runs)))


def publish(folder):
    report = collect(folder)
    rows = report["runs"]
    columns = [k for k in rows[0] if k not in ("series", "violations")] + ["violations", "matched_original"]
    with (folder / "summary.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "violations": len(row["violations"])})
    with (folder / "groups.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(report["groups"][0]))
        writer.writeheader()
        writer.writerows(report["groups"])
    (folder / "report.json").write_bytes(encode(report))
    (folder / "index.html").write_text(render(report), encoding="utf-8")
    print(f"完成并复核 {len(rows)} 组，超时 {len(report['timeouts'])} 组，"
          f"原版和加速版一致 {sum(bool(r.get('matched_original')) for r in rows)} 对")
    print(folder / "index.html")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--engine", choices=["original", "filtered"], default="original")
    parser.add_argument("--workers", type=int, default=1, choices=range(1, 9))
    parser.add_argument("--timeout", type=int, default=480, help="Wall seconds per independent worker")
    parser.add_argument("--seeds", nargs="+", type=int, default=[42])
    parser.add_argument("--profiles", nargs="+", choices=tuple(PROFILES), default=list(PROFILES))
    parser.add_argument("--geometries", nargs="+", choices=["city", "clear"], default=["city"])
    parser.add_argument("--fleets", nargs="+", type=int, default=[20, 50, 100])
    args = parser.parse_args()
    if args.timeout < 1 or not all(1 <= n <= 100 for n in args.fleets) or not all(
            0 <= n <= 2147483647 for n in args.seeds):
        parser.error("单组限时须大于零，机队须为 1–100 架，种子须为 0–2147483647")
    if not args.report_only:
        folder = args.output / args.engine
        folder.mkdir(parents=True, exist_ok=True)
        jobs = [dict(geometry=g, profile=p, fleet=f, seed=s)
                for g, p, f, s in dict.fromkeys(itertools.product(
                    args.geometries, args.profiles, args.fleets, args.seeds))]
        meta = dict(python=platform.python_version(), system=platform.platform(),
                    city_sha256=digest(read_city()), workers=args.workers,
                    timeout_s=args.timeout, engine=args.engine, requested=jobs)
        with (args.output / "batches.jsonl").open("ab") as file:
            file.write(encode(meta) + b"\n")
        with ThreadPoolExecutor(args.workers) as pool:
            list(pool.map(lambda case: run_one(folder, case, args.timeout), jobs))
    publish(args.output)


if __name__ == "__main__":
    main()
