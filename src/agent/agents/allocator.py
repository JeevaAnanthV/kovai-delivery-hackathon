"""Resource Allocator: builds one trip at a time for a drone waiting at the hub.

Rules it plans by:
- Match the cheapest drone class. Efficiency is 1 / discharge rate, so an order goes to the class with the
  lowest rate that can lift it (Speedster <= 2 kg, Standard <= 5 kg, Heavy above). Other classes take it
  only when they have nothing of their own to carry.
- Batch. Starting from the highest-priority order the drone can reach, add nearby orders while the load fits
  and the whole route (cheapest insertion order) stays inside the battery budget.
- Round trips first. A one-way trip (deliver, then park at the customer with charge left) is allowed only
  in max_service mode, only once no unclaimed order can still be done as a round trip, and it is that
  drone's last trip.
Physics constants come from the MCP server's energy_model; the Safety Auditor re-checks every proposal there.
"""
from __future__ import annotations

from typing import Optional

from .. import world
from ..models import Mission


class ResourceAllocator:
    name = "allocator"

    def __init__(self, margin: float, multiplier: float, storm_reserve: bool = False):
        self.margin = margin
        self.storm_reserve = storm_reserve    # safe mode: every point of the route must be able to fly home in a storm
        self.multiplier = multiplier          # worst drain multiplier among the weathers we fly in
        self.classes: list[dict] = []         # from MCP energy_model

    def methods(self) -> dict:
        return {"allocation.propose": self.propose}

    def load_energy_model(self, model: dict) -> None:
        self.classes = sorted(model["classes"].values(), key=lambda c: c["discharge"])

    def cheapest_rate(self, mass: float) -> Optional[float]:
        rates = [c["discharge"] for c in self.classes if c["capacity"] >= mass]
        return min(rates) if rates else None

    def round_trippable(self, order: dict) -> bool:
        rate = self.cheapest_rate(order["mass"])
        if rate is None:
            return False
        return self._feasible(rate, [world.as_point(order["destination"])], True, 100 - self.margin)

    def propose(self, drone: dict, queue: list[dict], claimed: list[int], allow_one_way: bool,
                exclude_seeds: Optional[list[int]] = None) -> Optional[dict]:
        claimed_set, excluded = set(claimed), set(exclude_seeds or [])
        cap, rate = drone["capacity"], drone["discharge"]
        budget = drone["bat"] - self.margin
        cands = [o for o in queue if o["id"] not in claimed_set and o["mass"] <= cap]
        mine = [o for o in cands if self.cheapest_rate(o["mass"]) == rate] or cands
        for return_home in ([True, False] if allow_one_way else [True]):
            for seed in mine:
                if seed["id"] in excluded:
                    continue
                stops = [world.as_point(seed["destination"])]
                if not self._feasible(rate, stops, return_home, budget):
                    continue
                ids, load = [seed["id"]], seed["mass"]
                for o in sorted(cands, key=lambda o: world.dist(o["destination"], seed["destination"])):
                    if o["id"] in ids or load + o["mass"] > cap:
                        continue
                    best = None
                    p = world.as_point(o["destination"])
                    for i in range(len(stops) + 1):
                        trial = stops[:i] + [p] + stops[i:]
                        e = self._energy(rate, trial, return_home)
                        if self._feasible(rate, trial, return_home, budget) and (best is None or e < best[0]):
                            best = (e, trial)
                    if best:
                        stops, load = best[1], load + o["mass"]
                        ids.append(o["id"])
                length = world.route_length(world.HUB, stops, return_home)
                medical = {world.as_point(o["destination"]) for o in cands if o["id"] in ids and o["priority"] == 0}
                return Mission(medical_stops=[s for s in stops if s in medical],drone=drone["name"], order_ids=ids, stops=stops, return_home=return_home,
                               route_length=round(length, 3), energy=round(length * rate * self.multiplier, 3),
                               battery_at_start=drone["bat"],
                               reason=(f"{len(ids)} order(s), {load:g}/{cap:g} kg, "
                                       + ("round trip" if return_home else "one-way, then parks"))).model_dump(mode="json")
        return None

    def _feasible(self, rate: float, stops: list, return_home: bool, budget: float) -> bool:
        if self.storm_reserve:
            return return_home and world.storm_reserve_ok(rate, stops, budget)
        return self._energy(rate, stops, return_home) <= budget

    def _energy(self, rate: float, stops: list, return_home: bool) -> float:
        return world.route_energy(rate, world.HUB, stops, return_home, self.multiplier)
