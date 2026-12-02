"""Estimate a baseline battery drain from exported PX4 telemetry recordings.

This is descriptive calibration for the teaching simulator, not a flight safety model.
"""

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path


def estimate_rates(recording: dict) -> dict[str, dict[str, float | int]]:
    if recording.get("format") != "mozi-telemetry-v1":
        raise ValueError("Expected a mozi-telemetry-v1 recording")
    samples: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for item in recording.get("frames", []):
        frame = json.loads(item["data"])
        for aircraft in frame.get("fleet", []):
            if aircraft.get("telemetry_source") != "PX4_SITL" or not aircraft.get("px4_battery_valid"):
                continue
            timestamp = aircraft.get("timestamp")
            battery = aircraft.get("battery")
            if (isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool)
                    and isinstance(battery, (int, float)) and not isinstance(battery, bool)
                    and math.isfinite(timestamp) and math.isfinite(battery)
                    and 0 <= battery <= 100):
                samples[str(aircraft["id"])].append((float(timestamp), float(battery)))

    estimates: dict[str, dict[str, float | int]] = {}
    for aircraft_id, points in samples.items():
        points.sort()
        deduplicated = list(dict(points).items())
        if len(deduplicated) < 10:
            continue
        elapsed = deduplicated[-1][0] - deduplicated[0][0]
        drop = deduplicated[0][1] - deduplicated[-1][1]
        if elapsed < 60 or drop < 2:
            continue
        # Battery percentage can be quantized; use the whole window and report its size.
        rate = drop / elapsed
        estimates[aircraft_id] = {
            "battery_drain_percent_per_second": round(rate, 6),
            "duration_seconds": round(elapsed, 1),
            "battery_drop_percent": round(drop, 2),
            "sample_count": len(deduplicated),
        }
    return estimates


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    args = parser.parse_args()
    estimates = estimate_rates(json.loads(args.recording.read_text(encoding="utf-8")))
    if not estimates:
        parser.error("No PX4 aircraft has at least 60 seconds and 2% battery drop of valid data")
    print(json.dumps(estimates, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
