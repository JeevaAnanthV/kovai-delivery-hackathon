"""Shared fixtures: repo root on sys.path, quiet runs, no trace files written by tests."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FLEET = ROOT / "data" / "fleet.csv"
ORDERS = ROOT / "data" / "orders.csv"


@pytest.fixture(autouse=True)
def quiet_env(monkeypatch):
    monkeypatch.setenv("KOVAI_QUIET", "1")
    monkeypatch.setenv("KOVAI_TRACE", "")
    for var in ("KOVAI_MODE", "KOVAI_MCP", "KOVAI_FLY_IN", "KOVAI_MARGIN"):
        monkeypatch.delenv(var, raising=False)


ENERGY_MODEL = {
    "classes": {
        "2kg": {"capacity": 2.0, "speed": 3.0, "discharge": 2.0},
        "5kg": {"capacity": 5.0, "speed": 2.0, "discharge": 3.0},
        "10kg": {"capacity": 10.0, "speed": 1.0, "discharge": 5.0},
    }
}


def drone(name="D", pos=(0.0, 0.0), bat=100.0, load=0.0, capacity=2.0, status="IDLE", speed=3.0, discharge=2.0):
    return {"name": name, "pos": list(pos), "bat": bat, "load": load, "capacity": capacity,
            "status": status, "speed": speed, "discharge": discharge}


SPEEDSTER = dict(capacity=2.0, speed=3.0, discharge=2.0)
STANDARD = dict(capacity=5.0, speed=2.0, discharge=3.0)
HEAVY = dict(capacity=10.0, speed=1.0, discharge=5.0)
