"""Safety Auditor: the energy watchdog. Nothing flies without its approval.

Two checks, both answered by the MCP server against the live world state:
1. audit.review  - a proposed trip: load fits, orders are still pending, battery covers the whole route
                   (and the way home, unless one-way) with a margin to spare.
2. audit.preflight - every MOVE of this tick: the weather right now is one we fly in, and the battery
                   still covers the drone's entire remaining route plus the margin.
Because a drone that isn't moved uses no battery, holding is always safe: a drone caught by a storm simply
waits in place until the weather clears. That is why the fleet can run with zero crashes.
"""
from __future__ import annotations


class SafetyAuditor:
    name = "auditor"

    def __init__(self, mcp, margin: float, fly_in: frozenset, multiplier: float, storm_reserve: bool = False):
        self.mcp = mcp
        self.storm_reserve = storm_reserve
        self.margin = margin
        self.fly_in = sorted(fly_in)
        self.multiplier = multiplier
        self.rejections = 0
        self.holds = 0

    def methods(self) -> dict:
        return {"audit.review": self.review, "audit.preflight": self.preflight}

    def review(self, mission: dict) -> dict:
        verdict = self.mcp.call("validate_mission", mission=mission, margin=self.margin, multiplier=self.multiplier,
                                storm_reserve=self.storm_reserve)
        if not verdict["approved"]:
            self.rejections += 1
        return verdict

    def preflight(self, moves: list[dict]) -> dict:
        if not moves:
            return {"approved": [], "held": []}
        results = self.mcp.call("validate_moves", moves=moves, margin=self.margin, fly_in=self.fly_in,
                                multiplier=self.multiplier)
        approved = [r["drone"] for r in results if r["approved"]]
        held = [{"drone": r["drone"], "reason": r["reason"]} for r in results if not r["approved"]]
        self.holds += len(held)
        return {"approved": approved, "held": held}
