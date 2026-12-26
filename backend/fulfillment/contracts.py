"""Request shapes shared by the HTTP entry points. No application state."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


class Body(BaseModel):
    model_config = ConfigDict(extra='forbid')


class WechatCode(Body):
    code: str = Field(min_length=1, max_length=256)


class Purchase(Body):
    product: str
    station: str
    request_key: str = Field(min_length=8, max_length=100)
    scheduled: int | None = None


class Companion(Body):
    id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1, strict=True)


class Change(Body):
    companion: Companion | None = None
    version: int = Field(ge=1)
    policy_version: int | None = Field(default=None, ge=1)
    recommended: bool = Field(default=False, strict=True)
    action: Literal[
        'cancel',
        'accept',
        'reject',
        'ready',
        'assign',
        'priority',
        'takeover',
        'resume',
        'load',
        'record_load',
        'arrive',
        'handover',
        'collect',
        'undo_collect',
        'verify_pickup',
        'resolve_pickup',
    ]
    pickup_code: str = Field(default='', max_length=16)
    device: str = ''
    reason: str = Field(default='', max_length=200)
    priority: int = Field(default=0, ge=0, le=2)


class PolicyChange(Body):
    mode: Literal['manual', 'recommend', 'auto']
    version: int = Field(ge=1, strict=True)


class RouteChoice(Body):
    version: int = Field(ge=1, strict=True)
    goal: Literal['time', 'distance', 'energy']
    closed: Literal['', 'direct', 'express', 'eco'] = ''


class BatchCommit(Body):
    token: str = Field(pattern='^[a-f0-9]{64}$')


class FleetCommit(BatchCommit):
    objective: Literal['economy', 'speed']


class Review(Body):
    issue: int = Field(ge=1, strict=True)
    token: str = Field(pattern='^[a-f0-9]{64}$')
    decision: Literal['approve', 'decline']
    reason: str = Field(max_length=240)


class Simulation(Body):
    waves: list[StrictInt] = Field(min_length=4, max_length=4)
    devices: int = Field(ge=1, le=12, strict=True)
    slots: int = Field(ge=1, le=8, strict=True)

    @field_validator('waves')
    @classmethod
    def demand(cls, values):
        if min(values) < 0 or not 1 <= sum(values) <= 80:
            raise ValueError('四个时段订单量须非负，合计 1 至 80 单')
        return values


class ChargeChange(Body):
    action: Literal['enqueue', 'cancel', 'capacity']
    version: int = Field(ge=1, strict=True)
    device: str = ''
    station: str = ''
    slots: int | None = Field(default=None, ge=1, le=8, strict=True)


class DeviceReport(Body):
    action: Literal['online', 'offline', 'position', 'heartbeat', 'telemetry']
    battery: int | None = Field(default=None, ge=0, le=100, strict=True)
    max_payload_g: int | None = Field(default=None, ge=1, le=100000, strict=True)
    charging: bool | None = Field(default=None, strict=True)
    order_id: str | None = Field(default=None, max_length=64)
    latitude: float | None = Field(default=None, ge=-90, le=90, strict=True, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, strict=True, allow_inf_nan=False)
    altitude_m: float | None = Field(default=None, ge=0, strict=True, allow_inf_nan=False)


class IssueNote(Body):
    note: str = Field(min_length=1, max_length=300)
    request_key: str | None = Field(default=None, min_length=8, max_length=100)


class Support(Body):
    kind: Literal['complaint', 'refund']
    message: str = Field(min_length=1, max_length=300)
    request_key: str = Field(min_length=8, max_length=100)


class Reply(Body):
    reply: str = Field(min_length=1, max_length=300)
