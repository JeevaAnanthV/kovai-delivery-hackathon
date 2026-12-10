"""The storm-question analysis (scripts/storm_question.py) agrees with what safe mode actually does."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def sq():
    spec = importlib.util.spec_from_file_location("storm_question", ROOT / "scripts" / "storm_question.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def data(sq):
    import run_mission as R
    fleet = R.load_fleet(str(ROOT / "data" / "fleet.csv"))
    orders = R.load_orders(str(ROOT / "data" / "orders.csv"))
    return fleet, orders


def test_guaranteed_medical_are_storm_proof(sq, data):
    fleet, orders = data
    ok, not_ok = sq.guaranteed_medical(orders, sq.drone_classes(fleet), 0.5)
    assert len(ok) + len(not_ok) == sum(o["text"].startswith("[Medical]") for o in orders)
    for o in ok:   # single stop: the worst point is the stop itself, 3 * d * rate <= 99.5
        rate = {"Speedster": 2, "Standard": 3, "Heavy": 5}[o["class"]]
        assert 3 * o["distance"] * rate <= 99.5 + 0.05


def test_safe_mode_delivers_exactly_the_guaranteed_medical_and_flies_home_in_storms(sq, data):
    fleet, orders = data
    ok, _ = sq.guaranteed_medical(orders, sq.drone_classes(fleet), 0.5)
    m = sq.run_mode("safe", orders)
    assert m["crashed"] == 0
    assert m["medical_delivered_ids"] == sorted(o["id"] for o in ok)
    assert m["storm_moves_away_from_hub"] == 0          # in a storm, drones only ever fly towards the hub
    assert m["all_away_drones_home_by_tick"] is not None
