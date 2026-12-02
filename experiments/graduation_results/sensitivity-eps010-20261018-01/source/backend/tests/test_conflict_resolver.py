import sys
from pathlib import Path
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from algorithms.conflict_resolver import (
    AirspaceConflictResolver,
    RA_CRITICAL,
    TA_ADVISORY,
)


def make_uav(
    uav_id: str,
    lon: float,
    heading: float,
    *,
    lat: float = 22.54,
    alt: float = 180.0,
    speed: float = 25.0,
) -> dict[str, float | str]:
    return {
        "id": uav_id,
        "lon": lon,
        "lat": lat,
        "alt": alt,
        "heading": heading,
        "speed": speed,
    }


class AirspaceConflictResolverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.resolver = AirspaceConflictResolver(
            ta_dist_m=380.0,
            ra_dist_m=130.0,
            time_horizon_s=20.0,
        )

    def test_predicts_head_on_ra_and_assigns_opposite_altitude_actions(self) -> None:
        drone_a = make_uav("UAV-001", 114.050, 90.0)
        drone_b = make_uav("UAV-002", 114.050 + 500.0 / 102600.0, 270.0)

        conflict = self.resolver.evaluate_pair(drone_a, drone_b)

        self.assertIsNotNone(conflict)
        assert conflict is not None
        self.assertEqual(conflict["severity"], RA_CRITICAL)
        self.assertAlmostEqual(conflict["tcpa_seconds"], 10.0, delta=0.1)
        self.assertEqual(conflict["suggested_action_a"], "DESCEND_35M")
        self.assertEqual(conflict["suggested_action_b"], "CLIMB_35M")

    def test_close_parallel_aircraft_raise_traffic_advisory(self) -> None:
        drone_a = make_uav("UAV-001", 114.050, 90.0)
        drone_b = make_uav(
            "UAV-002",
            114.050,
            90.0,
            lat=22.54 + 250.0 / 111000.0,
        )

        conflict = self.resolver.evaluate_pair(drone_a, drone_b)

        self.assertIsNotNone(conflict)
        assert conflict is not None
        self.assertEqual(conflict["severity"], TA_ADVISORY)

    def test_separated_altitude_layers_are_not_predicted_as_conflict(self) -> None:
        drone_a = make_uav("UAV-001", 114.050, 90.0)
        drone_b = make_uav(
            "UAV-002",
            114.050 + 200.0 / 102600.0,
            270.0,
            alt=580.0,
        )

        self.assertIsNone(self.resolver.evaluate_pair(drone_a, drone_b))

    def test_detect_all_evaluates_each_pair_once(self) -> None:
        fleet = [
            make_uav("UAV-001", 114.050, 90.0),
            make_uav("UAV-002", 114.050 + 100.0 / 102600.0, 270.0),
            make_uav("UAV-003", 114.10, 0.0),
        ]

        conflicts = self.resolver.detect_all(fleet)

        self.assertEqual(len(conflicts), 1)
        self.assertEqual((conflicts[0]["uav_a"], conflicts[0]["uav_b"]), ("UAV-001", "UAV-002"))

    def test_invalid_duplicate_or_non_finite_telemetry_is_rejected(self) -> None:
        invalid = make_uav("UAV-001", float("nan"), 90.0)
        with self.assertRaises(ValueError):
            self.resolver.evaluate_pair(invalid, make_uav("UAV-002", 114.051, 270.0))
        with self.assertRaises(ValueError):
            self.resolver.detect_all(
                [make_uav("UAV-001", 114.050, 90.0), make_uav("UAV-001", 114.051, 270.0)]
            )


if __name__ == "__main__":
    unittest.main()
