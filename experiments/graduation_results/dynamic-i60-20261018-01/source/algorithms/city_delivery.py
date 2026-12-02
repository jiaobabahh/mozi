"""Reproducible station-return delivery simulation; all operating inputs are assumptions.

Routes are shortest paths on a visibility graph of inflated, axis-aligned obstacle
footprints at a fixed cruise altitude. Orders are independent depot round trips.
There are no deadlines or shared station capacities in this first model.
"""
import heapq
import math
import random
from dataclasses import dataclass
from functools import lru_cache

Point = tuple[float, float]
RESERVE = 25.0
DRAIN_PER_KM = 1.5
CHARGE_PER_SECOND = 0.2
SERVICE_SECONDS = 30.0
SAFETY_MARGIN = 30.0

CITIES = [
    {"id": "shenzhen", "name": "深圳", "lon": 114.0579, "lat": 22.5431},
    {"id": "beijing", "name": "北京", "lon": 116.4074, "lat": 39.9042},
    {"id": "shanghai", "name": "上海", "lon": 121.4737, "lat": 31.2304},
    {"id": "chengdu", "name": "成都", "lon": 104.0665, "lat": 30.5723},
    {"id": "wuhan", "name": "武汉", "lon": 114.3054, "lat": 30.5931},
    {"id": "xian", "name": "西安", "lon": 108.9398, "lat": 34.3416},
]


@dataclass(frozen=True)
class LocalFrame:
    lon: float
    lat: float

    def scales(self) -> Point:
        # WGS84 radii of curvature: unlike the original Shenzhen-only constant,
        # the east-west scale changes with the selected city's latitude.
        phi = math.radians(self.lat)
        e2 = 6.69437999014e-3
        denominator = 1 - e2 * math.sin(phi) ** 2
        north = 6378137 * (1 - e2) / denominator ** 1.5
        east = 6378137 / math.sqrt(denominator) * math.cos(phi)
        return math.pi / 180 * east, math.pi / 180 * north

    def to_geo(self, point: Point, alt: float = 120) -> dict:
        east, north = self.scales()
        return {"lon": self.lon + point[0] / east, "lat": self.lat + point[1] / north, "alt": alt}


@dataclass(frozen=True)
class Block:
    x: float
    y: float
    half: float
    half_y: float | None = None

    def footprint(self):
        vertical = self.half if self.half_y is None else self.half_y
        return self.x - self.half, self.y - vertical, self.x + self.half, self.y + vertical

    def bounds(self) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = self.footprint()
        return x0 - SAFETY_MARGIN, y0 - SAFETY_MARGIN, x1 + SAFETY_MARGIN, y1 + SAFETY_MARGIN

    def contains(self, point: Point) -> bool:
        x0, y0, x1, y1 = self.bounds()
        return x0 + 1e-7 < point[0] < x1 - 1e-7 and y0 + 1e-7 < point[1] < y1 - 1e-7

    def crosses(self, start: Point, end: Point) -> bool:
        # Intersect the segment with the OPEN inflated rectangle. Touching its
        # boundary preserves the configured clearance; penetrating it is rejected.
        lo, hi = 0.0, 1.0
        x0, y0, x1, y1 = self.bounds()
        for a, b, lower, upper in [(start[0], end[0], x0, x1), (start[1], end[1], y0, y1)]:
            delta = b - a
            if abs(delta) < 1e-12:
                if a <= lower + 1e-7 or a >= upper - 1e-7:
                    return False
            else:
                t0, t1 = (lower - a) / delta, (upper - a) / delta
                lo, hi = max(lo, min(t0, t1)), min(hi, max(t0, t1))
        return hi - lo > 1e-9 and self.contains((start[0] + (end[0] - start[0]) * (lo + hi) / 2,
                                               start[1] + (end[1] - start[1]) * (lo + hi) / 2))


