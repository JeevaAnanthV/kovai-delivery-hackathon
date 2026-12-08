"""Tactical Dispatcher: runs each drone's trip as a small state machine and keeps that memory between ticks.

LOADING (one PICKUP per tick at the hub) -> FLYING to each stop -> DELIVER at the stop -> ... ->
RETURNING to the hub (round trip) or PARKED at the last stop (one-way) -> CHARGING -> free for a new trip.
Each tick it proposes one action per drone; MOVE actions only go out after the Safety Auditor approves them.
"""
from __future__ import annotations

from .. import world


class TacticalDispatcher:
    name = "dispatcher"

    def __init__(self):
        self.trips: dict[str, dict] = {}      # drone -> {mission, pick: [...], stops: [...], phase}
        self.parked: set[str] = set()
        self.completed_trips = 0

    def methods(self) -> dict:
        return {"dispatch.assign": self.assign, "dispatch.propose_actions": self.propose_actions,
                "dispatch.status": self.status}

    def assign(self, mission: dict) -> dict:
        self.trips[mission["drone"]] = {"mission": mission, "pick": list(mission["order_ids"]),
                                        "stops": [world.as_point(s) for s in mission["stops"]], "phase": "LOADING"}
        return {"accepted": True, "drone": mission["drone"]}

    def busy(self) -> list[str]:
        return list(self.trips) + list(self.parked)

    def status(self) -> dict:
        return {"active": {d: t["phase"] for d, t in self.trips.items()}, "parked": sorted(self.parked)}

    def propose_actions(self, drones: dict) -> dict:
        """Returns {"fixed": {drone: action}, "moves": [move requests for the auditor]}."""
        fixed, moves = {}, []
        for name, d in drones.items():
            if d["status"] == "CRASHED" or name in self.parked:
                continue
            trip = self.trips.get(name)
            pos = world.as_point(d["pos"])
            if trip is None:
                if world.at_hub(pos):
                    if d["bat"] < 100:
                        fixed[name] = {"action": "CHARGE"}
                else:  # not on a trip and away from the hub: fly home
                    moves.append({"drone": name, "target": list(world.HUB), "remaining": [], "return_home": False})
                continue
            if trip["pick"]:
                trip["phase"] = "LOADING"
                fixed[name] = {"action": "PICKUP", "order_id": trip["pick"].pop(0)}
                continue
            if trip["stops"]:
                stop = trip["stops"][0]
                if world.dist(pos, stop) < world.ARRIVAL_EPS:
                    trip["phase"] = "DELIVERING"
                    fixed[name] = {"action": "DELIVER"}
                    trip["stops"].pop(0)
                    continue
                trip["phase"] = "FLYING"
                moves.append({"drone": name, "target": list(stop), "remaining": [list(s) for s in trip["stops"][1:]],
                              "return_home": trip["mission"]["return_home"]})
                continue
            # every order on board is delivered
            if not trip["mission"]["return_home"]:
                self.completed_trips += 1
                self.parked.add(name)
                del self.trips[name]
                continue
            if world.at_hub(pos):
                self.completed_trips += 1
                del self.trips[name]
                if d["bat"] < 100:
                    fixed[name] = {"action": "CHARGE"}
                continue
            trip["phase"] = "RETURNING"
            moves.append({"drone": name, "target": list(world.HUB), "remaining": [], "return_home": False})
        return {"fixed": fixed, "moves": moves}
