"""Check the persisted study format and catch corruption without re-running dispatch."""
import copy
import gzip
import json
import unittest
from unittest.mock import patch

from experiments.urban_benchmark import digest, encode, measure
from experiments.urban_scenario import PROFILES
from experiments.urban_verify import verify


def refresh_result(record):
    record["result_sha256"] = digest([record["trips"], record["events"], record["rejected"]])


class UrbanVerifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # An actual small dispatch includes both rejections and completed flights.
        profiles = patch.dict(PROFILES, sample=6)
        profiles.start()
        cls.addClassCleanup(profiles.stop)
        cls.original = json.loads(gzip.decompress(gzip.compress(encode(measure(1, "sample", 42, "clear")))))

    def setUp(self):
        self.record = copy.deepcopy(self.original)

    def test_json_round_trip_no_dispatch_and_no_mutation(self):
        self.assertTrue(self.record["rejected"])
        self.assertTrue(self.record["trips"])
        self.assertNotIn("ORDER_SUBMITTED", {row[1] for row in self.record["events"]})
        with patch("backend.city_dispatch.dispatch_wave", side_effect=AssertionError("unexpected dispatch")):
            self.assertEqual(verify(self.record), [])
        self.assertEqual(self.record, self.original)

    def test_missing_and_malformed_fields(self):
        for field in ("inputs", "trips", "events", "result_sha256", "rejected", "metrics", "elapsed_s",
                      "config", "city_sha256", "scene", "violations", "waves", "wall_s", "cpu_s", "peak_rss_mb"):
            with self.subTest(field=field):
                self.assertTrue(verify({key: value for key, value in self.original.items() if key != field}))
        for field, value in [("fleet", True), ("fleet", 1000000), ("scene", None), ("trips", [{}]),
                             ("wall_s", float("nan")), ("events", [1]), ("rejected", []), ("elapsed_s", -1)]:
            with self.subTest(field=field):
                self.assertTrue(verify({**self.original, field: value}))

    def test_frozen_inputs_and_scene_checked_against_generator(self):
        self.record["inputs"][0]["release_s"] += 1
        self.record["input_sha256"] = digest(self.record["inputs"])
        self.record["scene"]["drones"][0]["speed_mps"] += 1
        self.record["config"]["km_cost"] = 0
        errors = " ".join(verify(self.record))
        for field in ["需求指纹", "场景", "实验参数"]:
            self.assertIn(field, errors)

    def test_output_fingerprint_and_semantic_corruption(self):
        self.record["trips"][0]["timeline"][1]["battery"] -= 1
        self.assertIn("产出指纹", " ".join(verify(self.record)))
        refresh_result(self.record)
        self.assertIn("耗电", " ".join(verify(self.record)))

    def test_missing_receipt_and_changed_deadline_with_new_digest(self):
        self.record["events"].remove(next(e for e in self.record["events"] if e[1] == "DELIVERED"))
        self.record["trips"][0]["deadline_at"] = 0
        refresh_result(self.record)
        errors = " ".join(verify(self.record))
        self.assertIn("DELIVERED", errors)
        self.assertIn("截止时间", errors)

    def test_queue_consistency_and_timer_bounds(self):
        for key, value in [("t", 1), ("queued", 2), ("ms", -1), ("ms", 1e9),
                           ("assigned", 0), ("distance_m", 1), ("limited", "false")]:
            with self.subTest(key=key):
                record = copy.deepcopy(self.original)
                record["waves"][0][key] = value
                self.assertTrue(verify(record))
        self.record["waves"].pop()
        self.assertTrue(verify(self.record))

    def test_every_metric_is_recomputed(self):
        for key in self.record["metrics"]:
            with self.subTest(key=key):
                record = copy.deepcopy(self.original)
                record["metrics"][key] += 1
                self.assertIn(key, " ".join(verify(record)))
        self.record["metrics"]["planned_distance_m"] += 1e-9
        self.assertEqual(verify(self.record), [])
