"""Validated, immutable inputs shared by editing, live runs and paired experiments."""
import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator
from algorithms.city_delivery import Block, LocalFrame, make_scenario
from backend.delivery_dispatch import DispatchLeg, DispatchRejection, validate_dispatch

MAX_DELIVERY_DRONES = 20


def validate_checkpoint_fleet(drones):
    """Exact checkpoints must obey the same supported fleet/identity boundary."""
    if not isinstance(drones, list) or not 1 <= len(drones) <= MAX_DELIVERY_DRONES:
        raise ValueError(f'机队数量须为 1–{MAX_DELIVERY_DRONES} 架')
    ids = [drone.get('id') for drone in drones if isinstance(drone, dict)]
    if len(ids) != len(drones) or any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids):
        raise ValueError('机队编号须为非空字符串且不能重复')


class ScenarioModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Station(ScenarioModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    x: float = Field(ge=-10000, le=10000)
    y: float = Field(ge=-10000, le=10000)
    charging_slots: int = Field(default=16, ge=1, le=16, strict=True)

    @model_serializer(mode='wrap')
    def serialize_station(self, handler):
        data = handler(self)
        # Keep legacy documents and their fingerprints unchanged on round trips.
        if 'charging_slots' not in self.model_fields_set:
            data.pop('charging_slots', None)
        return data


class Drone(ScenarioModel):
    id: str = Field(min_length=1, max_length=64)
    station_id: str
    speed_mps: float = Field(default=14, ge=1, le=50)
    capacity_kg: float = Field(default=3, gt=0, le=100)
    battery_percent: float = Field(default=100, ge=0, le=100)


class ScenarioOrder(ScenarioModel):
    id: str = Field(min_length=1, max_length=64)
    pickup: tuple[float, float]
    dropoff: tuple[float, float]
    payload_kg: float = Field(default=1, gt=0, le=100)
    deadline_minutes: float = Field(default=60, ge=1, le=1440)
    dispatch: DispatchLeg | DispatchRejection | None = None

    @model_serializer(mode='wrap')
    def serialize_order(self, handler):
        data = handler(self)
        # Optional snapshot fields must not change existing experiment fingerprints.
        if self.dispatch is None:
            data.pop('dispatch', None)
        return data


class Rectangle(ScenarioModel):
    id: str = Field(min_length=1, max_length=64)
    x: float
    y: float
    half_x: float = Field(ge=10, le=2000)
    half_y: float = Field(ge=10, le=2000)


class Center(ScenarioModel):
    lon: float = Field(ge=73, le=135)
    lat: float = Field(ge=18, le=54)


class Assumptions(ScenarioModel):
    source: Literal['仿真假设'] = '仿真假设'
    drain_percent_per_km: Literal[1.5] = 1.5
    reserve_percent: Literal[25] = 25
    charge_percent_per_second: Literal[0.2] = 0.2
    service_seconds: Literal[30] = 30
    safety_margin_m: Literal[30] = 30


class ScenarioDocument(ScenarioModel):
    format: Literal['delivery-scenario-v1'] = 'delivery-scenario-v1'
    name: str = Field(min_length=1, max_length=100)
    city_name: str = Field(min_length=1, max_length=100)
    center: Center
    seed: int = Field(default=42, ge=0, le=2147483647)
    stations: list[Station] = Field(min_length=1, max_length=8)
    drones: list[Drone] = Field(max_length=MAX_DELIVERY_DRONES)
    orders: list[ScenarioOrder] = Field(max_length=200)
    obstacles: list[Rectangle] = Field(max_length=16)
    parameters: Assumptions = Field(default_factory=Assumptions)

    @property
    def dispatch_snapshot(self):
        return any(order.dispatch is not None for order in self.orders)

    @model_validator(mode='after')
    def check_references_and_geometry(self):
        for title, objects in [('站点', self.stations), ('机队', self.drones), ('订单', self.orders), ('障碍', self.obstacles)]:
            if len({item.id for item in objects}) != len(objects):
                raise ValueError(f'{title}编号不能重复')
        stations = {station.id for station in self.stations}
        for drone in self.drones:
            if drone.station_id not in stations:
                raise ValueError(f'{drone.id} 引用了不存在的站点')
        blocks = [Block(item.x, item.y, item.half_x, item.half_y) for item in self.obstacles]
        for item, block in zip(self.obstacles, blocks):
            if any(abs(value) > 10000 for value in block.footprint()):
                raise ValueError(f'{item.id} 的边界超出城市中心 ±10 公里范围')
        for station in self.stations:
            if any(block.contains((station.x, station.y)) for block in blocks):
                raise ValueError(f'{station.name} 位于障碍的 30 米保护区内，请移动站点或障碍')
        for order in self.orders:
            if any(abs(value) > 10000 for point in (order.pickup, order.dropoff) for value in point):
                raise ValueError(f'{order.id} 的取送点超出 ±10 公里范围')
        if self.dispatch_snapshot:
            validate_dispatch(self)
        elif not self.drones:
            raise ValueError('独立场景至少需要一架无人机')
        return self


def find_order_safety_warnings(document: ScenarioDocument) -> list[dict[str, str]]:
    """检测订单端点是否位于障碍保护区，不阻止场景保存。"""
    warnings = []
    blocks = [
        (obstacle.id, Block(
            obstacle.x,
            obstacle.y,
            obstacle.half_x,
            obstacle.half_y
        ))
        for obstacle in document.obstacles
    ]
    for order in document.orders:
        for point_name, point in [
            ("取货点", order.pickup),
            ("送达点", order.dropoff)
        ]:
            for obstacle_id, block in blocks:
                if block.contains(point):
                    warnings.append({
                        "order_id": order.id,
                        "point": point_name,
                        "obstacle_id": obstacle_id,
                        "message": f"{order.id} 的{point_name}位于{obstacle_id}保护区内，无法安全规划配送航线。"
                    })
    return warnings


def fingerprint(document):
    data = document.model_dump(mode='json') if isinstance(document, ScenarioDocument) else document
    # Display titles do not affect decisions; stable IDs and list order do.
    data = {key: value for key, value in data.items() if key not in ('name', 'city_name')}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                     separators=(',', ':')).encode()).hexdigest()


