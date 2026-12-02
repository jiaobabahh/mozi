import sys
from pathlib import Path
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from algorithms.a_star_3d import (
    AStar3DPlanner,
    NoSafePathError,
    ObstacleCylinder,
)
from backend.simulator import FleetManager


class AStar3DPlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.planner = AStar3DPlanner(grid_res_xy=80.0, grid_res_z=20.0)
        self.obstacle = ObstacleCylinder(
            lon=114.058,
            lat=22.542,
            radius_m=380.0,
            min_alt=0.0,
            max_alt=320.0,
            name="市民中心禁飞区",
        )
        self.obstacles = [
            self.obstacle,
            ObstacleCylinder(
                lon=114.150,
                lat=22.565,
                radius_m=550.0,
                min_alt=0.0,
                max_alt=450.0,
                name="梧桐山雷达基站禁飞区",
            ),
        ]

    def test_unblocked_route_returns_direct_endpoints(self) -> None:
        start = (114.0, 22.5, 100.0)
        goal = (114.001, 22.501, 120.0)

        self.assertEqual(self.planner.plan(start, goal, []), [start, goal])

    def test_blocked_route_is_rerouted_and_line_of_sight_safe(self) -> None:
        start = (114.051, 22.538, 150.0)
        goal = (114.066, 22.540, 160.0)

        route = self.planner.plan(start, goal, [self.obstacle])

        self.assertEqual(route[0], start)
        self.assertEqual(route[-1], goal)
        self.assertGreater(len(route), 2)
        self.assertTrue(self.planner.route_is_safe(route, [self.obstacle]))

    def test_goal_inside_no_fly_zone_has_no_safe_route(self) -> None:
        with self.assertRaises(NoSafePathError):
            self.planner.plan(
                (114.050, 22.538, 150.0),
                (114.058, 22.542, 150.0),
                [self.obstacle],
            )

    def test_default_fleet_routes_stay_clear_of_no_fly_zones(self) -> None:
        fleet = FleetManager()
        for drone in fleet.drones:
            route = [(point.lon, point.lat, point.alt) for point in drone.route]
            self.assertTrue(
                self.planner.route_is_safe(route, self.obstacles),
                f"{drone.id} default route intersects a no-fly zone",
            )


if __name__ == "__main__":
    unittest.main()