class VisibilityPlanner:
    def __init__(self, blocks: list[Block]):
        self.blocks = blocks
        self.vertices = []
        for block in blocks:
            x0, y0, x1, y1 = block.bounds()
            for point in [(x0, y0), (x0, y1), (x1, y0), (x1, y1)]:
                if not any(other.contains(point) for other in blocks) and point not in self.vertices:
                    self.vertices.append(point)
        self.edges = [[] for _ in self.vertices]
        for i, start in enumerate(self.vertices):
            for j in range(i):
                if self.visible(start, self.vertices[j]):
                    weight = math.dist(start, self.vertices[j])
                    self.edges[i].append((j, weight))
                    self.edges[j].append((i, weight))

    def visible(self, start: Point, end: Point) -> bool:
        return not any(block.crosses(start, end) for block in self.blocks)

    @lru_cache(maxsize=2048)
    def path(self, start: Point, end: Point) -> tuple[Point, ...]:
        if any(block.contains(start) or block.contains(end) for block in self.blocks):
            raise ValueError('取送点或站点位于障碍保护区内')
        if self.visible(start, end):
            return start, end
        points = [*self.vertices, start, end]
        edges = [list(edge) for edge in self.edges] + [[], []]
        for i in [len(points) - 2, len(points) - 1]:
            for j in range(i):
                if self.visible(points[i], points[j]):
                    weight = math.dist(points[i], points[j])
                    edges[i].append((j, weight))
                    edges[j].append((i, weight))
        source, target = len(points) - 2, len(points) - 1
        distances, previous, queue = {source: 0.0}, {}, [(0.0, source)]
        while queue:
            cost, node = heapq.heappop(queue)
            if cost > distances[node]:
                continue
            if node == target:
                route = [target]
                while route[-1] != source:
                    route.append(previous[route[-1]])
                return tuple(points[i] for i in reversed(route))
            for neighbor, weight in edges[node]:
                candidate = cost + weight
                if candidate < distances.get(neighbor, math.inf):
                    distances[neighbor], previous[neighbor] = candidate, node
                    heapq.heappush(queue, (candidate, neighbor))
        raise ValueError('没有可用的安全航线')


def length(route) -> float:
    return sum(math.dist(a, b) for a, b in zip(route, route[1:]))


def make_scenario(lon: float, lat: float, seed: int, order_count: int) -> dict:
    rng = random.Random(seed)
    blocks = [Block(-500, 0, 300), Block(1300, 1000, 380), Block(-1700, -1100, 350), Block(300, -2200, 260)]
    homes = [(-3500.0, 0.0), (3500.0, 0.0)]

    def point() -> Point:
        for _ in range(1000):
            candidate = (rng.uniform(-4200, 4200), rng.uniform(-3200, 3200))
            if not any(block.contains(candidate) for block in blocks):
                return candidate
        raise ValueError('无法生成有效订单')

    drones = [{"id": f"配送机-{i + 1:02d}", "home": homes[i % 2], "speed": 14.0,
               "capacity": 3.0, "battery": 100.0, "alt": 120.0 + i * 40} for i in range(4)]
    orders = [{"id": f"订单-{i + 1:03d}", "pickup": point(), "dropoff": point(),
               "payload": round(rng.uniform(0.3, 2.5), 1)} for i in range(order_count)]
    return {"frame": LocalFrame(lon, lat), "blocks": blocks, "homes": homes, "drones": drones, "orders": orders}