def build_scene(document):
    doc = document if isinstance(document, ScenarioDocument) else ScenarioDocument.model_validate(document)
    homes = {station.id: (station.x, station.y) for station in doc.stations}
    return {
        'frame': LocalFrame(doc.center.lon, doc.center.lat),
        'blocks': [
            Block(item.x, item.y, item.half_x, item.half_y)
            for item in doc.obstacles
        ],
        'homes': list(homes.values()),
        'station_ids': [item.id for item in doc.stations],
        # V2：记录每个配送站的充电位数量
        'station_charging_slots': {
            item.id: item.charging_slots
            for item in doc.stations
        },
        'drones': [
            {
                'id': item.id,
                'station_id': item.station_id,  # V2：保留所属站点
                'home': homes[item.station_id],
                'speed': item.speed_mps,
                'capacity': item.capacity_kg,
                'battery': item.battery_percent,
                'alt': 120 + index * 40
            }
            for index, item in enumerate(doc.drones)
        ],
        'orders': [
            {
                'id': item.id,
                'pickup': item.pickup,
                'dropoff': item.dropoff,
                'payload': item.payload_kg,
                'deadline_seconds': item.deadline_minutes * 60
            }
            for item in doc.orders
        ]
    }


def example_document(lon=114.0579, lat=22.5431, city_name='深圳', seed=42, count=6):
    scene = make_scenario(lon, lat, seed, count)
    return ScenarioDocument(name=f'{city_name}配送实验', city_name=city_name, center={'lon': lon, 'lat': lat}, seed=seed,
        stations=[{'id': f'站点-{index+1}', 'name': f'配送站 {index+1}', 'x': point[0], 'y': point[1]}
                  for index, point in enumerate(scene['homes'])],
        drones=[{'id': item['id'], 'station_id': f'站点-{index%2+1}'} for index, item in enumerate(scene['drones'])],
        orders=[{'id': item['id'], 'pickup': item['pickup'], 'dropoff': item['dropoff'], 'payload_kg': item['payload']}
                for item in scene['orders']],
        obstacles=[{'id': f'障碍-{index+1}', 'x': block.x, 'y': block.y, 'half_x': block.half, 'half_y': block.half}
                   for index, block in enumerate(scene['blocks'])])
