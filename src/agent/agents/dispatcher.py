"""Tactical Dispatcher: runs each drone's trip as a small state machine and keeps that memory between ticks.

LOADING (one PICKUP per tick at the hub) -> FLYING to each stop -> DELIVER at the stop -> ... ->
RETURNING to the hub (round trip) or PARKED at the last stop (one-way) -> CHARGING -> free for a new trip.
Each tick it proposes one action per drone; MOVE actions only go out after the Safety Auditor approves them.

Safe mode adds a storm protocol for bad weather (anything we don't fly in):
- a drone at the hub stays there (no launches into bad weather);
- a drone in the air flies home now (STORM_RETURN), keeping its parcels; it recharges and resumes the trip
  once the weather clears. If its next stop holds a medical order it finishes that stop first, but only if the
  auditor confirms it can still get home through the storm afterwards (otherwise it goes straight home).
"""
from __future__ import annotations

from .. import world


class TacticalDispatcher:
    name = "dispatcher"

    def __init__(self):
        self.trips: dict[str, dict] = {}      # drone -> {mission, pick: [...], stops: [...], phase}
        self.parked: set[str] = set()
        self.completed_trips = 0
        self.storm_returns = 0

    def methods(self) -> dict:
        return {"dispatch.assign": self.assign, "dispatch.propose_actions": self.propose_actions,
                "dispatch.abort_to_hub": self.abort_to_hub, "dispatch.status": self.status}

    def abort_to_hub(self, drones: list[str]) -> dict:
        """Storm protocol: these drones head home now and resume their trips from the hub later."""
        for name in drones:
            if name in self.trips:
                self.trips[name]["aborted"] = True
                self.trips[name]["phase"] = "STORM_RETURN"
                self.storm_returns += 1
        return {"aborted": drones}

    def assign(self, mission: dict) -> dict:
        self.trips[mission["drone"]] = {"mission": mission, "pick": list(mission["order_ids"]),
                                        "stops": [world.as_point(s) for s in mission["stops"]], "phase": "LOADING"}
        return {"accepted": True, "drone": mission["drone"]}

    def busy(self) -> list[str]:
        return list(self.trips) + list(self.parked)

    def status(self) -> dict:
        return {"active": {d: t["phase"] for d, t in self.trips.items()}, "parked": sorted(self.parked)}

    def propose_actions(self, drones: dict, bad_weather: bool = False, storm_return: bool = False) -> dict:
        """Returns {"fixed": {drone: action}, "moves": [move requests for the auditor]}."""
        fixed, moves = {}, []
        storm = storm_return and bad_weather
        def home(name: str) -> dict:
            move = {"drone": name, "target": list(world.HUB), "remaining": [], "return_home": False}
            if storm:
                move["emergency"] = True
            return move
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
                    moves.append(home(name))
                continue
            if trip.get("aborted"):
                if not world.at_hub(pos):
                    trip["phase"] = "STORM_RETURN"
                    moves.append(dict(home(name), emergency=True))
                    continue
                if d["bat"] < 100:  # back at the hub: recharge fully before resuming the trip
                    trip["phase"] = "CHARGING"
                    fixed[name] = {"action": "CHARGE"}
                    continue
                trip["aborted"] = False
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
                if storm:
                    if world.at_hub(pos):  # no launches into bad weather
                        trip["phase"] = "WAITING_AT_HUB"
                        continue
                    medical = {world.as_point(m) for m in trip["mission"].get("medical_stops", [])}
                    if stop in medical:   # finish a medical stop first, if the auditor agrees it can still get home
                        trip["phase"] = "MEDICAL_FINISH"
                        moves.append({"drone": name, "target": list(stop), "remaining": [], "return_home": True,
                                      "emergency": True, "fallback_home": True})
                    else:
                        moves.append(dict(home(name), abort=True))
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
            moves.append(home(name))
        return {"fixed": fixed, "moves": moves}
