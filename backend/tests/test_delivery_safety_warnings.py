import unittest
from unittest.mock import patch

from backend.delivery_scenarios import (
    ScenarioDocument,
    find_order_safety_warnings,
)
from backend.delivery_workbench import read_scenario_safety_warnings


class TestDeliverySafetyWarnings(unittest.TestCase):
    def setUp(self):
        # 使用深圳实验中订单-002的真实坐标。
        self.document = ScenarioDocument.model_validate({
            "name": "深圳安全预警测试",
            "city_name": "深圳",
            "center": {"lon": 114.0579, "lat": 22.5431},
            "stations": [
                {"id": "站点-1", "name": "安全站点", "x": 0, "y": 2000}
            ],
            "drones": [
                {"id": "配送机-01", "station_id": "站点-1"}
            ],
            "orders": [
                {
                    "id": "订单-002",
                    "pickup": [1264.7471, 974.8265],
                    "dropoff": [-5252.1568, -61.5935],
                    "payload_kg": 0.4,
                },
                {
                    "id": "正常订单",
                    "pickup": [0, 2000],
                    "dropoff": [2000, 2000],
                    "payload_kg": 1,
                },
            ],
            "obstacles": [
                {"id": "障碍-2", "x": 1300, "y": 1000,
                 "half_x": 380, "half_y": 380}
            ],
        })

    def test_detects_unsafe_pickup_without_warning_for_safe_order(self):
        self.assertEqual(find_order_safety_warnings(self.document), [
            {
                "order_id": "订单-002",
                "point": "取货点",
                "obstacle_id": "障碍-2",
                "message": "订单-002 的取货点位于障碍-2保护区内，无法安全规划配送航线。",
            }
        ])

    def test_warnings_preserve_unsafe_orders_and_document(self):
        before = self.document.model_dump(mode="json")

        find_order_safety_warnings(self.document)

        self.assertEqual(self.document.model_dump(mode="json"), before)
        restored = ScenarioDocument.model_validate(self.document.model_dump(mode="json"))
        self.assertEqual([order.id for order in restored.orders], ["订单-002", "正常订单"])
        self.assertEqual(restored.orders[0].pickup, (1264.7471, 974.8265))

    def test_safety_warnings_api(self):
        # 模拟数据库中已保存的深圳场景。
        saved = {
            "id": "shenzhen-test",
            "document": self.document.model_dump(mode="json"),
        }
        with patch(
            "backend.delivery_workbench.get_scenario",
            return_value=saved,
        ):
            result = read_scenario_safety_warnings("shenzhen-test")

        self.assertEqual(result["scenario_id"], "shenzhen-test")
        warnings = result["safety_warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]["order_id"], "订单-002")
        self.assertEqual(warnings[0]["point"], "取货点")
        self.assertEqual(warnings[0]["obstacle_id"], "障碍-2")
        self.assertEqual(
            warnings[0]["message"],
            "订单-002 的取货点位于障碍-2保护区内，无法安全规划配送航线。",
        )


if __name__ == "__main__":
    unittest.main()
