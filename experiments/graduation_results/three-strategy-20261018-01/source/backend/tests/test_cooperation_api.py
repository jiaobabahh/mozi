import asyncio
import sys
from pathlib import Path
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import main
from backend.simulator import FleetManager
from backend.ugv_simulator import AirGroundCoordinator


class CooperationApiTests(unittest.TestCase):
    def setUp(self) -> None:
        main.fleet = FleetManager()
        main.air_ground_coord = AirGroundCoordinator()

    def test_head_on_scenario_raises_ra_and_resolves(self) -> None:
        injected = asyncio.run(main.simulate_headon())
        self.assertEqual(injected["scenario"], "HEADON_INJECTED")

        initial_conflicts = asyncio.run(main.get_conflicts())
        self.assertEqual(len(initial_conflicts), 1)
        self.assertEqual(initial_conflicts[0]["severity"], "RA_CRITICAL")

        resolution = asyncio.run(main.resolve_conflicts_auto())
        self.assertEqual(resolution["resolved_count"], 1)
        drone_a = main.fleet.get_drone("UAV-001")
        drone_b = main.fleet.get_drone("UAV-002")
        assert drone_a is not None
        assert drone_b is not None
        self.assertEqual(drone_a.flight_mode, "TCAS_DESCEND_EVASION")
        self.assertEqual(drone_b.flight_mode, "TCAS_CLIMB_EVASION")

    def test_formation_api_toggles_the_follower_relationship(self) -> None:
        activated = asyncio.run(main.toggle_formation())
        self.assertEqual(activated["formation"], "ACTIVE")
        follower = main.fleet.get_drone("UAV-002")
        assert follower is not None
        self.assertEqual(follower.leader_id, "UAV-001")

        disbanded = asyncio.run(main.toggle_formation())
        self.assertEqual(disbanded["formation"], "DISBANDED")
        self.assertIsNone(follower.leader_id)


if __name__ == "__main__":
    unittest.main()
