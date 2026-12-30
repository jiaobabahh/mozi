"""Checks for paired inputs, event-time accounting and offline-only scale."""
import gzip
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from backend.delivery_scenarios import MAX_DELIVERY_DRONES, ScenarioDocument
from experiments.run_urban_study import collect, publish, signature
from experiments.urban_benchmark import encode, measure
from experiments.urban_metrics import aggregate, cost, series, summarize
from experiments.urban_scenario import CONFIG, PROFILES, demand, prepare, project, read_city


class UrbanStudyTests(unittest.TestCase):
    def test_same_arrivals_across_fleets_and_obstacle_control(self):
        city = read_city()
        city_run, rows = prepare(city, 100, "overload", 137, "city")
        clear, control = prepare(city, 20, "overload", 137, "clear")
        self.assertEqual(rows, control)
        self.assertEqual(len(city_run.scene["drones"]), 100)
        self.assertEqual(city_run.scene["drones"][:20], clear.scene["drones"])
        self.assertLess(len(city_run.airways.edges), len(clear.airways.edges))
        self.assertEqual(city_run.orders, [])
        self.assertEqual(city_run.pending_order_count, 200)
        self.assertEqual(MAX_DELIVERY_DRONES, 20)
        self.assertEqual(ScenarioDocument.model_json_schema()["properties"]["drones"]["maxItems"], 20)
        with self.assertRaises(ValidationError):
            ScenarioDocument.model_validate(city_run.scenario_document.model_dump(mode="json"))

    def test_release_distribution(self):
        points, _ = project(read_city())
        for profile, counts in [("steady", [20, 20, 20]), ("peak", [24, 72, 24]),
                                ("overload", [66, 68, 66])]:
            rows = demand(points, profile, 42)
            times = [o["release_s"] for o in rows]
            self.assertEqual(times, sorted(times))
            self.assertEqual([sum(i * 600 <= t < (i + 1) * 600 for t in times) for i in range(3)], counts)
            self.assertTrue(all(r["pickup"] != r["dropoff"] for r in rows))
            self.assertNotEqual(rows, demand(points, profile, 137))

    def test_simultaneous_events_and_tail(self):
        events = [(3, "ORDER_ARRIVED", "a"), (3, "ASSIGNED", "a"), (5, "ORDER_ARRIVED", "b"),
                  (7, "DELIVERED", "a"), (10, "REJECTED", "b"), (20, "RETURNED", "a")]
        rows = series(events, 7, 20)
        self.assertEqual([r["queue"] for r in rows], [0, 0, 1, 1, 0, 0])
        self.assertEqual(rows[3], dict(t=7, arrived=2, delivered=1, rejected=0, queue=1))

    def test_joint_cost_counts_trip_once_and_accounts_for_idle_fleet(self):
        trips = [dict(distance_m=5000, battery_before=90, battery_after=70, manifest=[{}, {}])]
        row = cost(trips, 20, 3600, 2, CONFIG)
        self.assertAlmostEqual(row["energy_kwh"], 0.2 * 1.2 / 0.9)
        self.assertAlmostEqual(row["cost_per_delivery"], (20 * 8 + 5 * .18 + .2 * 1.2 / .9 * .85) / 2)
        empty = cost([], 20, 0, 0, CONFIG)
        self.assertEqual(empty["cost_yuan"], 80)
        self.assertIsNone(empty["cost_per_delivery"])

    def test_paired_ledger_and_timeout_remain_separate(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(PROFILES, tiny=6):
            root = Path(tmp)
            for engine in ("original", "filtered"):
                directory = root / engine
                directory.mkdir()
                record = measure(3, "tiny", 42, "city", engine)
                (directory / signature(record)).write_bytes(gzip.compress(encode(record)))
                row = summarize(record)
                self.assertEqual(row["rejected"] + row["delivered"], 6)
                self.assertGreaterEqual(row["orders"], row["delivered_end"])
            marker = root / "original" / "city-peak-100-42.json.gz.timeout"
            marker.write_text("480", encoding="utf-8")
            report = publish(root)
            self.assertEqual(len(report["runs"]), 2)
            self.assertTrue(report["runs"][1]["matched_original"])
            self.assertEqual(len(report["groups"]), 2)
            self.assertEqual(report["timeouts"][0]["timeout_s"], 480)
            self.assertIn("城市配送压力测试", (root / "index.html").read_text(encoding="utf-8"))
            marker.with_suffix("").touch()
            with self.assertRaises((EOFError, ValueError)):
                collect(root)

    def test_per_delivery_cost_is_weighted_by_receipts(self):
        base = dict(fleet=50, geometry="city", engine="filtered", profile="peak", orders=120,
                    delivered_end=20, peak_queue=10, utilization_pct=50, dispatch_p95_ms=10,
                    wait_p95_s=0, cost_yuan=300)
        rows = [dict(base, seed=42, on_time=60, delivered=60, on_time_pct=50),
                dict(base, seed=137, on_time=100, delivered=100, on_time_pct=100/1.2)]
        group, = aggregate(rows)
        self.assertEqual(group["cost_per_delivery"], 600/160)
        self.assertAlmostEqual(group["on_time_pct"], 100*160/240)
