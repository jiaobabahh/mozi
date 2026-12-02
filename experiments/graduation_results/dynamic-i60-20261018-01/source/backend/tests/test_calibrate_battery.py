import json
import unittest

from backend.calibrate_battery import estimate_rates


def frame(timestamp: float, battery: float, source: str = "PX4_SITL") -> dict:
    return {"at": timestamp * 1000, "data": json.dumps({"fleet": [{
        "id": "UAV-001", "timestamp": timestamp, "battery": battery,
        "telemetry_source": source, "px4_battery_valid": True,
    }]})}


class BatteryCalibrationTests(unittest.TestCase):
    def test_estimates_from_valid_px4_window(self) -> None:
        recording = {"format": "mozi-telemetry-v1", "frames": [
            frame(i * 10, 90 - i * .5) for i in range(11)
        ]}
        result = estimate_rates(recording)
        self.assertEqual(result["UAV-001"]["battery_drain_percent_per_second"], .05)
        self.assertEqual(result["UAV-001"]["duration_seconds"], 100)

    def test_rejects_short_and_simulated_samples(self) -> None:
        short = {"format": "mozi-telemetry-v1", "frames": [
            frame(i * 2, 90 - i * .5) for i in range(11)
        ]}
        simulated = {"format": "mozi-telemetry-v1", "frames": [
            frame(i * 10, 90 - i * .5, "KINEMATICS") for i in range(11)
        ]}
        self.assertEqual(estimate_rates(short), {})
        self.assertEqual(estimate_rates(simulated), {})

    def test_requires_expected_format(self) -> None:
        with self.assertRaises(ValueError):
            estimate_rates({"frames": []})


if __name__ == "__main__":
    unittest.main()
