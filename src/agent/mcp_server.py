"""KovaiDelivery MCP server: the agents' only window onto the world and its physics.

Built on the official MCP Python SDK (FastMCP). It holds the latest world state (pushed once per tick
with `sync_world`) and answers the questions agents ask: what's pending, what a route would cost, where
each drone's point of no return is, and whether a set of moves is safe to fly right now.

Run it on its own (stdio transport):  python -m src.agent.mcp_server
"""
from __future__ import annotations

from typing import Optional

from mcp.server.fastmcp import FastMCP

from . import world

mcp = FastMCP("kovai-logistics", log_level="WARNING")

_STATE: dict = {"time": -1, "weather": "CLEAR", "drones": {}, "pending_orders": [], "stats": {}}


@mcp.tool()
def sync_world(state: dict) -> dict:
    """Store the world state for this tick (called once per tick by mission control)."""
    _STATE.clear()
    _STATE.update(state)
    return {"tick": state.get("time"), "drones": len(state.get("drones", {})),
            "pending": len(state.get("pending_orders", []))}


@mcp.tool()
def world_state(fields: Optional[list[str]] = None) -> dict:
    """Return the current world state, or just the named top-level fields."""
    if not fields:
        return dict(_STATE)
    return {k: _STATE.get(k) for k in fields}


@mcp.tool()
def energy_model() -> dict:
    """The engine's physics constants: drain and speed multipliers per weather, charge rate, arrival tolerance,
    and each drone class (capacity, speed, discharge rate, clear-weather reach, efficiency ceiling)."""
    classes: dict[str, dict] = {}
    for d in _STATE.get("drones", {}).values():
        key = f"{d['capacity']:g}kg"
        c = classes.setdefault(key, {"capacity": d["capacity"], "speed": d["speed"], "discharge": d["discharge"], "count": 0})
        c["count"] += 1
    for c in classes.values():
        c["reach_round_trip"] = round(100 / c["discharge"] / 2, 2)
        c["reach_one_way"] = round(100 / c["discharge"], 2)
        c["efficiency_ceiling"] = round(world.efficiency_ceiling(c["discharge"]), 3)
    return {"drain_multiplier": world.DRAIN_MULTIPLIER, "speed_multiplier": world.SPEED_MULTIPLIER,
            "charge_per_tick": world.CHARGE_PER_TICK, "arrival_eps": world.ARRIVAL_EPS, "classes": classes}


@mcp.tool()
def estimate_route_energy(routes: list[dict]) -> list[dict]:
    """Batch estimate. Each route: {rate, stops: [[x,y],...], return_home: bool, start?: [x,y], multiplier?: float}.
    Returns [{length, energy}] in the same order (energy in battery %)."""
    out = []
    for r in routes:
        start = r.get("start", world.HUB)
        length = world.route_length(start, r["stops"], bool(r["return_home"]))
        out.append({"length": round(length, 4),
                    "energy": round(length * float(r["rate"]) * float(r.get("multiplier", 1.0)), 4)})
    return out


