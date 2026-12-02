import math
from collections.abc import Mapping, Sequence
from typing import Any

from backend.compliance import FlightComplianceEngine
from algorithms.a_star_3d import ObstacleCylinder

Coordinate = dict[str, float]


class ContractNetScheduler:
    def __init__(
        self,
        compliance_engine: FlightComplianceEngine,
        max_bid_distance_km: float = 25.0,
    ) -> None:
        if not math.isfinite(max_bid_distance_km) or max_bid_distance_km <= 0:
            raise ValueError("Maximum bid distance must be positive and finite")
        self.compliance = compliance_engine
        self.max_bid_distance_km = max_bid_distance_km

    @staticmethod
    def _distance_km(
        first: Mapping[str, float], second: Mapping[str, float]
    ) -> float:
        dx = (second["lon"] - first["lon"]) * 102600.0
        dy = (second["lat"] - first["lat"]) * 111000.0
        return math.hypot(dx, dy) / 1000.0

    def _calculate_bid_cost(
        self,
        uav: Mapping[str, Any],
        task_origin: Mapping[str, float],
        distance_km: float | None = None,
    ) -> float:
        distance = (
            distance_km
            if distance_km is not None
            else self._distance_km(uav, task_origin)
        )
        battery = float(uav["battery"])
        battery_penalty = (100.0 - battery) * 0.4
        task_load_penalty = uav.get("task_load_penalty")
        if (
            isinstance(task_load_penalty, (int, float))
            and not isinstance(task_load_penalty, bool)
            and math.isfinite(task_load_penalty)
            and task_load_penalty >= 0
        ):
            load_penalty = float(task_load_penalty)
        else:
            load_penalty = 30.0 if uav.get("task_id") else 0.0
        payload_capacity = float(uav.get("payload_capacity_kg", 0.0))
        payload = float(uav.get("requested_payload_kg", 0.0))
        capacity_ratio = payload / payload_capacity if payload_capacity > 0 else 1.0
        payload_penalty = capacity_ratio * 12.0
        return round(distance * 2.5 + battery_penalty + load_penalty + payload_penalty, 2)

    def dispatch_tender(
        self,
        task: Mapping[str, Any],
        candidates: Sequence[Mapping[str, Any]],
        obstacles: Sequence[ObstacleCylinder],
    ) -> dict[str, Any]:
        waypoints = task.get("waypoints")
        if (
            not isinstance(waypoints, Sequence)
            or isinstance(waypoints, (str, bytes))
            or len(waypoints) < 2
            or not all(self.compliance.is_valid_coordinate(point) for point in waypoints)
        ):
            return {
                "status": "DISPATCH_FAILED",
                "reason": "REJECTED: 招标任务航路数据无效",
                "task_id": task.get("id", "UNKNOWN"),
                "winner_id": None,
                "clearance_token": None,
                "winning_cost": None,
                "all_bids": [],
            }

        task_origin = waypoints[0]
        task_payload = task.get("payload_kg", 0.0)
        if (
            not isinstance(task_payload, (int, float))
            or isinstance(task_payload, bool)
            or not math.isfinite(task_payload)
            or task_payload < 0
        ):
            return {
                "status": "DISPATCH_FAILED",
                "reason": "REJECTED: 任务载荷参数无效",
                "task_id": task.get("id", "UNKNOWN"),
                "winner_id": None,
                "clearance_token": None,
                "winning_cost": None,
                "all_bids": [],
            }

        bids: list[dict[str, Any]] = []
        approved_routes: dict[str, list[Coordinate]] = {}
        clearance_tokens: dict[str, str] = {}
        for candidate in candidates:
            uav_id = candidate.get("id")
            if not isinstance(uav_id, str) or not uav_id:
                continue

            bid: dict[str, Any] = {
                "uav_id": uav_id,
                "qualified": False,
                "disqualify_reason": None,
                "bid_cost": None,
                "current_battery": candidate.get("battery"),
                "distance_km": None,
            }
            if candidate.get("is_available") is False:
                unavailable_reason = candidate.get("availability_reason")
                bid["disqualify_reason"] = (
                    unavailable_reason
                    if isinstance(unavailable_reason, str) and unavailable_reason
                    else "REJECTED: 飞行器正执行不可中断的安全处置"
                )
                bids.append(bid)
                continue

            qualified, reason = self.compliance.audit_uav_qualification(candidate)
            if not qualified:
                bid["disqualify_reason"] = reason
                bids.append(bid)
                continue

            payload_capacity = candidate.get("payload_capacity_kg")
            if (
                not isinstance(payload_capacity, (int, float))
                or isinstance(payload_capacity, bool)
                or not math.isfinite(payload_capacity)
                or payload_capacity < task_payload
            ):
                bid["disqualify_reason"] = "REJECTED: 机型载荷能力不足"
                bids.append(bid)
                continue

            if not self.compliance.is_valid_coordinate(candidate):
                bid["disqualify_reason"] = "REJECTED: 无人机当前位置数据无效"
                bids.append(bid)
                continue

            try:
                distance_km = self._distance_km(candidate, task_origin)
            except (KeyError, TypeError, ValueError):
                bid["disqualify_reason"] = "REJECTED: 无法确定机体当前位置"
                bids.append(bid)
                continue
            bid["distance_km"] = round(distance_km, 2)
            if distance_km > self.max_bid_distance_km:
                bid["disqualify_reason"] = (
                    f"REJECTED: 距离任务起点 {distance_km:.1f} 公里，超出竞标范围"
                )
                bids.append(bid)
                continue

            current_position = {
                "lon": float(candidate["lon"]),
                "lat": float(candidate["lat"]),
                "alt": float(candidate["alt"]),
            }
            candidate_route = [current_position, *waypoints]
            route_ok, route_message, clearance_token = (
                self.compliance.audit_flight_plan(candidate_route, obstacles)
            )
            if not route_ok or clearance_token is None:
                bid["disqualify_reason"] = route_message
                bids.append(bid)
                continue

            bid["qualified"] = True
            bid["bid_cost"] = self._calculate_bid_cost(
                {
                    **candidate,
                    "requested_payload_kg": task_payload,
                },
                task_origin,
                distance_km,
            )
            bid["airspace_authorized"] = True
            bids.append(bid)
            approved_routes[uav_id] = candidate_route
            clearance_tokens[uav_id] = clearance_token

        valid_bids = [bid for bid in bids if bid["qualified"]]
        if not valid_bids:
            reason = next(
                (
                    bid["disqualify_reason"]
                    for bid in bids
                    if bid["disqualify_reason"]
                    and "侵入管制空域" in bid["disqualify_reason"]
                ),
                "无可满足适航、电量储备、载荷、航程与空域审批要求的机体",
            )
            return {
                "status": "DISPATCH_FAILED",
                "reason": reason,
                "task_id": task.get("id", "UNKNOWN"),
                "winner_id": None,
                "clearance_token": None,
                "winning_cost": None,
                "all_bids": bids,
            }

        winner = min(valid_bids, key=lambda bid: (bid["bid_cost"], bid["uav_id"]))
        winner_id = winner["uav_id"]
        return {
            "status": "SUCCESS",
            "task_id": task["id"],
            "clearance_token": clearance_tokens[winner_id],
            "winner_id": winner_id,
            "winning_cost": winner["bid_cost"],
            "awarded_waypoints": approved_routes[winner_id],
            "all_bids": bids,
        }
