"""End-to-end runs of the full city mission through the unmodified engine."""
import subprocess
import types

import pytest

from src.harness import run_headless
from tests.conftest import ROOT

EVERY_METHOD = {"orders.ingest", "orders.queue", "allocation.propose", "audit.review", "dispatch.assign",
                "dispatch.propose_actions", "audit.preflight"}


@pytest.fixture(scope="module")
def max_service():
    import os
    os.environ.update(KOVAI_QUIET="1", KOVAI_TRACE="")
    return run_headless(42)


def test_max_service_seed_42(max_service):
    r = max_service
    assert r["crashed"] == 0
    assert r["delivered"] >= 140
    assert 0.26 < r["efficiency"] <= 0.5          # above the baseline, never above the physical ceiling
    assert r["by_tag"]["Medical"]["delivered"] >= 35


def test_agents_really_talk(max_service):
    control = max_service["agent"].control
    assert EVERY_METHOD <= set(control.bus.counts)
    assert control.mcp.calls > 1000                 # at least sync + preflight every tick
    assert control.auditor.holds > 0                # the storm forced holds


def test_all_home_mode(monkeypatch):
    monkeypatch.setenv("KOVAI_MODE", "all_home")
    r = run_headless(42)
    assert r["crashed"] == 0
    assert r["away_from_hub_at_end"] == 0
    assert r["delivered"] >= 70


def test_flying_in_wind_stays_safe(monkeypatch):
    monkeypatch.setenv("KOVAI_FLY_IN", "CLEAR,WINDY")
    r = run_headless(42)
    assert r["crashed"] == 0


def test_harness_reproduces_the_shipped_baseline():
    """The harness mirrors run_mission.py: the original starter agent scores what the README run shows."""
    src = subprocess.run(["git", "show", "8c0859c:src/agent/my_agent.py"], cwd=ROOT,
                         capture_output=True, check=True, text=True).stdout
    mod = types.ModuleType("baseline_agent")
    exec(compile(src, "baseline_agent", "exec"), mod.__dict__)
    r = run_headless(42, make_agent=mod.KovaiAgent)
    assert (r["delivered"], r["crashed"]) == (84, 16)
