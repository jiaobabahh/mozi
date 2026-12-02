import heapq
import math
from dataclasses import dataclass
from itertools import count

from backend.simulator import (
    METERS_PER_DEGREE_LAT,
    METERS_PER_DEGREE_LON,
)

GeoPoint = tuple[float, float, float]
EnuPoint = tuple[float, float, float]
GridPoint = tuple[int, int, int]


class NoSafePathError(ValueError):
    """Raised when no collision-free route exists within the search bounds."""


@dataclass(frozen=True)
class ObstacleCylinder:
    lon: float
    lat: float
    radius_m: float
    min_alt: float
    max_alt: float
    name: str = "禁飞区"

    def __post_init__(self) -> None:
        values = (self.lon, self.lat, self.radius_m, self.min_alt, self.max_alt)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Obstacle dimensions and coordinates must be finite")
        if not -180 <= self.lon <= 180 or not -90 <= self.lat <= 90:
            raise ValueError("Obstacle coordinates are outside WGS84 bounds")
        if self.radius_m <= 0:
            raise ValueError("Obstacle radius must be greater than zero")
        if self.min_alt < 0 or self.max_alt <= self.min_alt:
            raise ValueError("Obstacle altitude bounds are invalid")


@dataclass(frozen=True)
class _ObstacleEnu:
    x: float
    y: float
    radius: float
    min_z: float
    max_z: float


