import math
import unittest

from simulator import FleetManager, GuidedDroneSim, Waypoint


class GuidedDroneSimTests(unittest.TestCase):
    def test_drone_moves_towards_waypoints_and_reverses_at_route_end(self) -> None:
        drone = GuidedDroneSim(
            "UAV-TEST",
            "#TK-TEST",
            "SECTOR-TEST",
            20.0,
            [Waypoint(114.0, 22.0, 100.0), Waypoint(114.0001, 22.0, 100.0)],
        )

        outbound = drone.step(dt=1.0)
        self.assertEqual(outbound["target_wp_index"], 1)
        self.assertAlmostEqual(outbound["lon"], 114.0001, places=6)
        self.assertEqual(outbound["heading"], 90.0)

        returning = drone.step(dt=0.2)
        self.assertEqual(returning["target_wp_index"], 0)
        self.assertEqual(outbound["sector_id"], "SECTOR-TEST")
        self.assertEqual(returning["heading"], 270.0)
        self.assertLess(returning["lon"], outbound["lon"])
        later = drone.step(dt=60.0)
        self.assertLess(later["battery"], 100.0)

    def test_invalid_routes_and_time_steps_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            GuidedDroneSim(
                "UAV-TEST",
                "#TK-TEST",
                "SECTOR-TEST",
                10.0,
                [Waypoint(114.0, 22.0, 100.0)],
            )

        drone = GuidedDroneSim(
            "UAV-TEST",
            "#TK-TEST",
            "SECTOR-TEST",
            10.0,
            [Waypoint(114.0, 22.0, 100.0), Waypoint(114.001, 22.0, 100.0)],
        )
        with self.assertRaises(ValueError):
            drone.step(0)

    def test_dynamic_route_switches_avoidance_mode_until_reaching_goal(self) -> None:
        start = Waypoint(114.0, 22.0, 100.0)
        goal = Waypoint(114.0001, 22.0, 100.0)
        drone = GuidedDroneSim(
            "UAV-TEST",
            "#TK-TEST",
            "SECTOR-TEST",
            20.0,
            [start, goal],
        )

        drone.set_new_route([start, goal])
        self.assertEqual(drone.step(dt=1.0)["flight_mode"], "AVOIDING_OBSTACLE")
        drone.step(dt=0.2)
        self.assertEqual(drone.flight_mode, "EN_ROUTE")


class FleetManagerTests(unittest.TestCase):
    def test_frame_contains_guidance_telemetry_for_each_drone(self) -> None:
        fleet = FleetManager()
        frame = fleet.get_telemetry_frame()

        self.assertEqual(
            [uav["id"] for uav in frame],
            ["UAV-001", "UAV-002", "UAV-003", "UAV-004"],
        )
        for uav in frame:
            self.assertTrue(uav["task_id"].startswith("#TK-"))
            self.assertTrue(uav["sector_id"])
            self.assertGreaterEqual(uav["target_wp_index"], 1)
            self.assertGreaterEqual(uav["dist_to_wp"], 0)
            self.assertEqual(uav["flight_mode"], "EN_ROUTE")
            self.assertGreaterEqual(uav["battery"], 5)

    def test_missions_include_assigned_drones_and_three_dimensional_routes(self) -> None:
        missions = FleetManager().get_missions()

        self.assertEqual(
            set(missions), {"#TK-101", "#TK-102", "#TK-103", "#TK-104"}
        )
        for mission in missions.values():
            self.assertTrue(mission["assigned_uav"].startswith("UAV-"))
            self.assertTrue(mission["sector_id"])
            self.assertGreaterEqual(len(mission["waypoints"]), 2)
            self.assertIn("alt", mission["waypoints"][0])

    def test_sectors_cover_each_mission_and_long_range_corridor(self) -> None:
        fleet = FleetManager()
        sectors = fleet.get_sectors()
        missions = fleet.get_missions()

        self.assertEqual(
            set(sectors),
            {"SECTOR-WEST", "SECTOR-CENTRAL", "SECTOR-EAST", "CORRIDOR-TRUNK"},
        )
        for mission in missions.values():
            self.assertIn(mission["sector_id"], sectors)

        corridor = missions["#TK-104"]
        route = corridor["waypoints"]
        longitude_span_m = (route[-1]["lon"] - route[0]["lon"]) * 102600.0
        self.assertGreater(longitude_span_m, 25000)

    def test_head_on_scenario_places_aircraft_on_reciprocal_courses(self) -> None:
        fleet = FleetManager()
        fleet.trigger_headon_conflict()
        frames = {frame["id"]: frame for frame in fleet.get_telemetry_frame()}

        self.assertEqual(frames["UAV-001"]["sector_id"], "SECTOR-CENTRAL")
        self.assertEqual(frames["UAV-002"]["sector_id"], "SECTOR-CENTRAL")
        self.assertAlmostEqual(frames["UAV-001"]["alt"], 180.0)
        self.assertAlmostEqual(frames["UAV-002"]["alt"], 180.0)
        self.assertAlmostEqual(frames["UAV-001"]["heading"], 90.0)
        self.assertAlmostEqual(frames["UAV-002"]["heading"], 270.0)

    def test_coordinated_resolution_separates_altitude_layers(self) -> None:
        drone_a = GuidedDroneSim(
            "UAV-A",
            "#TK-A",
            "SECTOR",
            20.0,
            [Waypoint(114.0, 22.0, 180.0), Waypoint(114.01, 22.0, 180.0)],
        )
        drone_b = GuidedDroneSim(
            "UAV-B",
            "#TK-B",
            "SECTOR",
            20.0,
            [Waypoint(114.0, 22.001, 180.0), Waypoint(114.01, 22.001, 180.0)],
        )

        drone_a.apply_resolution("DESCEND_35M")
        drone_b.apply_resolution("CLIMB_35M")
        for _ in range(25):
            drone_a.step(1.0)
            drone_b.step(1.0)

        self.assertAlmostEqual(drone_a.alt, 145.0)
        self.assertAlmostEqual(drone_b.alt, 215.0)
        self.assertEqual(drone_a.flight_mode, "EN_ROUTE")
        self.assertEqual(drone_b.flight_mode, "EN_ROUTE")

    def test_formation_follower_tracks_leader_and_can_disband(self) -> None:
        fleet = FleetManager()
        leader = fleet.get_drone("UAV-001")
        follower = fleet.get_drone("UAV-002")
        assert leader is not None
        assert follower is not None
        fleet.activate_formation()

        for _ in range(7000):
            fleet.get_telemetry_frame()

        east_offset = (follower.lon - leader.lon) * 102600.0
        north_offset = (follower.lat - leader.lat) * 111000.0
        heading = math.radians(leader.heading)
        expected_east = 60.0 * math.cos(heading) - 45.0 * math.sin(heading)
        expected_north = -60.0 * math.sin(heading) - 45.0 * math.cos(heading)
        distance_to_slot = math.hypot(
            east_offset - expected_east,
            north_offset - expected_north,
        )
        self.assertEqual(follower.leader_id, leader.id)
        self.assertEqual(follower.flight_mode, "FORMATION_FOLLOWER")
        self.assertLess(distance_to_slot, 3.0)

        fleet.disband_formation()
        self.assertIsNone(follower.leader_id)
        self.assertEqual(follower.flight_mode, "EN_ROUTE")


if __name__ == "__main__":
    unittest.main()