def plan_scenario(scenario: dict, method: str, planner: VisibilityPlanner | None = None) -> dict:
    planner = planner or VisibilityPlanner(scenario['blocks'])
    frame = scenario['frame']
    available = {drone['id']: 0.0 for drone in scenario['drones']}
    batteries = {drone['id']: drone['battery'] for drone in scenario['drones']}
    jobs, rejected = [], []
    for order in scenario['orders']:
        candidates = []
        for drone in scenario['drones']:
            if order['payload'] > drone['capacity']:
                continue
            try:
                legs = [planner.path(drone['home'], order['pickup']),
                        planner.path(order['pickup'], order['dropoff']),
                        planner.path(order['dropoff'], drone['home'])]
            except ValueError:
                continue
            distances = [length(leg) for leg in legs]
            total = sum(distances)
            required = total / 1000 * DRAIN_PER_KM
            if required + RESERVE > 100:
                continue
            charge = (100 - batteries[drone['id']]) / CHARGE_PER_SECOND if batteries[drone['id']] < required + RESERVE else 0
            start = available[drone['id']] + charge
            score = total if method == 'shortest' else math.dist(drone['home'], order['pickup'])
            candidates.append((score, start, drone['id'], drone, legs, distances, required, charge))
        if not candidates:
            rejected.append({"id": order['id'], "reason": '无可用航线、载重不足或往返电量不足'})
            continue
        _, start, drone_id, drone, legs, distances, required, charge = min(candidates, key=lambda x: x[:3])
        timeline = [{"time": start, **frame.to_geo(drone['home'], drone['alt'])}]
        clock = start
        events = []
        for i, leg in enumerate(legs):
            for a, b in zip(leg, leg[1:]):
                clock += math.dist(a, b) / drone['speed']
                timeline.append({"time": clock, **frame.to_geo(b, drone['alt'])})
            events.append(clock)
            if i < 2:
                clock += SERVICE_SECONDS
                timeline.append({"time": clock, **frame.to_geo(leg[-1], drone['alt'])})
        if charge:
            batteries[drone_id] = 100.0
        battery_before = batteries[drone_id]
        batteries[drone_id] -= required
        available[drone_id] = clock
        direct = math.dist(drone['home'], order['pickup']) + math.dist(order['pickup'], order['dropoff']) + math.dist(order['dropoff'], drone['home'])
        jobs.append({"id": order['id'], "drone_id": drone_id, "start": start,
                     "pickup_at": events[0], "depart_at": events[0] + SERVICE_SECONDS,
                     "delivered_at": events[1] + SERVICE_SECONDS, "return_at": clock,
                     "distance_m": sum(distances), "detour_m": max(0, sum(distances) - direct),
                     "battery_before": battery_before, "battery_after": batteries[drone_id],
                     "charge_seconds": charge, "timeline": timeline,
                     "pickup": frame.to_geo(order['pickup'], drone['alt']),
                     "dropoff": frame.to_geo(order['dropoff'], drone['alt']), "payload_kg": order['payload']})
    return {"method": method, "jobs": jobs, "rejected": rejected,
            "total_distance_m": sum(job['distance_m'] for job in jobs),
            "average_delivery_seconds": sum(job['delivered_at'] for job in jobs) / len(jobs) if jobs else None,
            "makespan_seconds": max(available.values(), default=0),
            "completed_count": len(jobs), "detour_m": sum(job['detour_m'] for job in jobs)}


def simulate(lon: float, lat: float, seed: int, order_count: int) -> dict:
    scenario = make_scenario(lon, lat, seed, order_count)
    planner = VisibilityPlanner(scenario['blocks'])
    frame = scenario['frame']
    return {"seed": seed, "center": frame.to_geo((0, 0)),
            "model": {"source": "synthetic_demo", "altitude_model": "fixed_separate_layers",
                      "safety_margin_m": SAFETY_MARGIN, "battery_reserve_percent": RESERVE,
                      "drain_percent_per_km": DRAIN_PER_KM, "charge_percent_per_second": CHARGE_PER_SECOND,
                      "service_seconds": SERVICE_SECONDS, "route_model": "station_pickup_dropoff_station"},
            "stations": [{"id": f"配送站-{i + 1}", **frame.to_geo(home, 0)} for i, home in enumerate(scenario['homes'])],
            "drones": [{"id": drone['id'], "home": frame.to_geo(drone['home'], drone['alt']), "speed": drone['speed']} for drone in scenario['drones']],
            "obstacles": [{"id": f"模拟障碍-{i + 1}", "corners": [frame.to_geo(point, 0) for point in
                           [(block.x - block.half, block.y - block.half), (block.x + block.half, block.y - block.half),
                            (block.x + block.half, block.y + block.half), (block.x - block.half, block.y + block.half)]],
                           "height_m": 320} for i, block in enumerate(scenario['blocks'])],
            "optimized": plan_scenario(scenario, 'shortest', planner),
            "baseline": plan_scenario(scenario, 'nearest', planner)}
