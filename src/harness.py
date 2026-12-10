"""Headless mission runner for tests and evaluation.

Mirrors run_mission.py tick for tick (same order injection, same storm override from tick 100 to 150, same
stop condition) but without the 10 ms sleep and with the weather seed as a parameter, so we can check the
solution across many weather sequences. The engine itself is used unmodified.
"""
from __future__ import annotations

import contextlib
import io
import random
import sys
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_mission as R  # noqa: E402  (load_fleet / load_orders, unmodified)
from src.simulation.kovai_engine import KovaiSim  # noqa: E402

MAX_TICKS = 1000
STORM = (100, 150)


def run_headless(seed: int = 42, make_agent: Optional[Callable[[], object]] = None,
                 fleet_path: str = "data/fleet.csv", orders_path: str = "data/orders.csv",
                 quiet: bool = True, observer: Optional[Callable[[int, KovaiSim], None]] = None) -> dict:
    """Run one full mission and return its metrics. `make_agent` defaults to our KovaiAgent.

    `observer(t, sim)`, if given, is called after every tick with the engine (read-only use: analysis scripts).
    """
    if make_agent is None:
        from src.agent.my_agent import KovaiAgent
        make_agent = KovaiAgent
    random.seed(seed)
    fleet = R.load_fleet(str(ROOT / fleet_path))
    orders = R.load_orders(str(ROOT / orders_path))
    sim = KovaiSim(fleet_config=fleet)
    out = io.StringIO()
    with (contextlib.redirect_stdout(out) if quiet else contextlib.nullcontext()):
        agent = make_agent()
        ticks = MAX_TICKS
        for t in range(MAX_TICKS):
            for o in orders:
                if o["tick"] == t:
                    sim.inject_order(o["id"], o["text"], o["mass"], o["dest"])
            state = sim.get_state()
            actions = agent.decide(state)
            weather = "STORMY" if STORM[0] <= t <= STORM[1] else None
            state = sim.step(actions=actions, weather_override=weather)
            if observer is not None:
                observer(t, sim)
            if state["stats"]["deliveries"] == len(orders) and all(d["load"] == 0 for d in state["drones"].values()):
                ticks = t
                break
        if hasattr(agent, "close"):
            agent.close()
    final = sim.get_state()["stats"]
    crashed = [n for n, d in sim.drones.items() if d.status == "CRASHED"]
    by_tag: dict[str, list[int]] = {}
    for o in sim.orders:
        tag = o["text"].split("]")[0].lstrip("[") if o["text"].startswith("[") else "Standard"
        row = by_tag.setdefault(tag, [0, 0])
        row[1] += 1
        row[0] += o["status"] == "DELIVERED"
    parked = [n for n, d in sim.drones.items() if d.status != "CRASHED" and d.position != (0, 0)]
    return {
        "seed": seed,
        "orders": len(orders),
        "delivered": final["deliveries"],
        "crashed": len(crashed),
        "distance": final["distance_traveled"],
        "battery_used": final["battery_used"],
        "efficiency": round(final["distance_traveled"] / max(1, final["battery_used"]), 4),
        "ticks": ticks,
        "away_from_hub_at_end": len(parked),
        "by_tag": {k: {"delivered": v[0], "total": v[1]} for k, v in sorted(by_tag.items())},
        "agent": agent,
        "log": out.getvalue() if quiet else "",
    }
