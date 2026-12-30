"""Frozen geographic inputs and demand for offline city-network measurements."""
import json
from math import dist, hypot
from pathlib import Path
from random import Random

from pydantic import Field

from algorithms.city_delivery import LocalFrame
from backend import delivery_rolling
from backend.delivery_runtime import DeliveryRun
from backend.delivery_scenarios import Center, Drone, Rectangle, ScenarioDocument


DATA = Path(__file__).with_name("urban_data") / "city.json"
PROFILES = {"steady": 60, "peak": 120, "overload": 200}
CONFIG = dict(duration_s=1800, deadline_s=1200, pack_kwh=1.2, kwh_price=0.85,
              charge_efficiency=0.9, km_cost=0.18, fleet_hour_cost=8.0)


class StudyCenter(Center):
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-85, le=85)


class StudyScene(ScenarioDocument):
    """For in-memory runs only. No change to API, persistence or replay limits."""
    center: StudyCenter
    drones: list[Drone] = Field(min_length=1, max_length=100)
    obstacles: list[Rectangle] = Field(max_length=64)


def read_city():
    return json.loads(DATA.read_text(encoding="utf-8"))


def project(city):
    lon, lat = city["center"]
    east, north = LocalFrame(lon, lat).scales()

    def xy(x, y):
        return (x - lon) * east, (y - lat) * north

    points = {p["id"]: xy(p["lon"], p["lat"]) for p in city["points"]}
    if len(points) != len(city["points"]) or len(points) < 12:
        raise ValueError("需要至少 12 个独立城市点位")
    blocks = []
    for item in city["blocks"]:
        x0, y0 = xy(item["west"], item["south"])
        x1, y1 = xy(item["east"], item["north"])
        if x1 <= x0 or y1 <= y0:
            raise ValueError("无效的建筑边界")
        blocks.append(dict(id=str(item["id"]), x=(x0 + x1) / 2, y=(y0 + y1) / 2,
                           half_x=max(10, (x1 - x0) / 2), half_y=max(10, (y1 - y0) / 2)))
    return points, blocks


def bases(points):
    # Six dispersed home stations. Each larger fleet keeps all previous vehicles.
    keys = sorted(points)
    chosen = [min(keys, key=lambda k: hypot(*points[k]))]
    while len(chosen) < 6:
        chosen.append(max(keys, key=lambda k: min(dist(points[k], points[j]) for j in chosen)))
    return chosen


def demand(points, profile, seed):
    """Stratified releases, with a middle-third surge for the peak workload."""
    count = PROFILES[profile]
    counts = (24, 72, 24) if profile == "peak" else (count // 3, count - 2 * (count // 3), count // 3)
    rng = Random(seed)
    span = CONFIG["duration_s"] / 3
    keys = sorted(points)
    rng.shuffle(keys)
    stores = keys[:len(keys) // 3]
    stops = keys[len(stores):]
    rows = []
    for section, size in enumerate(counts):
        for i in range(size):
            release = section * span + (i + rng.random()) * span / size
            rows.append(dict(id=f"O{len(rows) + 1:03d}", release_s=round(release, 3),
                             pickup=rng.choice(stores), dropoff=rng.choice(stops),
                             payload_kg=rng.choice([0.6, 0.9, 1.2, 1.5, 2.0]),
                             priority=rng.choices([0, 1, 2], weights=[75, 20, 5])[0]))
    return rows


def prepare(city, fleet, profile, seed, geometry):
    if geometry not in ("city", "clear"):
        raise ValueError("未知城市约束")
    points, blocks = project(city)
    sites = bases(points)
    rows = demand(points, profile, seed)
    lon, lat = city["center"]
    doc = StudyScene(
        name="城市航网离线压测", city_name=city["city"], center=dict(lon=lon, lat=lat), seed=seed,
        stations=[dict(id=f"S{i}", name=str(key), x=points[key][0], y=points[key][1], charging_slots=2)
                  for i, key in enumerate(sites)],
        drones=[dict(id=f"D{i+1:03d}", station_id=f"S{i % len(sites)}",
                     speed_mps=14, capacity_kg=3, battery_percent=40 + i * 17 % 61)
                for i in range(fleet)],
        # The network footprint uses the frozen set of endpoints. Only release
        # events make individual orders visible to the dispatcher.
        orders=[dict(id=o["id"], pickup=points[o["pickup"]], dropoff=points[o["dropoff"]],
                     payload_kg=o["payload_kg"], deadline_minutes=CONFIG["deadline_s"] / 60)
                for o in rows],
        obstacles=blocks if geometry == "city" else [],
    )
    homes = {s.id: (s.x, s.y) for s in doc.stations}
    resources = dict(source="sample", coordinated=True, city_network=True, tasks={}, free={},
                     origins={d.id: homes[d.station_id] for d in doc.drones},
                     slots={s.id: s.charging_slots for s in doc.stations})
    run = DeliveryRun(lon, lat, seed=seed, city_name=doc.city_name, scenario=doc,
                      include_scenario_orders=False, method="distance_eta", dispatch_mode="rolling",
                      continuous=resources, clock=lambda: 0)
    run.recording.preview = True
    for order, row in zip(doc.orders, rows, strict=True):
        delivery_rolling.submit(run, order.pickup, order.dropoff, order.payload_kg, CONFIG["deadline_s"],
                                order_id=order.id, release_at=row["release_s"], priority=row["priority"],
                                batch=True)
    return run, rows
