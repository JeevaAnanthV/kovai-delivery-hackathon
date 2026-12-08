"""Entry point the mission runner imports. KovaiAgent.decide(state) -> {drone: {"action", "params"}}.

The decisions are made by a team of four agents (src/agent/agents/) that talk over an A2A JSON-RPC bus
(src/agent/a2a.py) and ask an MCP server (src/agent/mcp_server.py) about the world and its physics.
See docs/ARCHITECTURE.md.
"""
from __future__ import annotations

import atexit

from .config import Settings
from .mission_control import MissionControl


class KovaiAgent:
    def __init__(self, settings: Settings | None = None):
        self.control = MissionControl(settings)
        s = self.control.settings
        self.name = f"Kovai Agent Team ({s.mode}, MCP {s.mcp_transport})"
        atexit.register(self.close)

    def decide(self, state: dict) -> dict:
        return self.control.tick(state)

    def close(self) -> None:
        self.control.close()
