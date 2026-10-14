import math
import re
import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from backend.flight_model import BATTERY_DRAIN_PERCENT_PER_SECOND

METERS_PER_DEGREE_LON = 102600.0
METERS_PER_DEGREE_LAT = 111000.0
MIN_RTH_RESERVE_PERCENT = 25.0


@dataclass
class WindHazardZone:
    id: str
    lon: float
    lat: float
    radius_m: float
    wind_speed_mps: float
    direction_deg: float
    name: str

    def __post_init__(self) -> None:
        values = (
            self.lon,
            self.lat,
            self.radius_m,
            self.wind_speed_mps,
            self.direction_deg,
        )
        if not self.id or not self.name or not all(math.isfinite(value) for value in values):
            raise ValueError("Wind hazard identity and measurements must be valid")
        if not -180 <= self.lon <= 180 or not -90 <= self.lat <= 90:
            raise ValueError("Wind hazard coordinates are outside valid bounds")
        if (
            self.radius_m <= 0
            or self.wind_speed_mps < 0
            or not 0 <= self.direction_deg <= 360
        ):
            raise ValueError(
                "Wind hazard radius/speed and direction must be within valid bounds"
            )


class AIDecisionEngine:
    def __init__(self) -> None:
        self.max_wind_resistance = {
            "UAV-001": 12.0,
            "UAV-002": 14.0,
            "UAV-003": 18.0,
            "UAV-004": 20.0,
        }
        self.logs: list[dict[str, str]] = []
        self._last_log_times: dict[str, float] = {}
        self.record_log(
            "INFO",
            "AI 决策中枢上线",
            "本地自然语言规则解析与微气象监测已启动。",
        )

    def record_log(
        self,
        level: str,
        title: str,
        detail: str,
        dedupe_key: str | None = None,
    ) -> None:
        if level not in {"INFO", "WARNING", "EMERGENCY"}:
            raise ValueError(f"Unsupported AI log level: {level}")
        now = time.time()
        if dedupe_key is not None:
            last_recorded = self._last_log_times.get(dedupe_key)
            if last_recorded is not None and now - last_recorded < 60.0:
                return
            self._last_log_times[dedupe_key] = now

        self.logs.insert(
            0,
            {
                "time": time.strftime("%H:%M:%S", time.localtime(now)),
                "level": level,
                "title": title,
                "detail": detail,
            },
        )
        del self.logs[30:]

    @staticmethod
    def _distance_km(
        first: Mapping[str, Any],
        second: Mapping[str, Any],
    ) -> float:
        delta_x = (float(first["lon"]) - float(second["lon"])) * METERS_PER_DEGREE_LON
        delta_y = (float(first["lat"]) - float(second["lat"])) * METERS_PER_DEGREE_LAT
        return math.hypot(delta_x, delta_y) / 1000.0

    @staticmethod
    def estimated_battery_percent_per_km(
        speed_mps: float,
        drain_multiplier: float = 1.0,
    ) -> float:
        return (
            BATTERY_DRAIN_PERCENT_PER_SECOND
            * 1000.0
            / max(speed_mps, 6.0)
            * drain_multiplier
        )

    @staticmethod
    def _requested_profiles(text: str) -> set[str]:
        profiles: set[str] = set()
        if any(keyword in text for keyword in ("复合翼", "长续航", "长航时")):
            profiles.add("long_range")
        if any(keyword in text for keyword in ("重载", "大型", "大载荷")):
            profiles.add("heavy_lift")
        if any(keyword in text for keyword in ("轻型", "轻小")):
            profiles.add("lightweight")
        return profiles

    @staticmethod
    def _supports_profiles(
        candidate: Mapping[str, Any],
        profiles: set[str],
    ) -> bool:
        category = str(candidate.get("category", "")).lower()
        capacity = candidate.get("payload_capacity_kg", 0.0)
        if "long_range" in profiles and not (
            "复合翼" in category
            or "长航时" in category
            or (
                isinstance(capacity, (int, float))
                and capacity >= 12.0
            )
        ):
            return False
        if "heavy_lift" in profiles and not (
            isinstance(capacity, (int, float)) and capacity >= 20.0
        ):
            return False
        if "lightweight" in profiles and "轻型" not in category:
            return False
        return True

    @staticmethod
    def _target_for_command(text: str) -> tuple[str, dict[str, float]]:
        if any(keyword in text for keyword in ("南山", "深圳湾")):
            return "SECTOR-WEST", {"lon": 113.9350, "lat": 22.5320, "alt": 200.0}
        if any(keyword in text for keyword in ("盐田", "港口", "港区")):
            return "SECTOR-EAST", {"lon": 114.2560, "lat": 22.5850, "alt": 220.0}
        if any(keyword in text for keyword in ("福田", "医院", "市民中心")):
            return "SECTOR-CENTRAL", {"lon": 114.0500, "lat": 22.5480, "alt": 180.0}
        return "SECTOR-CENTRAL", {"lon": 114.0500, "lat": 22.5480, "alt": 180.0}

    @staticmethod
    def _mission_name(text: str, sector_id: str) -> str:
        if any(keyword in text for keyword in ("除颤仪", "除颤器")):
            cargo = "除颤仪"
        elif any(keyword in text for keyword in ("急救", "医疗", "药械", "医院")):
            cargo = "医疗急救物资"
        elif any(keyword in text for keyword in ("船舶", "港口", "码头")):
            cargo = "港区船舶急件"
        else:
            cargo = "应急物资"
        region = {
            "SECTOR-WEST": "南山",
            "SECTOR-EAST": "盐田",
            "SECTOR-CENTRAL": "福田",
        }[sector_id]
        return f"{region}{cargo}应急配送"

    def parse_natural_language_intent(
        self,
        text: str,
        fleet_candidates: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        command = re.sub(r"\s+", " ", text).strip()
        if not command or len(command) > 500:
            raise ValueError("自然语言指令不能为空且不得超过 500 个字符")
        if not any(
            keyword in command
            for keyword in ("派", "调度", "送", "配送", "运输", "前往", "救援", "急需")
        ):
            raise ValueError("未识别到派送、运输或应急调度意图")
        if not fleet_candidates:
            raise ValueError("机队中没有可用于意图调度的飞行器")

        target_sector, target_coordinates = self._target_for_command(command)
        requested_profiles = self._requested_profiles(command)

        def has_mission_reserve(candidate: Mapping[str, Any]) -> bool:
            battery = candidate.get("battery")
            if not isinstance(battery, (int, float)) or isinstance(battery, bool):
                return False
            round_trip_km = self._distance_km(candidate, target_coordinates) * 2.0
            speed = candidate.get("speed", 20.0)
            if (
                not isinstance(speed, (int, float))
                or isinstance(speed, bool)
                or not math.isfinite(speed)
                or speed <= 0
            ):
                return False
            required_battery = min(
                100.0,
                MIN_RTH_RESERVE_PERCENT
                + round_trip_km * self.estimated_battery_percent_per_km(speed),
            )
            return battery >= required_battery

        candidates = [
            candidate
            for candidate in fleet_candidates
            if isinstance(candidate.get("battery"), (int, float))
            and not isinstance(candidate.get("battery"), bool)
            and math.isfinite(candidate["battery"])
            and 25.0 <= candidate["battery"] <= 100.0
            and candidate.get("airworthiness_cert_valid") is True
            and bool(candidate.get("uom_registration_id"))
            and candidate.get("is_available") is not False
            and candidate.get("leader_id") is None
            and not str(candidate.get("flight_mode", "")).startswith("RTH_")
            and not str(candidate.get("flight_mode", "")).startswith("TCAS_")
            and not str(candidate.get("flight_mode", "")).startswith("FORMATION_")
            and candidate.get("flight_mode")
            not in {
                "RETURNED_TO_BASE",
                "RETURNING_TO_BASE",
                "DESCENT_TO_VERTIPORT",
                "HOVER_TRANSFER",
            }
            and has_mission_reserve(candidate)
            and self._supports_profiles(candidate, requested_profiles)
        ]
        if not candidates:
            raise ValueError(
                "没有满足适航、电量返航储备与指令机型约束的可用无人机"
            )

        def bid_score(candidate: Mapping[str, Any]) -> tuple[float, str]:
            distance_km = self._distance_km(candidate, target_coordinates)
            battery = float(candidate["battery"])
            workload_km = max(
                0.0,
                float(candidate.get("remaining_route_distance_m", 0.0)) / 1000.0,
            )
            score = (
                distance_km * 2.0
                + (100.0 - battery) * 0.25
                + min(workload_km, 30.0) * 0.8
            )
            return score, str(candidate["id"])

        best_uav = min(candidates, key=bid_score)
        mission_name = self._mission_name(command, target_sector)
        confidence = min(
            0.97,
            0.76
            + (0.08 if target_sector != "SECTOR-CENTRAL" or any(
                keyword in command for keyword in ("福田", "医院", "市民中心")
            ) else 0.0)
            + min(0.1, len(requested_profiles) * 0.05)
            + (0.03 if any(keyword in command for keyword in ("送", "派", "调", "急")) else 0.0),
        )
        reasoning = (
            f"采用离线规则解析，目标空域为 {target_sector}；通过适航、UOM 与往返航程电量储备筛选"
        )
        if requested_profiles:
            reasoning += f"，并满足机型约束 {', '.join(sorted(requested_profiles))}"
        reasoning += (
            f"。综合距离、电量与剩余航程负载后，选派 {best_uav['id']} "
            f"(电量 {float(best_uav['battery']):.1f}%)。"
        )

        action_plan = {
            "intent": "DISPATCH_MISSION",
            "confidence": confidence,
            "mission_name": mission_name,
            "target_sector": target_sector,
            "assigned_uav": best_uav["id"],
            "target_coordinates": target_coordinates,
            "reasoning": reasoning,
        }
        self.record_log(
            "INFO",
            "AI 意图槽位解析完成",
            f"指令“{command[:120]}”已完成目标、机型与候选机识别，候选为 {best_uav['id']}。",
        )
        return action_plan

    def evaluate_wind_impact(
        self,
        drone: Mapping[str, Any],
        wind_hazards: Sequence[WindHazardZone],
    ) -> dict[str, Any]:
        drone_id = str(drone.get("id", "UNKNOWN"))
        battery = drone.get("battery", 0.0)
        remaining_route_distance_m = drone.get("remaining_route_distance_m", 0.0)
        rth_distance_m = drone.get("rth_distance_m", 0.0)
        speed = drone.get("speed", 20.0)
        drain_multiplier = drone.get("drain_multiplier", 1.0)
        if (
            not isinstance(battery, (int, float))
            or isinstance(battery, bool)
            or not math.isfinite(battery)
            or not 0 <= battery <= 100
            or not isinstance(remaining_route_distance_m, (int, float))
            or isinstance(remaining_route_distance_m, bool)
            or not math.isfinite(remaining_route_distance_m)
            or remaining_route_distance_m < 0
            or not isinstance(rth_distance_m, (int, float))
            or isinstance(rth_distance_m, bool)
            or not math.isfinite(rth_distance_m)
            or rth_distance_m < 0
            or not isinstance(speed, (int, float))
            or isinstance(speed, bool)
            or not math.isfinite(speed)
            or speed <= 0
            or not isinstance(drain_multiplier, (int, float))
            or isinstance(drain_multiplier, bool)
            or not math.isfinite(drain_multiplier)
            or drain_multiplier < 0
        ):
            raise ValueError("Wind impact input contains invalid battery or route data")

        required_battery = min(
            100.0,
            MIN_RTH_RESERVE_PERCENT
            + (remaining_route_distance_m + rth_distance_m)
            / 1000.0
            * self.estimated_battery_percent_per_km(speed, drain_multiplier),
        )
        battery_margin = battery - required_battery
        location = {"lon": float(drone["lon"]), "lat": float(drone["lat"])}
        heading = float(drone.get("heading", 0.0))
        max_limit = self.max_wind_resistance.get(drone_id, 12.0)
        battery_low = battery_margin < 0.0

        for hazard in wind_hazards:
            distance_m = self._distance_km(location, hazard.__dict__) * 1000.0
            if distance_m > hazard.radius_m:
                continue

            headwind_component = hazard.wind_speed_mps * math.cos(
                math.radians(heading - hazard.direction_deg)
            )
            if hazard.wind_speed_mps > max_limit or battery_low:
                warning = (
                    f"剩余电量 {battery:.1f}% 不足以覆盖原航线与 RTH 储备"
                    if battery_low
                    else f"风速 {hazard.wind_speed_mps:.1f} m/s 超过机体抗风上限 {max_limit:.1f} m/s"
                )
                return {
                    "in_hazard": True,
                    "hazard_name": hazard.name,
                    "wind_speed": hazard.wind_speed_mps,
                    "headwind": round(headwind_component, 1),
                    "required_battery": round(required_battery, 1),
                    "battery_margin": round(battery_margin, 1),
                    "decision": "FORCE_RTH",
                    "drain_multiplier": 3.5,
                    "warning": f"风场/电量威胁，强制中止任务并返航：{warning}",
                }
            return {
                "in_hazard": True,
                "hazard_name": hazard.name,
                "wind_speed": hazard.wind_speed_mps,
                "headwind": round(headwind_component, 1),
                "required_battery": round(required_battery, 1),
                "battery_margin": round(battery_margin, 1),
                "decision": "RESIST_WIND",
                "drain_multiplier": 1.8,
                "warning": (
                    f"遭遇 {hazard.wind_speed_mps:.1f} m/s 阵风，启动姿态与航速补偿"
                ),
            }

        if battery_low:
            return {
                "in_hazard": False,
                "hazard_name": None,
                "wind_speed": 0.0,
                "headwind": 0.0,
                "required_battery": round(required_battery, 1),
                "battery_margin": round(battery_margin, 1),
                "decision": "FORCE_RTH",
                "drain_multiplier": 3.5,
                "warning": (
                    f"当前电量 {battery:.1f}% 不足以覆盖原航线与 "
                    f"{required_battery:.1f}% 的返航储备"
                ),
            }

        return {
            "in_hazard": False,
            "hazard_name": None,
            "wind_speed": 0.0,
            "headwind": 0.0,
            "required_battery": round(required_battery, 1),
            "battery_margin": round(battery_margin, 1),
            "decision": "NORMAL",
            "drain_multiplier": 1.0,
            "warning": None,
        }
