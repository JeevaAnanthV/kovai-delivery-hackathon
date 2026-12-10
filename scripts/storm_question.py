"""Answer the brief's core question with numbers from real runs.

The brief: "If a sudden STORMY weather front hits the city at Tick 100, which 30% of high-priority medical
deliveries can we still guarantee, and how must the remaining 70% of the fleet be re-routed to the Hub to avoid
a 0% battery crash?"

Part 1 reads the data: which medical orders a drone in this fleet can deliver on a round trip that could still
fly home through a storm from any point (the storm reserve, `world.storm_reserve_ok`). Those are the medical
orders that can be guaranteed whenever the storm hits.

Part 2 runs the official mission (seed 42) in each operating profile and records what the fleet is doing when the
storm arrives, what it does during it, the lowest battery any drone reaches, and which medical orders arrive.

Writes docs/results/storm.json and docs/results/STORM.md.   Usage: python scripts/storm_question.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import run_mission as R  # noqa: E402  (load_fleet / load_orders, unmodified)
from src.agent import world  # noqa: E402
from src.agent.config import Settings  # noqa: E402
from src.agent.my_agent import KovaiAgent  # noqa: E402
from src.harness import STORM, run_headless  # noqa: E402

OUT = ROOT / "docs" / "results"
SEED = 42
MODES = [("max_service", "most deliveries"), ("all_home", "every drone home"), ("safe", "safe mode")]


def drone_classes(fleet: list[dict]) -> list[dict]:
    seen = {}
    for d in fleet:
        seen.setdefault(d["type"], {"type": d["type"], "capacity": d["capacity"], "rate": d["discharge_rate"],
                                    "count": 0})["count"] += 1
    return sorted(seen.values(), key=lambda c: c["rate"])


def guaranteed_medical(orders: list[dict], classes: list[dict], margin: float) -> tuple[list[dict], list[dict]]:
    """Split the medical orders into storm-proof (cheapest class that can do it) and not."""
    ok, not_ok = [], []
    for o in orders:
        if not o["text"].startswith("[Medical]"):
            continue
        d = world.dist(world.HUB, o["dest"])
        row = {"id": o["id"], "mass": o["mass"], "distance": round(d, 2), "request_tick": o["tick"]}
        lifts = [c for c in classes if c["capacity"] >= o["mass"]]
        fit = next((c for c in lifts if world.storm_reserve_ok(c["rate"], [o["dest"]], 100.0 - margin)), None)
        if fit:
            ok.append(row | {"class": fit["type"]})
        else:
            best = min(lifts, key=lambda c: c["rate"]) if lifts else None
            reach = (100.0 - margin) / (3 * best["rate"]) if best else 0.0
            not_ok.append(row | {"class": best["type"] if best else None, "storm_proof_reach": round(reach, 1)})
    return ok, not_ok


class Watch:
    """Observer for run_headless: records the fleet around the storm."""

    def __init__(self, orders: list[dict]):
        self.medical = {o["id"] for o in orders if o["text"].startswith("[Medical]")}
        self.storm_hit = None          # first tick the engine's weather is STORMY at or after tick 100
        self.at_hit: dict = {}
        self.prev: dict = {}
        self.moved_in_storm: set = set()
        self.move_ticks_in_storm = 0
        self.storm_moves_outbound = 0   # moves in a storm that ended further from the hub than they started
        self.storm_ticks = 0
        self.min_battery = 100.0
        self.home_again_tick = None
        self.medical_when: dict[int, int] = {}

    def __call__(self, t: int, sim) -> None:
        for o in sim.orders:
            if o["status"] == "DELIVERED" and o["id"] in self.medical and o["id"] not in self.medical_when:
                self.medical_when[o["id"]] = t
        drones = sim.drones
        for d in drones.values():
            if d.status != "CRASHED":
                self.min_battery = min(self.min_battery, d.battery)
        # The weather the engine just set applies to the moves of the next tick. Record movement under a storm.
        if self.prev:
            stormy_now = self.prev["weather"] == "STORMY"
            if stormy_now:
                self.storm_ticks += 1
                for n, d in drones.items():
                    before, after = self.prev["pos"][n], world.as_point(d.position)
                    if after != before:
                        self.moved_in_storm.add(n)
                        self.move_ticks_in_storm += 1
                        if world.dist(after, world.HUB) > world.dist(before, world.HUB) + 1e-9:
                            self.storm_moves_outbound += 1
        if self.storm_hit is None and t >= STORM[0] and sim.weather == "STORMY":
            self.storm_hit = t
            away = [n for n, d in drones.items() if d.status != "CRASHED" and not world.at_hub(d.position)]
            self.at_hit = {
                "tick": t,
                "away_from_hub": len(away),
                "away_carrying_parcels": sum(1 for n in away if drones[n].current_load > 0),
                "away_carrying_medical": sum(
                    1 for n in away if any(o["status"] == "PICKED_UP" and o.get("drone") == n and o["id"] in self.medical
                                           for o in sim.orders)),
                "at_hub": sum(1 for d in drones.values() if world.at_hub(d.position)),
                "lowest_battery_away": round(min((drones[n].battery for n in away), default=100.0), 1),
                "away_names": away,
            }
        if self.storm_hit is not None and self.home_again_tick is None and self.at_hit["away_names"]:
            if all(world.at_hub(drones[n].position) for n in self.at_hit["away_names"]):
                self.home_again_tick = t
        self.prev = {"weather": sim.weather, "pos": {n: world.as_point(d.position) for n, d in drones.items()}}


def run_mode(mode: str, orders: list[dict]) -> dict:
    w = Watch(orders)
    r = run_headless(seed=SEED, make_agent=lambda: KovaiAgent(Settings(mode=mode, trace_path="", quiet=True)),
                     observer=w)
    hit = w.at_hit.get("tick", STORM[0])
    med = w.medical_when
    return {
        "mode": mode,
        "delivered": r["delivered"],
        "crashed": r["crashed"],
        "efficiency": r["efficiency"],
        "away_from_hub_at_end": r["away_from_hub_at_end"],
        "storm_reaches_fleet_tick": w.storm_hit,
        "at_storm": {k: v for k, v in w.at_hit.items() if k != "away_names"},
        "drones_that_moved_in_storm": len(w.moved_in_storm),
        "drone_moves_in_storm": w.move_ticks_in_storm,
        "storm_moves_away_from_hub": w.storm_moves_outbound,
        "storm_ticks": w.storm_ticks,
        "lowest_battery_any_drone": round(w.min_battery, 1),
        "all_away_drones_home_by_tick": w.home_again_tick,
        "medical_total": len(w.medical),
        "medical_delivered": len(med),
        "medical_delivered_before_storm": sum(1 for t in med.values() if t < hit),
        "medical_delivered_ids": sorted(med),
    }


def write_markdown(res: dict) -> None:
    ok, not_ok, modes = res["guaranteed"], res["not_guaranteed"], res["modes"]
    total = len(ok) + len(not_ok)
    far = sum(1 for o in not_ok if o["class"])
    safe = modes["safe"]
    match = sorted(o["id"] for o in ok) == safe["medical_delivered_ids"]
    L = ["# The storm question, answered",
         "",
         "Generated by `python scripts/storm_question.py` (seed 42, the seed `run_mission.py` uses). The engine and",
         "`run_mission.py` are unmodified.",
         "",
         "> If a sudden STORMY weather front hits the city at Tick 100, which 30% of high-priority medical deliveries",
         "> can we still guarantee, and how must the remaining 70% of the fleet be re-routed to the Hub to avoid a 0%",
         "> battery crash?",
         "",
         "## Which medical deliveries can be guaranteed",
         "",
         f"There are {total} medical orders. A delivery is guaranteed only if the drone that carries it could turn for",
         "home through a storm from any point of its trip and still land with charge to spare. For a single stop at",
         "distance d that means 3·d·rate ≤ 99.5 % (the derivation is in the README, *The storm reserve*).",
         "",
         f"**{len(ok)} of {total} medical orders ({100 * len(ok) / total:.0f}%) meet that bar with this fleet, not 30%.** "
         + (f"The other {len(not_ok)} are beyond the storm-proof reach of every drone class that can lift them."
          if far == len(not_ok) else
          f"Of the other {len(not_ok)}, {far} are beyond the storm-proof reach of every class that can lift them."),
         "The brief's 30% is not reachable with a guarantee on this fleet; promising it would mean flying drones that",
         "can't get home if the storm catches them on the far side. The fleet proposal in",
         "[WHATIF.md](WHATIF.md) shows the range that would close the gap.",
         "",
         "| Order | Mass (kg) | Distance from hub | Requested at tick | Drone class |",
         "|---:|---:|---:|---:|---|"]
    L += [f"| {o['id']} | {o['mass']} | {o['distance']} | {o['request_tick']} | {o['class']} |" for o in ok]
    L += ["",
          f"In safe mode the fleet delivers exactly these {len(ok)}: "
          + ("the delivered set and the guaranteed set are identical." if match else
             "**the delivered set differs from the guaranteed set** (see storm.json).")
          + (f" On this seed all {safe['medical_delivered_before_storm']} had already arrived before the storm, but"
             " the guarantee doesn't depend on that: each trip would get home whatever tick the storm arrived."
             if safe["medical_delivered_before_storm"] == len(ok) else ""),
          "",
          "## What the fleet does when the storm arrives",
          "",
          f"The storm override starts at tick {STORM[0]}; the engine applies weather after the tick's moves, so the first",
          f"moves flown in the storm are on tick {STORM[0] + 1}.",
          "",
          "| | most deliveries | every drone home | safe mode |",
          "|---|---:|---:|---:|"]

    def row(label, f):
        return f"| {label} | " + " | ".join(str(f(modes[m])) for m, _ in MODES) + " |"

    L += [row("Drones away from the hub when the storm hits", lambda m: m["at_storm"]["away_from_hub"]),
          row("... of them carrying parcels", lambda m: m["at_storm"]["away_carrying_parcels"]),
          row("... carrying a medical parcel", lambda m: m["at_storm"]["away_carrying_medical"]),
          row("Lowest battery among them at that moment (%)", lambda m: m["at_storm"]["lowest_battery_away"]),
          row("Drones that flew at all in stormy weather (whole mission)", lambda m: m["drones_that_moved_in_storm"]),
          row("... moves in a storm that took a drone further from the hub", lambda m: m["storm_moves_away_from_hub"]),
          row("Tick by which every one of those drones was back at the hub",
              lambda m: m["all_away_drones_home_by_tick"] if m["all_away_drones_home_by_tick"] is not None
              else "not all (some park at customers)"),
          row("Lowest battery any drone reached all mission (%)", lambda m: m["lowest_battery_any_drone"]),
          row("Crashed drones", lambda m: m["crashed"]),
          row("Stormy ticks in the mission (override plus random weather)", lambda m: m["storm_ticks"]),
          row("Medical delivered before the storm", lambda m: m["medical_delivered_before_storm"]),
          row("Medical delivered, whole mission", lambda m: f"{m['medical_delivered']} / {m['medical_total']}"),
          row("All orders delivered", lambda m: f"{m['delivered']} / 200"),
          "",
          "The lowest battery in the first two profiles is the planned end-of-route margin (0.5 % plus rounding): plans",
          "are exact because the engine's drain is exact. On real hardware I would raise `KOVAI_MARGIN`; safe mode's",
          "storm reserve already leaves far more.",
          "",
          "How the fleet is re-routed:",
          "",
          "- **Safe mode** is the direct answer to the brief. When the weather turns, every drone in the air turns for",
          "  the hub. A drone whose next stop is medical finishes that stop first only if the auditor confirms it can",
          "  still get home afterwards at storm drain. Drones at the hub stay there. Because every trip was planned with",
          "  the storm reserve, the flight home always fits, whatever point the storm catches it at.",
          "- **The other two profiles** don't fly in the storm at all: airborne drones hold position and finish their trip",
          "  when it clears. The engine charges nothing for a drone that doesn't move, so this is safe in the simulation",
          "  and delivers far more, but a real drone burns battery to hover, so I would not run it on real hardware",
          "  without an operator's sign-off.",
          ""]
    (OUT / "STORM.md").write_text("\n".join(L))


def main() -> None:
    fleet = R.load_fleet(str(ROOT / "data" / "fleet.csv"))
    orders = R.load_orders(str(ROOT / "data" / "orders.csv"))
    margin = Settings().margin
    classes = drone_classes(fleet)
    ok, not_ok = guaranteed_medical(orders, classes, margin)
    modes = {}
    for mode, label in MODES:
        modes[mode] = run_mode(mode, orders)
        m = modes[mode]
        print(f"{mode:12s} delivered {m['delivered']:3d}  crashed {m['crashed']}  medical {m['medical_delivered']}/"
              f"{m['medical_total']}  away at storm {m['at_storm'].get('away_from_hub')}  moved in storm "
              f"{m['drones_that_moved_in_storm']}  home by {m['all_away_drones_home_by_tick']}  "
              f"min battery {m['lowest_battery_any_drone']}", flush=True)
    res = {"seed": SEED, "storm": list(STORM), "margin": margin, "classes": classes,
           "guaranteed": ok, "not_guaranteed": not_ok, "modes": modes}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "storm.json").write_text(json.dumps(res, indent=1))
    write_markdown(res)
    print(f"guaranteed medical: {len(ok)} of {len(ok) + len(not_ok)}  ids {[o['id'] for o in ok]}")
    print(f"wrote {OUT / 'storm.json'} and STORM.md")


if __name__ == "__main__":
    main()
