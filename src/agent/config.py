"""Runtime settings, read from environment variables so run_mission.py stays untouched.

KOVAI_MODE       max_service (default) | all_home | safe
KOVAI_MCP        inproc (default) | stdio
KOVAI_FLY_IN     comma list of weathers drones may fly in (default: CLEAR)
KOVAI_MARGIN     battery % kept spare at the end of every plan (default: 0.5)
KOVAI_TRACE      path of the replay trace (JSONL); empty string disables it (default: runs/latest.jsonl)
KOVAI_QUIET      1 hides per-decision log lines
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    mode: str = "max_service"
    mcp_transport: str = "inproc"
    fly_in: frozenset = field(default_factory=lambda: frozenset({"CLEAR"}))
    margin: float = 0.5
    trace_path: str = "runs/latest.jsonl"
    quiet: bool = False

    @property
    def allow_one_way(self) -> bool:
        return self.mode == "max_service"

    @property
    def storm_return(self) -> bool:
        """safe mode: no drone is left in the air in bad weather. Drones at the hub wait there; drones in flight
        come home (a medical stop is finished first only when the drone can still get home after it), and every
        trip keeps a battery reserve big enough to fly home through a storm from any point on its route."""
        return self.mode == "safe"

    @staticmethod
    def from_env() -> "Settings":
        mode = os.environ.get("KOVAI_MODE", "max_service").strip().lower()
        if mode not in ("max_service", "all_home", "safe"):
            raise ValueError(f"KOVAI_MODE must be max_service, all_home or safe, got {mode!r}")
        transport = os.environ.get("KOVAI_MCP", "inproc").strip().lower()
        if transport not in ("inproc", "stdio"):
            raise ValueError(f"KOVAI_MCP must be inproc or stdio, got {transport!r}")
        fly_in = frozenset(w.strip().upper() for w in os.environ.get("KOVAI_FLY_IN", "CLEAR").split(",") if w.strip())
        unknown = fly_in - {"CLEAR", "WINDY", "STORMY"}
        if unknown or not fly_in:
            raise ValueError(f"KOVAI_FLY_IN has unknown weather: {sorted(unknown)}")
        return Settings(
            mode=mode,
            mcp_transport=transport,
            fly_in=fly_in,
            margin=float(os.environ.get("KOVAI_MARGIN", "0.5")),
            trace_path=os.environ.get("KOVAI_TRACE", "runs/latest.jsonl"),
            quiet=os.environ.get("KOVAI_QUIET", "0") == "1",
        )
