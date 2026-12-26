"""Race the actual async entry points against changes to an isolated simulated fleet."""

import asyncio
import threading
import unittest
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from backend import main
from backend.ai_decision_engine import AIDecisionEngine
from backend.mavlink_bridge import Px4MavlinkBridge, Px4Telemetry
from backend.simulator import FleetManager
from backend.ugv_simulator import AirGroundCoordinator


class FlightDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(
            patch.multiple(
                main,
                fleet=FleetManager(),
                air_ground_coord=AirGroundCoordinator(),
                ai_engine=AIDecisionEngine(),
                px4_bridge=Px4MavlinkBridge(enabled=False),
            )
        )
        self.drone = main.fleet.get_drone("UAV-001")
        self.command = main.AICommandRequest(command="请调派轻型无人机向南山派送应急物资")
        self.tender = main.TenderRequest(
            task_id="RACE-001",
            task_name="南山合同网任务",
            target_lon=113.95,
            target_lat=22.55,
            target_alt=200.0,
        )

    @asynccontextmanager
    async def planning(self, command):
        """Allow an intervening command on the event loop while the planner is busy."""
        loop = asyncio.get_running_loop()
        started, resume = asyncio.Event(), threading.Event()

        def wait_for_change(start, goal, obstacles):
            loop.call_soon_threadsafe(started.set)
            if not resume.wait(5):
                raise TimeoutError("Test did not release the route planner")
            return [start, goal]

        with patch.object(main.planner, "plan", side_effect=wait_for_change):
            task = asyncio.create_task(command)
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                yield
            finally:
                resume.set()
                with self.assertRaises(HTTPException) as conflict:
                    await task
                self.assertEqual(conflict.exception.status_code, 409)

    async def test_tender_supersedes_an_unfinished_natural_dispatch(self):
        async with self.planning(main.dispatch_natural_language_command(self.command)):
            award = await main.tender_and_dispatch(self.tender)
            self.assertEqual(award["winner_id"], self.drone.id)
            self.assertNotIn("awarded_waypoints", award)
            awarded_route = self.drone.route
            missions = deepcopy(main.fleet.missions)
        self.assertEqual(main.fleet.missions, missions)
        self.assertIs(self.drone.route, awarded_route)
        self.assertEqual(self.drone.task_id, self.tender.task_id)

    async def test_replanning_cannot_overwrite_a_changed_route_on_the_same_task(self):
        async with self.planning(main.trigger_avoidance(self.drone.id)):
            await main.simulate_headon()
            replacement = self.drone.route
            missions = deepcopy(main.fleet.missions)
        self.assertIs(self.drone.route, replacement)
        self.assertEqual(main.fleet.missions, missions)

    async def test_replanning_cannot_override_emergency_return(self):
        async with self.planning(main.trigger_avoidance(self.drone.id)):
            self.drone.trigger_rth()
            emergency_route = self.drone.route
        self.assertIs(self.drone.route, emergency_route)
        self.assertEqual(self.drone.flight_mode, "RTH_EMERGENCY")

    async def test_px4_telemetry_takes_priority_over_a_pending_replan(self):
        route = self.drone.route
        async with self.planning(main.trigger_avoidance(self.drone.id)):
            main.px4_bridge = SimpleNamespace(
                is_online=True,
                has_fresh_position=True,
                telemetry=Px4Telemetry(
                    latitude=22.53,
                    longitude=113.928,
                    relative_altitude_m=160.0,
                    flight_mode="POSCTL",
                ),
            )
        self.assertIs(self.drone.route, route)
        self.assertTrue(self.drone.external_control)
        self.assertEqual(self.drone.flight_mode, "PX4_POSCTL")

    async def test_replanning_cannot_override_a_new_formation(self):
        route = self.drone.route
        async with self.planning(main.trigger_avoidance(self.drone.id)):
            await main.toggle_formation()
        self.assertIs(self.drone.route, route)
        self.assertEqual(self.drone.flight_mode, "FORMATION_LEADER")

    async def test_handoff_claims_the_aircraft_before_its_flight_mode_changes(self):
        participant = main.fleet.get_drone("UAV-002")
        route = participant.route
        async with self.planning(main.trigger_avoidance(participant.id)):
            await main.trigger_air_ground_mission()
        self.assertIs(participant.route, route)
        self.assertEqual(main.air_ground_coord.mission_state, "APPROACHING")

    async def test_natural_dispatch_rechecks_battery_before_commit(self):
        missions = deepcopy(main.fleet.missions)
        async with self.planning(main.dispatch_natural_language_command(self.command)):
            self.drone.battery = 10.0
        self.assertEqual(main.fleet.missions, missions)
        self.assertEqual(self.drone.flight_mode, "EN_ROUTE")

    async def test_movement_during_both_plans_rejects_the_stale_route(self):
        missions = deepcopy(main.fleet.missions)

        def move_after_plan(start, goal, obstacles):
            self.drone.lon += 0.001
            return [start, goal]

        with (
            patch.object(main.planner, "plan", side_effect=move_after_plan) as plan,
            self.assertRaises(HTTPException) as conflict,
        ):
            await main.dispatch_natural_language_command(self.command)
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(plan.call_count, 2)
        self.assertEqual(main.fleet.missions, missions)

    async def test_avoidance_updates_only_the_requested_route(self):
        original = self.drone.task_id
        response = await main.trigger_avoidance(self.drone.id)
        self.assertEqual(response["status"], "SUCCESS")
        self.assertEqual(response["uav_id"], self.drone.id)
        self.assertEqual(len(response["original_waypoints"]), 2)
        self.assertEqual(self.drone.task_id, original)
        self.assertEqual(main.fleet.missions[original]["waypoints"], response["planned_waypoints"])
        self.assertEqual(self.drone.flight_mode, "AVOIDING_OBSTACLE")

    async def test_invalid_award_keeps_the_previous_mission_active(self):
        bad_award = {
            "status": "SUCCESS",
            "winner_id": self.drone.id,
            "clearance_token": "demo",
            "awarded_waypoints": [{"lon": 113.95, "lat": 22.55, "alt": 200.0}],
        }
        missions = deepcopy(main.fleet.missions)
        route = self.drone.route
        with (
            patch.object(main.scheduler, "dispatch_tender", return_value=bad_award),
            self.assertRaises(HTTPException) as conflict,
        ):
            await main.tender_and_dispatch(self.tender)
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(main.fleet.missions, missions)
        self.assertIs(self.drone.route, route)
