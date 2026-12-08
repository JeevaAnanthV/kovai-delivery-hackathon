"""Physics helpers and the JSON tuple trap."""
import json
import math

import pytest

from src.agent import world
from src.agent.models import Action
from src.simulation.kovai_engine import KovaiSim


def one_drone_sim():
    return KovaiSim(fleet_config=[{"name": "A", "capacity": 2, "speed": 3, "discharge_rate": 2}])


def test_as_point_turns_lists_into_float_tuples():
    p = world.as_point([0, 0])
    assert p == (0.0, 0.0) and isinstance(p, tuple)
    assert world.at_hub([0, 0]) and world.at_hub((0.0, 0.0))
    assert not world.at_hub([0.0, 0.05])


def test_json_round_trip_breaks_charging_in_the_real_engine():
    """A hub target that went through JSON comes back as [0, 0]; the engine then never sees the drone at the hub."""
    sim = one_drone_sim()
    sim.process_action("A", "MOVE", {"target": (3, 0)})
    target = json.loads(json.dumps({"target": (0, 0)}))["target"]
    assert isinstance(target, list)
    sim.process_action("A", "MOVE", {"target": target})
    drone = sim.drones["A"]
    assert drone.position == [0, 0]          # a list, not the tuple (0, 0)
    assert drone.charge() is False           # the engine refuses to charge it, forever


def test_as_point_target_keeps_charging_working():
    sim = one_drone_sim()
    sim.process_action("A", "MOVE", {"target": (3, 0)})
    target = world.as_point(json.loads(json.dumps([0, 0])))
    sim.process_action("A", "MOVE", {"target": target})
    drone = sim.drones["A"]
    assert drone.position == (0, 0)
    assert drone.charge() is True


@pytest.mark.parametrize("target", [[0, 0], (1, 2), [3.5, -4]])
def test_action_to_engine_always_sends_tuples(target):
    out = Action(drone="A", action="MOVE", target=target).to_engine()
    assert out["action"] == "MOVE"
    assert isinstance(out["params"]["target"], tuple)
    assert out["params"]["target"] == (float(target[0]), float(target[1]))


def test_action_to_engine_other_actions():
    assert Action(drone="A", action="PICKUP", order_id=7).to_engine() == {"action": "PICKUP", "params": {"order_id": 7}}
    assert Action(drone="A", action="DELIVER").to_engine() == {"action": "DELIVER", "params": {}}
    assert Action(drone="A", action="CHARGE").to_engine() == {"action": "CHARGE", "params": {}}


def test_route_length_and_energy():
    assert world.route_length((0, 0), [(3, 4)], True) == pytest.approx(10.0)
    assert world.route_length((0, 0), [(3, 4)], False) == pytest.approx(5.0)
    assert world.route_length((0, 0), [(3, 0), (3, 4)], True) == pytest.approx(3 + 4 + 5)
    assert world.route_energy(2, (0, 0), [(3, 4)], True) == pytest.approx(20.0)
    assert world.route_energy(2, (0, 0), [(3, 4)], True, multiplier=1.5) == pytest.approx(30.0)


def test_energy_model_matches_engine_drain():
    """Our formula equals what the engine actually drains, for every weather."""
    for weather, mult in world.DRAIN_MULTIPLIER.items():
        sim = one_drone_sim()
        sim.weather = weather
        sim.process_action("A", "MOVE", {"target": (1, 0)})
        assert 100 - sim.drones["A"].battery == pytest.approx(world.route_energy(2, (0, 0), [(1, 0)], False, mult))


def test_load_does_not_change_drain():
    light, heavy = one_drone_sim(), one_drone_sim()
    heavy.drones["A"].current_load = 2
    for sim in (light, heavy):
        sim.process_action("A", "MOVE", {"target": (1, 0)})
    assert light.drones["A"].battery == heavy.drones["A"].battery


def test_efficiency_ceiling():
    assert world.efficiency_ceiling(2) == pytest.approx(0.5)
    assert world.efficiency_ceiling(5) == pytest.approx(0.2)
    assert world.dist((0, 0), (3, 4)) == pytest.approx(5.0) == math.hypot(3, 4)
