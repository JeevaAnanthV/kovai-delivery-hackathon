"""Tactical Dispatcher: one drone's trip, tick by tick."""
from src.agent.agents.dispatcher import TacticalDispatcher
from tests.conftest import SPEEDSTER, drone


def view(pos=(0, 0), bat=100.0, status="IDLE"):
    d = drone("A", pos=pos, bat=bat, status=status, **SPEEDSTER)
    d.pop("name")
    return {"A": d}


def round_trip():
    return {"drone": "A", "order_ids": [1, 2], "stops": [[3, 0], [3, 4]], "return_home": True}


def test_round_trip_lifecycle():
    disp = TacticalDispatcher()
    assert disp.assign(round_trip()) == {"accepted": True, "drone": "A"}
    assert disp.status()["active"] == {"A": "LOADING"}

    assert disp.propose_actions(view())["fixed"] == {"A": {"action": "PICKUP", "order_id": 1}}
    assert disp.propose_actions(view())["fixed"] == {"A": {"action": "PICKUP", "order_id": 2}}

    out = disp.propose_actions(view())
    assert out["fixed"] == {}
    assert out["moves"] == [{"drone": "A", "target": [3.0, 0.0], "remaining": [[3.0, 4.0]], "return_home": True}]
    assert disp.status()["active"]["A"] == "FLYING"

    assert disp.propose_actions(view(pos=(3, 0), bat=94))["fixed"] == {"A": {"action": "DELIVER"}}
    out = disp.propose_actions(view(pos=(3, 0), bat=94))
    assert out["moves"][0]["target"] == [3.0, 4.0] and out["moves"][0]["remaining"] == []

    assert disp.propose_actions(view(pos=(3, 4), bat=86))["fixed"] == {"A": {"action": "DELIVER"}}
    out = disp.propose_actions(view(pos=(3, 4), bat=86))
    assert out["moves"] == [{"drone": "A", "target": [0.0, 0.0], "remaining": [], "return_home": False}]
    assert disp.status()["active"]["A"] == "RETURNING"

    out = disp.propose_actions(view(pos=(0, 0), bat=76))
    assert out["fixed"] == {"A": {"action": "CHARGE"}}
    assert disp.status()["active"] == {} and disp.completed_trips == 1
    assert disp.propose_actions(view(bat=86))["fixed"] == {"A": {"action": "CHARGE"}}
    assert disp.propose_actions(view(bat=100)) == {"fixed": {}, "moves": []}


def test_one_way_trip_parks():
    disp = TacticalDispatcher()
    disp.assign({"drone": "A", "order_ids": [7], "stops": [[20, 0]], "return_home": False})
    disp.propose_actions(view())                                       # PICKUP
    assert disp.propose_actions(view())["moves"][0]["return_home"] is False
    assert disp.propose_actions(view(pos=(20, 0), bat=60))["fixed"] == {"A": {"action": "DELIVER"}}
    assert disp.propose_actions(view(pos=(20, 0), bat=60)) == {"fixed": {}, "moves": []}
    assert disp.status()["parked"] == ["A"] and disp.completed_trips == 1
    assert "A" in disp.busy()
    assert disp.propose_actions(view(pos=(20, 0), bat=60)) == {"fixed": {}, "moves": []}


def test_crashed_drone_gets_nothing_and_stray_drone_flies_home():
    disp = TacticalDispatcher()
    assert disp.propose_actions(view(pos=(2, 2), bat=0, status="CRASHED")) == {"fixed": {}, "moves": []}
    out = disp.propose_actions(view(pos=(2, 2), bat=50))
    assert out["moves"] == [{"drone": "A", "target": [0.0, 0.0], "remaining": [], "return_home": False}]