class AStar3DPlanner:
    def __init__(
        self,
        grid_res_xy: float = 100.0,
        grid_res_z: float = 20.0,
        max_iterations: int = 30000,
        safety_margin: float = 40.0,
    ) -> None:
        if grid_res_xy <= 0 or grid_res_z <= 0:
            raise ValueError("Grid resolutions must be greater than zero")
        if max_iterations <= 0 or safety_margin < 0:
            raise ValueError("Search limits and safety margin are invalid")

        self.res_xy = grid_res_xy
        self.res_z = grid_res_z
        self.max_iterations = max_iterations
        self.safety_margin = safety_margin

    @staticmethod
    def _validate_geo(point: GeoPoint, label: str) -> None:
        if len(point) != 3 or not all(math.isfinite(value) for value in point):
            raise ValueError(f"{label} must contain three finite coordinates")
        lon, lat, alt = point
        if not -180 <= lon <= 180 or not -90 <= lat <= 90 or alt < 0:
            raise ValueError(f"{label} is outside valid WGS84 flight bounds")

    @staticmethod
    def _geo_to_enu(
        point: GeoPoint, ref_lon: float, ref_lat: float, ref_alt: float
    ) -> EnuPoint:
        lon, lat, alt = point
        return (
            (lon - ref_lon) * METERS_PER_DEGREE_LON,
            (lat - ref_lat) * METERS_PER_DEGREE_LAT,
            alt - ref_alt,
        )

    @staticmethod
    def _enu_to_geo(
        point: EnuPoint, ref_lon: float, ref_lat: float, ref_alt: float
    ) -> GeoPoint:
        x, y, z = point
        return (
            round(ref_lon + x / METERS_PER_DEGREE_LON, 6),
            round(ref_lat + y / METERS_PER_DEGREE_LAT, 6),
            round(ref_alt + z, 1),
        )

    @staticmethod
    def _grid_to_enu(
        point: GridPoint, res_xy: float, res_z: float
    ) -> EnuPoint:
        x, y, z = point
        return x * res_xy, y * res_xy, z * res_z

    def _is_colliding(
        self, point: EnuPoint, obstacles: list[_ObstacleEnu]
    ) -> bool:
        x, y, z = point
        for obstacle in obstacles:
            if (
                math.hypot(x - obstacle.x, y - obstacle.y)
                <= obstacle.radius + self.safety_margin
                and obstacle.min_z - self.safety_margin
                <= z
                <= obstacle.max_z + self.safety_margin
            ):
                return True
        return False

    def _has_line_of_sight(
        self,
        start: EnuPoint,
        end: EnuPoint,
        obstacles: list[_ObstacleEnu],
    ) -> bool:
        distance = math.dist(start, end)
        steps = max(math.ceil(distance / 25.0), 1)
        for step in range(steps + 1):
            ratio = step / steps
            point = tuple(
                start[index] + (end[index] - start[index]) * ratio
                for index in range(3)
            )
            if self._is_colliding(point, obstacles):
                return False
        return True

    def route_is_safe(
        self, route: list[GeoPoint], obstacles: list[ObstacleCylinder]
    ) -> bool:
        if len(route) < 2:
            return False
        start = route[0]
        self._validate_geo(start, "Route start")
        enu_obstacles = [
            _ObstacleEnu(
                x=(obstacle.lon - start[0]) * METERS_PER_DEGREE_LON,
                y=(obstacle.lat - start[1]) * METERS_PER_DEGREE_LAT,
                radius=obstacle.radius_m,
                min_z=obstacle.min_alt - start[2],
                max_z=obstacle.max_alt - start[2],
            )
            for obstacle in obstacles
        ]
        for point in route:
            self._validate_geo(point, "Route waypoint")
        return all(
            self._has_line_of_sight(
                self._geo_to_enu(route[index], *start),
                self._geo_to_enu(route[index + 1], *start),
                enu_obstacles,
            )
            for index in range(len(route) - 1)
        )

    def plan(
        self,
        start_geo: GeoPoint,
        goal_geo: GeoPoint,
        obstacles: list[ObstacleCylinder],
    ) -> list[GeoPoint]:
        self._validate_geo(start_geo, "Start point")
        self._validate_geo(goal_geo, "Goal point")
        if not obstacles:
            return [start_geo, goal_geo]

        ref_lon, ref_lat, ref_alt = start_geo
        start_enu: EnuPoint = (0.0, 0.0, 0.0)
        goal_enu = self._geo_to_enu(goal_geo, ref_lon, ref_lat, ref_alt)
        enu_obstacles = [
            _ObstacleEnu(
                x=(obstacle.lon - ref_lon) * METERS_PER_DEGREE_LON,
                y=(obstacle.lat - ref_lat) * METERS_PER_DEGREE_LAT,
                radius=obstacle.radius_m,
                min_z=obstacle.min_alt - ref_alt,
                max_z=obstacle.max_alt - ref_alt,
            )
            for obstacle in obstacles
        ]

        if self._is_colliding(start_enu, enu_obstacles):
            raise NoSafePathError(
                "无人机当前位置处于禁飞区安全边界内，无法生成无冲突航线"
            )
        if self._is_colliding(goal_enu, enu_obstacles):
            raise NoSafePathError("任务目标点位于禁飞区安全边界内")
        if self._has_line_of_sight(start_enu, goal_enu, enu_obstacles):
            return [start_geo, goal_geo]

        def to_grid(point: EnuPoint) -> GridPoint:
            return (
                round(point[0] / self.res_xy),
                round(point[1] / self.res_xy),
                round(point[2] / self.res_z),
            )

        start_grid = to_grid(start_enu)
        goal_grid = to_grid(goal_enu)
        max_radius = max(obstacle.radius for obstacle in enu_obstacles)
        xy_padding = max_radius + self.safety_margin + 2 * self.res_xy
        min_x = min(0.0, goal_enu[0], *(o.x - o.radius for o in enu_obstacles)) - xy_padding
        max_x = max(0.0, goal_enu[0], *(o.x + o.radius for o in enu_obstacles)) + xy_padding
        min_y = min(0.0, goal_enu[1], *(o.y - o.radius for o in enu_obstacles)) - xy_padding
        max_y = max(0.0, goal_enu[1], *(o.y + o.radius for o in enu_obstacles)) + xy_padding
        min_z = -ref_alt
        max_z = (
            max(0.0, goal_enu[2], *(o.max_z for o in enu_obstacles))
            + self.safety_margin
            + 2 * self.res_z
        )

        directions = [
            (dx, dy, dz)
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
            for dz in (-1, 0, 1)
            if (dx, dy, dz) != (0, 0, 0)
        ]
        open_set: list[tuple[float, int, GridPoint]] = []
        order = count()

        def heuristic(point: GridPoint) -> float:
            enu_point = self._grid_to_enu(point, self.res_xy, self.res_z)
            return math.dist(enu_point, goal_enu)

        heapq.heappush(open_set, (heuristic(start_grid), next(order), start_grid))
        came_from: dict[GridPoint, GridPoint] = {}
        g_score = {start_grid: 0.0}
        closed: set[GridPoint] = set()
        terminal: GridPoint | None = None

        for _ in range(self.max_iterations):
            if not open_set:
                break
            _, _, current = heapq.heappop(open_set)
            if current in closed:
                continue
            closed.add(current)
            current_enu = self._grid_to_enu(current, self.res_xy, self.res_z)

            if (
                heuristic(current) <= max(1000.0, 4 * self.res_xy)
                and self._has_line_of_sight(current_enu, goal_enu, enu_obstacles)
            ):
                terminal = current
                break

            for dx, dy, dz in directions:
                neighbor = (current[0] + dx, current[1] + dy, current[2] + dz)
                if neighbor in closed:
                    continue
                neighbor_enu = self._grid_to_enu(neighbor, self.res_xy, self.res_z)
                nx, ny, nz = neighbor_enu
                if (
                    nx < min_x
                    or nx > max_x
                    or ny < min_y
                    or ny > max_y
                    or nz < min_z
                    or nz > max_z
                    or self._is_colliding(neighbor_enu, enu_obstacles)
                ):
                    continue

                move_cost = math.dist(current_enu, neighbor_enu)
                if dz != 0:
                    move_cost += 15.0
                tentative_g = g_score[current] + move_cost
                if tentative_g >= g_score.get(neighbor, math.inf):
                    continue

                came_from[neighbor] = current
                g_score[neighbor] = tentative_g
                heapq.heappush(
                    open_set,
                    (tentative_g + heuristic(neighbor), next(order), neighbor),
                )

        if terminal is None:
            raise NoSafePathError(
                f"在 {self.max_iterations} 次搜索内未找到安全航线"
            )

        grid_path = [terminal]
        while grid_path[-1] != start_grid:
            grid_path.append(came_from[grid_path[-1]])
        grid_path.reverse()

        raw_path: list[EnuPoint] = [start_enu]
        raw_path.extend(
            self._grid_to_enu(point, self.res_xy, self.res_z)
            for point in grid_path[1:]
        )
        if raw_path[-1] != goal_enu:
            raw_path.append(goal_enu)

        smooth_path = [raw_path[0]]
        index = 0
        while index < len(raw_path) - 1:
            furthest = index + 1
            for candidate in range(len(raw_path) - 1, index + 1, -1):
                if self._has_line_of_sight(
                    raw_path[index], raw_path[candidate], enu_obstacles
                ):
                    furthest = candidate
                    break
            smooth_path.append(raw_path[furthest])
            index = furthest

        result = [
            start_geo,
            *(
                self._enu_to_geo(point, ref_lon, ref_lat, ref_alt)
                for point in smooth_path[1:-1]
            ),
            goal_geo,
        ]
        if not self.route_is_safe(result, obstacles):
            raise NoSafePathError("航线平滑后未通过禁飞区碰撞校验")
        return result
