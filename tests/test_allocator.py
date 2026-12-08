"""Resource Allocator: class matching, capacity, batching, budgets and the one-way rule."""
import pytest

from src.agent import world
from src.agent.agents.allocator import ResourceAllocator
from tests.conftest import ENERGY_MODEL, HEAVY, SPEEDSTER, STANDARD, drone


@pytest.fixture
def alloc():
    a = ResourceAllocator(margin=0.5, multiplier=1.0)
    a.load_energy_model(ENERGY_MODEL)
    return a


def order(i, mass, dest, priority=4):
    return {"id": i, "mass": mass, "destination": list(dest), "priority": priority}


def test_cheapest_rate(alloc):
    assert alloc.cheapest_rate(1.0) == 2.0
    assert alloc.cheapest_rate(3.0) == 3.0
    assert alloc.cheapest_rate(7.0) == 5.0
    assert alloc.cheapest_rate(12.0) is None


def test_speedster_takes_only_what_it_can_lift(alloc):
    q = [order(1, 3.0, (2, 0)), order(2, 1.0, (2, 1))]
    m = alloc.propose(drone("S", **SPEEDSTER), q, [], False)
    assert m["order_ids"] == [2]


def test_standard_prefers_its_own_class_then_falls_back(alloc):
    q = [order(1, 1.0, (2, 0)), order(2, 3.0, (2, 1))]
    m = alloc.propose(drone("M", **STANDARD), q, [], False)
    assert m["order_ids"][0] == 2                      # seeded from a medium order
    only_light = alloc.propose(drone("M", **STANDARD), [order(1, 1.0, (2, 0))], [], False)
    assert only_light["order_ids"] == [1]              # nothing of its own: takes the light one


def test_capacity_respected(alloc):
    q = [order(1, 1.5, (2, 0)), order(2, 1.0, (2, 0)), order(3, 0.5, (2, 0))]
    m = alloc.propose(drone("S", **SPEEDSTER), q, [], False)
    assert sum(o["mass"] for o in q if o["id"] in m["order_ids"]) <= 2.0
    assert set(m["order_ids"]) == {1, 3}


def test_batching_nearby_orders(alloc):
    q = [order(1, 0.5, (5, 0)), order(2, 0.5, (5, 1)), order(3, 0.5, (6, 1))]
    m = alloc.propose(drone("S", **SPEEDSTER), q, [], False)
    assert sorted(m["order_ids"]) == [1, 2, 3]
    assert len(m["stops"]) == 3 and m["return_home"] is True
    assert m["energy"] == pytest.approx(world.route_energy(2, (0, 0), m["stops"], True), abs=1e-3)
    assert m["energy"] <= 100 - 0.5


def test_priority_seeds_first(alloc):
    q = [order(1, 1.5, (1, 0), priority=4), order(2, 1.5, (8, 0), priority=0)]
    m = alloc.propose(drone("S", **SPEEDSTER), sorted(q, key=lambda o: o["priority"]), [], False)
    assert m["order_ids"] == [2]


def test_budget_respected_with_partial_battery(alloc):
    ok = alloc.propose(drone("S", bat=50.0, **SPEEDSTER), [order(1, 1, (12, 0))], [], False)
    assert ok and ok["energy"] == pytest.approx(48.0)
    assert alloc.propose(drone("S", bat=50.0, **SPEEDSTER), [order(1, 1, (13, 0))], [], False) is None


def test_no_one_way_unless_allowed(alloc):
    far = [order(1, 7.0, (15, 0))]                     # heavy, 30 units round trip = 150% battery
    assert alloc.propose(drone("H", **HEAVY), far, [], False) is None
    m = alloc.propose(drone("H", **HEAVY), far, [], True)
    assert m["return_home"] is False and m["energy"] == pytest.approx(75.0)
    assert "one-way" in m["reason"]


def test_round_trip_preferred_even_when_one_way_allowed(alloc):
    m = alloc.propose(drone("H", **HEAVY), [order(1, 7.0, (15, 0)), order(2, 7.0, (5, 0))], [], True)
    assert m["return_home"] is True and m["order_ids"] == [2]


def test_claimed_and_excluded_orders_skipped(alloc):
    q = [order(1, 1, (2, 0)), order(2, 1, (3, 0))]
    assert alloc.propose(drone("S", **SPEEDSTER), q, [1, 2], False) is None
    m = alloc.propose(drone("S", **SPEEDSTER), q, [], False, exclude_seeds=[1])
    assert m["order_ids"][0] == 2


def test_round_trippable(alloc):
    assert alloc.round_trippable(order(1, 1.0, (24, 0)))          # speedster: 48 units * 2 = 96
    assert not alloc.round_trippable(order(2, 7.0, (11, 0)))      # heavy: 22 units * 5 = 110
    assert not alloc.round_trippable(order(3, 20.0, (1, 0)))      # nobody can lift it
