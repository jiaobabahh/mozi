import math
from typing import Any

from backend.simulator import METERS_PER_DEGREE_LAT, METERS_PER_DEGREE_LON

TA_ADVISORY = "TA_ADVISORY"
RA_CRITICAL = "RA_CRITICAL"


class AirspaceConflictResolver:
    def __init__(
        self,
        ta_dist_m: float = 350.0,
        ra_dist_m: float = 140.0,
        time_horizon_s: float = 20.0,
    ) -> None:
        if (
            not math.isfinite(ta_dist_m)
            or not math.isfinite(ra_dist_m)
            or not math.isfinite(time_horizon_s)
            or ra_dist_m <= 0
            or ta_dist_m <= ra_dist_m
            or time_horizon_s <= 0
        ):
            raise ValueError("Conflict thresholds and prediction horizon are invalid")
        self.ta_dist = ta_dist_m
        self.ra_dist = ra_dist_m
        self.time_horizon = time_horizon_s

    @staticmethod
    def _validate_telemetry(uav: dict[str, Any]) -> None:
        for field in ("id", "lon", "lat", "alt", "heading", "speed"):
            if field not in uav:
                raise ValueError(f"UAV telemetry is missing {field}")
        if not isinstance(uav["id"], str) or not uav["id"]:
            raise ValueError("UAV id must be a non-empty string")
        for field in ("lon", "lat", "alt", "heading", "speed"):
            value = uav[field]
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"UAV {field} must be finite")
        if not -180 <= uav["lon"] <= 180 or not -90 <= uav["lat"] <= 90:
            raise ValueError("UAV coordinates are outside WGS84 bounds")
        if uav["alt"] < 0 or uav["speed"] < 0:
            raise ValueError("UAV altitude and speed must not be negative")

    def evaluate_pair(
        self, uav_a: dict[str, Any], uav_b: dict[str, Any]
    ) -> dict[str, Any] | None:
        self._validate_telemetry(uav_a)
        self._validate_telemetry(uav_b)
        if uav_a["id"] == uav_b["id"]:
            raise ValueError("A conflict pair must contain two different UAVs")

        dx = (uav_b["lon"] - uav_a["lon"]) * METERS_PER_DEGREE_LON
        dy = (uav_b["lat"] - uav_a["lat"]) * METERS_PER_DEGREE_LAT
        dz = uav_b["alt"] - uav_a["alt"]
        dist_2d = math.hypot(dx, dy)
        dist_3d = math.hypot(dist_2d, dz)

        heading_a = math.radians(uav_a["heading"])
        heading_b = math.radians(uav_b["heading"])
        relative_vx = (
            uav_b["speed"] * math.sin(heading_b)
            - uav_a["speed"] * math.sin(heading_a)
        )
        relative_vy = (
            uav_b["speed"] * math.cos(heading_b)
            - uav_a["speed"] * math.cos(heading_a)
        )
        relative_speed_sq = relative_vx**2 + relative_vy**2
        tcpa = (
            max(0.0, -(dx * relative_vx + dy * relative_vy) / relative_speed_sq)
            if relative_speed_sq > 0.01
            else 0.0
        )
        closing_rate = (
            -(dx * relative_vx + dy * relative_vy) / dist_2d
            if dist_2d > 0.01
            else 0.0
        )
        cpa_dx = dx + relative_vx * tcpa
        cpa_dy = dy + relative_vy * tcpa
        cpa_dz = dz
        min_sep_2d = math.hypot(cpa_dx, cpa_dy)
        min_sep_3d = math.hypot(min_sep_2d, cpa_dz)
        predicts_ra = (
            closing_rate > 2.0
            and 0.0 < tcpa <= min(12.0, self.time_horizon)
            and min_sep_2d < self.ra_dist
            and abs(dz) < 40.0
        )
        predicts_ta = (
            closing_rate > 1.5
            and 0.0 < tcpa <= self.time_horizon
            and min_sep_2d < self.ta_dist
            and min_sep_3d < self.ta_dist
        )

        if dist_3d < self.ra_dist or predicts_ra:
            severity = RA_CRITICAL
        elif dist_3d < self.ta_dist or predicts_ta:
            severity = TA_ADVISORY
        else:
            return None

        if dz > 0:
            action_a, action_b = "DESCEND_35M", "CLIMB_35M"
        elif dz < 0:
            action_a, action_b = "CLIMB_35M", "DESCEND_35M"
        elif uav_a["id"] < uav_b["id"]:
            action_a, action_b = "DESCEND_35M", "CLIMB_35M"
        else:
            action_a, action_b = "CLIMB_35M", "DESCEND_35M"

        return {
            "uav_a": uav_a["id"],
            "uav_b": uav_b["id"],
            "severity": severity,
            "dist_3d": round(dist_3d, 1),
            "tcpa_seconds": round(tcpa, 1),
            "min_sep_3d": round(min_sep_3d, 1),
            "suggested_action_a": action_a,
            "suggested_action_b": action_b,
        }

    def detect_all(
        self, fleet: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        conflicts = []
        seen_ids: set[str] = set()
        for uav in fleet:
            self._validate_telemetry(uav)
            if uav["id"] in seen_ids:
                raise ValueError(f"Fleet contains duplicate UAV id {uav['id']}")
            seen_ids.add(uav["id"])

        for index, uav_a in enumerate(fleet):
            for uav_b in fleet[index + 1 :]:
                conflict = self.evaluate_pair(uav_a, uav_b)
                if conflict is not None:
                    conflicts.append(conflict)
        return conflicts
