import unittest

from experiments.run_comparison import coordinate, future_min_distance, make_cases, run, summarize


class ExperimentComparisonTests(unittest.TestCase):
    def test_seed_reproduces_inputs(self):
        self.assertEqual(make_cases(42, 5), make_cases(42, 5))
        self.assertNotEqual(make_cases(42, 5), make_cases(43, 5))

    def test_reference_clamps_to_future_window(self):
        a = {"id": "A", **coordinate(0, 0), "heading": 90, "speed": 25}
        b = {"id": "B", **coordinate(2000, 0), "heading": 270, "speed": 25}
        self.assertAlmostEqual(future_min_distance(a, b), 1000, places=5)
        a["heading"], b["heading"] = 270, 90
        self.assertAlmostEqual(future_min_distance(a, b), 2000, places=5)

    def test_paired_results_and_failure_accounting(self):
        rows = run(make_cases(42, 5))
        self.assertEqual(len(rows), 30)
        blocked = [r for r in rows if r["experiment"] == "path" and r["scenario"] == "invalid_goal"]
        self.assertTrue(all(not r["success"] and r["path_m"] is None for r in blocked))
        astar = next(r for r in blocked if r["method"] == "astar_3d")
        self.assertFalse(astar["unsafe_route"])
        summaries = summarize(rows)
        self.assertEqual(len(summaries), 6)
        for result in summaries:
            self.assertEqual(result["samples"], 5)
            if result["experiment"] == "conflict":
                self.assertEqual(sum(result[k] for k in ("tp", "fp", "fn", "tn")), 5)


if __name__ == "__main__":
    unittest.main()
