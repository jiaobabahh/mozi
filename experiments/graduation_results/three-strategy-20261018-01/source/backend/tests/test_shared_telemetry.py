import asyncio
import unittest

from backend import main
from backend.simulator import FleetManager


class SharedTelemetryTests(unittest.TestCase):
    def test_multiple_viewers_share_one_simulation_step(self) -> None:
        main.fleet = FleetManager()
        main.wind_hazards = []
        main._latest_telemetry_payload = None
        main._latest_telemetry_fleet = None

        async def sample():
            first = await main._telemetry_payload()
            battery_after_first = main.fleet.get_drone("UAV-001").battery
            second = await main._telemetry_payload()
            battery_after_second = main.fleet.get_drone("UAV-001").battery
            return first, second, battery_after_first, battery_after_second

        first, second, battery_after_first, battery_after_second = asyncio.run(sample())
        self.assertIs(first, second)
        self.assertEqual(battery_after_first, battery_after_second)


if __name__ == "__main__":
    unittest.main()
