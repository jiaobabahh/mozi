import math
import secrets
import time
from collections.abc import Mapping, Sequence
from typing import Any

from algorithms.a_star_3d import ObstacleCylinder
from backend.simulator import METERS_PER_DEGREE_LAT, METERS_PER_DEGREE_LON


class FlightComplianceEngine:
    MIN_LEGAL_BATTERY_MARGIN = 25.0
    MAX_LEGAL_AIRSPEED = 40.0
    SAFETY_MARGIN_METERS = 30.0

    @classmethod
    def audit_uav_qualification(
        cls, uav_profile: Mapping[str, Any]
    ) -> tuple[bool, str]:
        registration_id = uav_profile.get("uom_registration_id")
        if not isinstance(registration_id, str) or not registration_id.strip():
            return False, "REJECTED: 缺少民航 UOM 实名登记编码"
        if uav_profile.get("airworthiness_cert_valid") is not True:
            return False, "REJECTED: 适航审定证照已过期或未备案"

        battery = uav_profile.get("battery")
        if (
            not isinstance(battery, (int, float))
            or isinstance(battery, bool)
            or not math.isfinite(battery)
            or not 0 <= battery <= 100
        ):
            return False, "REJECTED: 剩余电量数据无效或超出 0-100%"
        if battery < cls.MIN_LEGAL_BATTERY_MARGIN:
            return (
                False,
                f"REJECTED: 剩余电量低于法规最低储备阈值 ({cls.MIN_LEGAL_BATTERY_MARGIN}%)",
            )

        speed = uav_profile.get("speed")
        if (
            not isinstance(speed, (int, float))
            or isinstance(speed, bool)
            or not math.isfinite(speed)
            or speed < 0
        ):
            return False, "REJECTED: 无法验证飞行器空速"
        if speed > cls.MAX_LEGAL_AIRSPEED:
            return (
                False,
                f"REJECTED: 飞行器空速超过法规上限 ({cls.MAX_LEGAL_AIRSPEED} 米/秒)",
            )

        return True, "PASSED: 机体适航与身份准入合规"

    @staticmethod
    def is_valid_coordinate(point: Any) -> bool:
        return (
            isinstance(point, Mapping)
            and all(
                isinstance(point.get(field), (int, float))
                and not isinstance(point.get(field), bool)
                and math.isfinite(point[field])
                for field in ("lon", "lat", "alt")
            )
            and -180 <= point["lon"] <= 180
            and -90 <= point["lat"] <= 90
            and point["alt"] >= 0
        )

    @classmethod
    def _segment_penetrates_obstacle(
        cls,
        start: Mapping[str, float],
        end: Mapping[str, float],
        obstacle: ObstacleCylinder,
    ) -> bool:
        delta_x = (end["lon"] - start["lon"]) * METERS_PER_DEGREE_LON
        delta_y = (end["lat"] - start["lat"]) * METERS_PER_DEGREE_LAT
        delta_z = end["alt"] - start["alt"]
        distance = math.sqrt(delta_x**2 + delta_y**2 + delta_z**2)
        sample_count = max(math.ceil(distance / 10.0), 1)
        protected_radius = obstacle.radius_m + cls.SAFETY_MARGIN_METERS + 5.0

        for sample_index in range(sample_count + 1):
            ratio = sample_index / sample_count
            lon = start["lon"] + (end["lon"] - start["lon"]) * ratio
            lat = start["lat"] + (end["lat"] - start["lat"]) * ratio
            alt = start["alt"] + delta_z * ratio
            horizontal_distance = math.hypot(
                (lon - obstacle.lon) * METERS_PER_DEGREE_LON,
                (lat - obstacle.lat) * METERS_PER_DEGREE_LAT,
            )
            if (
                horizontal_distance <= protected_radius
                and obstacle.min_alt - cls.SAFETY_MARGIN_METERS
                <= alt
                <= obstacle.max_alt + cls.SAFETY_MARGIN_METERS
            ):
                return True
        return False

    @classmethod
    def audit_flight_plan(
        cls,
        route_coords: Sequence[Mapping[str, float]],
        obstacles: Sequence[ObstacleCylinder],
    ) -> tuple[bool, str, str | None]:
        if len(route_coords) < 2 or not all(
            cls.is_valid_coordinate(point) for point in route_coords
        ):
            return False, "REJECTED: 飞行计划航点无效或不足", None

        for start, end in zip(route_coords, route_coords[1:]):
            for obstacle in obstacles:
                if cls._segment_penetrates_obstacle(start, end, obstacle):
                    return (
                        False,
                        f"REJECTED: 拟报批航迹非法侵入管制空域 [{obstacle.name}]",
                        None,
                    )

        clearance_token = (
            f"CAAC-UTM-{int(time.time())}-{secrets.token_hex(4).upper()}"
        )
        return True, "PASSED: 空域申报合规，已核发低空通行代码", clearance_token