@mcp.tool()
def validate_mission(mission: dict, margin: float, multiplier: float = 1.0, storm_reserve: bool = False) -> dict:
    """Safety Auditor's check of a proposed trip: capacity, ownership of orders, and battery for the whole route
    (to the hub as well, unless the trip is one-way) with `margin` % spare. Uses the current world state."""
    d = _STATE.get("drones", {}).get(mission["drone"])
    if d is None:
        return {"approved": False, "reason": f"unknown drone {mission['drone']}"}
    if d["status"] == "CRASHED":
        return {"approved": False, "reason": "drone is crashed"}
    if not world.at_hub(d["pos"]):
        return {"approved": False, "reason": "missions start at the hub"}
    pending = {o["id"]: o for o in _STATE.get("pending_orders", [])}
    missing = [i for i in mission["order_ids"] if i not in pending]
    if missing:
        return {"approved": False, "reason": f"orders not pending: {missing}"}
    load = sum(pending[i]["mass"] for i in mission["order_ids"]) + d["load"]
    if load > d["capacity"] + 1e-9:
        return {"approved": False, "reason": f"load {load:g} kg over capacity {d['capacity']:g} kg"}
    dests = {world.as_point(pending[i]["destination"]) for i in mission["order_ids"]}
    if dests - {world.as_point(s) for s in mission["stops"]}:
        return {"approved": False, "reason": "a delivery point is missing from the route"}
    need = world.route_energy(d["discharge"], d["pos"], mission["stops"], bool(mission["return_home"]), multiplier)
    reserve = d["bat"] - need
    if reserve < margin:
        return {"approved": False, "reason": f"needs {need:.1f}% + {margin}% margin, has {d['bat']:.1f}%",
                "reserve_after": round(reserve, 2)}
    if storm_reserve:
        if not mission["return_home"]:
            return {"approved": False, "reason": "safe mode: every trip must end at the hub"}
        if not world.storm_reserve_ok(d["discharge"], mission["stops"], d["bat"] - margin):
            return {"approved": False, "reason": "safe mode: from some point on the route the drone could not fly home through a storm",
                    "reserve_after": round(reserve, 2)}
        return {"approved": True, "reserve_after": round(reserve, 2),
                "reason": f"needs {need:.1f}%, and can fly home through a storm from any point on the route"}
    return {"approved": True, "reason": f"needs {need:.1f}%, {reserve:.1f}% left at the end", "reserve_after": round(reserve, 2)}


@mcp.tool()
def point_of_no_return(drone_ids: Optional[list[str]] = None, multiplier: float = 1.0) -> dict:
    """For each drone: distance and battery needed to reach the hub from where it is, and how much it has spare."""
    out = {}
    for name, d in _STATE.get("drones", {}).items():
        if drone_ids and name not in drone_ids:
            continue
        home = world.dist(d["pos"], world.HUB)
        need = home * d["discharge"] * multiplier
        out[name] = {"distance_home": round(home, 3), "energy_home": round(need, 3), "spare": round(d["bat"] - need, 3)}
    return out


@mcp.tool()
def validate_moves(moves: list[dict], margin: float, fly_in: list[str], multiplier: float = 1.0) -> list[dict]:
    """Pre-flight check for this tick. Each move: {drone, target: [x,y], remaining: [[x,y],...], return_home, emergency?}.
    `remaining` is the rest of the drone's route after its current target. A move is approved only when the
    weather right now is one we fly in and the battery covers the whole remaining route plus `margin`.
    An `emergency` move (safe mode: heading home, or finishing a medical stop, in bad weather) may fly in any
    weather, but its whole remaining route is budgeted at the drain of the weather right now."""
    weather = _STATE.get("weather", "CLEAR")
    out = []
    for m in moves:
        d = _STATE.get("drones", {}).get(m["drone"])
        if d is None or d["status"] == "CRASHED":
            out.append({"drone": m["drone"], "approved": False, "reason": "unknown or crashed drone"})
            continue
        emergency = bool(m.get("emergency"))
        if weather not in fly_in and not emergency:
            out.append({"drone": m["drone"], "approved": False, "reason": f"hold: {weather}"})
            continue
        mult = max(multiplier, world.DRAIN_MULTIPLIER.get(weather, 1.0)) if emergency else multiplier
        stops = [m["target"], *m.get("remaining", [])]
        need = world.route_energy(d["discharge"], d["pos"], stops, bool(m["return_home"]), mult)
        spare = d["bat"] - need
        ok = spare >= margin
        out.append({"drone": m["drone"], "approved": ok, "spare": round(spare, 3),
                    "reason": "clear to fly" if ok else f"hold: route needs {need:.1f}%, has {d['bat']:.1f}%"})
    return out


@mcp.tool()
def fleet_capacity() -> dict:
    """Counts of drones by class and state: idle at hub, charging, flying, crashed."""
    out: dict[str, dict] = {}
    for d in _STATE.get("drones", {}).values():
        c = out.setdefault(f"{d['capacity']:g}kg", {"total": 0, "at_hub": 0, "flying": 0, "crashed": 0})
        c["total"] += 1
        if d["status"] == "CRASHED":
            c["crashed"] += 1
        elif world.at_hub(d["pos"]):
            c["at_hub"] += 1
        else:
            c["flying"] += 1
    return out


if __name__ == "__main__":
    mcp.run()  # stdio
