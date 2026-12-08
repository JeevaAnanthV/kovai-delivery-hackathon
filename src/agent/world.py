"""Physics of the KovaiDelivery engine, written down once.

Every number here was read from src/simulation/kovai_engine.py (which we may not edit):
- battery drain = distance flown x drone discharge rate x weather multiplier
- the load a drone carries does NOT change the drain (the README says it does; the engine doesn't)
- STORMY halves speed and doubles drain, WINDY multiplies drain by 1.5
- a drone that is given no action does not move and uses no battery
- charging happens only at the hub, +10% per tick
The MCP server exposes these functions as tools; agents never re-derive physics on their own.
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

HUB: tuple[float, float] = (0.0, 0.0)
DRAIN_MULTIPLIER = {"CLEAR": 1.0, "WINDY": 1.5, "STORMY": 2.0}
SPEED_MULTIPLIER = {"CLEAR": 1.0, "WINDY": 1.0, "STORMY": 0.5}
CHARGE_PER_TICK = 10.0
ARRIVAL_EPS = 0.1  # the engine's DELIVER tolerance

Point = tuple[float, float]


def as_point(p: Sequence[float]) -> Point:
    """Normalise any (x, y) to a tuple of floats.

    The engine compares positions with `==` against the tuple (0, 0). A target that went through JSON
    comes back as a list, and a list never equals a tuple: the drone would then never charge or pick up
    again. Every target handed to the engine passes through here.
    """
    return (float(p[0]), float(p[1]))


def dist(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def at_hub(p: Sequence[float]) -> bool:
    return as_point(p) == HUB


def route_length(start: Sequence[float], stops: Iterable[Sequence[float]], return_home: bool) -> float:
    pos, total = as_point(start), 0.0
    for s in stops:
        total += dist(pos, s)
        pos = as_point(s)
    if return_home:
        total += dist(pos, HUB)
    return total


def route_energy(rate: float, start: Sequence[float], stops: Iterable[Sequence[float]], return_home: bool,
                 multiplier: float = 1.0) -> float:
    """Battery % needed to fly the route at `multiplier` (1.0 = clear weather)."""
    return route_length(start, stops, return_home) * rate * multiplier


def storm_reserve_ok(rate: float, stops: Iterable[Sequence[float]], budget: float,
                     storm_multiplier: float = DRAIN_MULTIPLIER["STORMY"]) -> bool:
    """True when a round trip from the hub, flown in clear weather, can turn for home through a storm from ANY point.

    If a storm starts at point p after L units of clear flying, the drone needs L*rate already spent plus
    storm_multiplier*|p|*rate to get home. Along a straight leg L grows linearly and |p| is convex, so
    L + k*|p| is largest at a leg's ends: checking every stop (and the full round trip) checks every point.
    """
    pos, flown = HUB, 0.0
    for s in stops:
        flown += dist(pos, s)
        pos = as_point(s)
        if (flown + storm_multiplier * dist(pos, HUB)) * rate > budget:
            return False
    return (flown + dist(pos, HUB)) * rate <= budget


def efficiency_ceiling(rate: float) -> float:
    """distance / battery for a drone flying only in clear weather: 1 / rate."""
    return 1.0 / rate
