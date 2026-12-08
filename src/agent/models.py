"""Typed records that move between agents. Every A2A payload is one of these, validated on the way in."""
from __future__ import annotations

from enum import IntEnum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .world import as_point


class Priority(IntEnum):
    """Lower value = served first."""
    MEDICAL = 0
    URGENT = 1
    EXPRESS = 2
    FRAGILE = 3
    STANDARD = 4


class Order(BaseModel):
    """An order as the Order Analyst understands it."""
    model_config = ConfigDict(frozen=True)
    id: int
    text: str
    mass: float = Field(gt=0)
    destination: tuple[float, float]
    priority: Priority
    tag: str
    parse_note: str = ""

    @field_validator("destination", mode="before")
    @classmethod
    def _point(cls, v):
        return as_point(v)


class DroneView(BaseModel):
    """A drone as seen in one tick of the world state."""
    name: str
    pos: tuple[float, float]
    bat: float
    load: float
    capacity: float
    status: str
    speed: float
    discharge: float

    @field_validator("pos", mode="before")
    @classmethod
    def _point(cls, v):
        return as_point(v)


class Mission(BaseModel):
    """What the Allocator proposes and the Auditor signs off: one trip for one drone."""
    drone: str
    order_ids: list[int]
    stops: list[tuple[float, float]]          # delivery points in flight order
    return_home: bool                          # False = one-way: the drone parks at its last stop
    route_length: float
    energy: float                              # battery % the trip needs (clear weather)
    battery_at_start: float
    medical_stops: list[tuple[float, float]] = []   # stops that carry a medical order (safe mode finishes these first)
    reason: str = ""

    @field_validator("stops", mode="before")
    @classmethod
    def _points(cls, v):
        return [as_point(p) for p in v]


class Verdict(BaseModel):
    approved: bool
    reason: str
    reserve_after: Optional[float] = None      # battery % left when the plan completes


class Action(BaseModel):
    """One engine action. `target` is always a tuple when it reaches the engine."""
    drone: str
    action: Literal["MOVE", "PICKUP", "DELIVER", "CHARGE"]
    target: Optional[tuple[float, float]] = None
    order_id: Optional[int] = None

    def to_engine(self) -> dict:
        params: dict = {}
        if self.action == "MOVE":
            params["target"] = as_point(self.target)
        elif self.action == "PICKUP":
            params["order_id"] = self.order_id
        return {"action": self.action, "params": params}
