"""The agent must never touch Python's shared random generator: the engine draws the weather from it."""
import random

import run_mission as R

from src.agent.config import Settings
from src.agent.my_agent import KovaiAgent
from src.simulation.kovai_engine import KovaiSim
from tests.conftest import FLEET, ORDERS


def test_agent_does_not_consume_global_random_state():
    random.seed(1234)
    before = random.getstate()
    agent = KovaiAgent(Settings(trace_path="", quiet=True))
    sim = KovaiSim(fleet_config=R.load_fleet(str(FLEET)))
    orders = R.load_orders(str(ORDERS))
    try:
        for t in range(40):
            for o in orders:
                if o["tick"] == t:
                    sim.inject_order(o["id"], o["text"], o["mass"], o["dest"])
            actions = agent.decide(sim.get_state())
            sim.step(actions=actions, weather_override="CLEAR")   # override: the engine itself draws nothing
        assert sim.get_state()["stats"]["deliveries"] > 0
    finally:
        agent.close()
    assert random.getstate() == before


def test_same_seed_same_result():
    from src.harness import run_headless
    a, b = run_headless(5), run_headless(5)
    keys = ("delivered", "crashed", "distance", "battery_used", "away_from_hub_at_end")
    assert {k: a[k] for k in keys} == {k: b[k] for k in keys}
