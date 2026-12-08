"""Safe mode: storm-proof trip planning and the storm-return protocol."""
import itertools
import math

import pytest

from src.agent import world
from src.agent.agents.dispatcher import TacticalDispatcher
from src.agent.config import Settings
from src.agent.mcp_client import MCPClient
from src.harness import run_headless
from tests.conftest import SPEEDSTER, drone

BUDGET = 99.5


# ---------------------------------------------------------------- world.storm_reserve_ok
def test_storm_reserve_single_stop_boundary():
    # Speedster (2%/unit): plain round trip reaches 24.9 units, storm-proof only 16.6 (3*d*rate <= budget).
    assert world.storm_reserve_ok(2.0, [(16.0, 0.0)], BUDGET)
    assert not world.storm_reserve_ok(2.0, [(17.0, 0.0)], BUDGET)
    assert world.route_energy(2.0, world.HUB, [(17.0, 0.0)], True) <= BUDGET   # a plain round trip would allow it


def test_storm_reserve_checks_every_stop_not_just_the_total():
    # Out to (10,0), across to (10,6): total 10+6+11.66=27.66 units -> 55.3% fine in clear weather,
    # but at (10,6) the drone has flown 16 and is 11.66 from home: (16 + 2*11.66)*2 = 78.6 (ok at budget 99.5,
    # rejected at budget 70).
    stops = [(10.0, 0.0), (10.0, 6.0)]
    assert world.storm_reserve_ok(2.0, stops, BUDGET)
    assert world.route_energy(2.0, world.HUB, stops, True) <= 70
    assert not world.storm_reserve_ok(2.0, stops, 70)


def _points_along(stops, n=25):
    """Yield (flown_so_far, point) along hub -> stops -> hub."""
    path = [world.HUB, *stops, world.HUB]
    flown = 0.0
    for a, b in zip(path, path[1:]):
        seg = world.dist(a, b)
        for i in range(n + 1):
            f = i / n
            yield flown + seg * f, (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        flown += seg


@pytest.mark.parametrize("rate", [2.0, 3.0, 5.0])
def test_storm_reserve_holds_at_every_point_of_an_approved_route(rate):
    """Spot-check the convexity argument: if the stop check passes, every sampled point on every leg
    (return leg included) can still fly home at x2 drain."""
    pts = [(x, y) for x, y in itertools.product(range(-12, 13, 4), repeat=2) if (x, y) != (0, 0)]
    checked = 0
    for a, b in itertools.combinations(pts, 2):
        stops = [(float(a[0]), float(a[1])), (float(b[0]), float(b[1]))]
        if not world.storm_reserve_ok(rate, stops, BUDGET):
            continue
        checked += 1
        for flown, p in _points_along(stops):
            assert (flown + 2.0 * math.hypot(*p)) * rate <= BUDGET + 1e-9
    assert checked > 10


# ---------------------------------------------------------------- MCP tools
def _d(pos=(0, 0), bat=100.0, capacity=2.0, discharge=2.0, speed=3.0, status="IDLE"):
    return {"pos": list(pos), "bat": bat, "load": 0.0, "capacity": capacity, "status": status,
            "speed": speed, "discharge": discharge}


def _state(weather="CLEAR"):
    return {
        "time": 120, "weather": weather,
        "drones": {"S": _d(), "S_away": _d(pos=(3, 4), bat=50.0), "S_weak": _d(pos=(3, 4), bat=15.0)},
        "pending_orders": [
            {"id": 1, "text": "[Medical] near", "mass": 1.0, "destination": [10, 0], "status": "PENDING"},
            {"id": 2, "text": "[Standard] mid", "mass": 1.0, "destination": [20, 0], "status": "PENDING"},
        ],
        "stats": {},
    }


@pytest.fixture(scope="module")
def mcp():
    client = MCPClient("inproc")
    yield client
    client.close()


def _mission(ids, stops, home=True):
    return {"drone": "S", "order_ids": ids, "stops": stops, "return_home": home}


def test_validate_mission_storm_reserve(mcp):
    mcp.call("sync_world", state=_state())
    ok = mcp.call("validate_mission", mission=_mission([1], [[10, 0]]), margin=0.5, storm_reserve=True)
    assert ok["approved"] and "through a storm" in ok["reason"]
    # (20,0): fine as a plain round trip (80%), but not storm-proof ((20 + 40) * 2 = 120%)
    plain = mcp.call("validate_mission", mission=_mission([2], [[20, 0]]), margin=0.5)
    assert plain["approved"]
    safe = mcp.call("validate_mission", mission=_mission([2], [[20, 0]]), margin=0.5, storm_reserve=True)
    assert not safe["approved"] and "could not fly home through a storm" in safe["reason"]
    one_way = mcp.call("validate_mission", mission=_mission([1], [[10, 0]], home=False), margin=0.5, storm_reserve=True)
    assert not one_way["approved"] and "must end at the hub" in one_way["reason"]


def test_validate_moves_emergency_in_storm(mcp):
    mcp.call("sync_world", state=_state("STORMY"))
    home = {"target": [0, 0], "remaining": [], "return_home": False}
    out = mcp.call("validate_moves", moves=[
        dict(home, drone="S_away"),                       # ordinary move: held in a storm
        dict(home, drone="S_away", emergency=True),       # flying home: allowed, budgeted at x2
        dict(home, drone="S_weak", emergency=True),       # 5 units home x 2%/unit x 2 = 20% > 15%: held
    ], margin=0.5, fly_in=["CLEAR"])
    assert out[0] == {"drone": "S_away", "approved": False, "reason": "hold: STORMY"}
    assert out[1]["approved"] and out[1]["spare"] == pytest.approx(50 - 5 * 2 * 2)
    assert not out[2]["approved"] and "needs 20.0%" in out[2]["reason"]


def test_validate_moves_emergency_uses_wind_multiplier(mcp):
    mcp.call("sync_world", state=_state("WINDY"))
    out = mcp.call("validate_moves", moves=[{"drone": "S_away", "target": [0, 0], "remaining": [],
                                             "return_home": False, "emergency": True}], margin=0.5, fly_in=["CLEAR"])
    assert out[0]["approved"] and out[0]["spare"] == pytest.approx(50 - 5 * 2 * 1.5)


# ---------------------------------------------------------------- dispatcher storm protocol
def _view(pos=(0, 0), bat=100.0):
    d = drone("A", pos=pos, bat=bat, **SPEEDSTER)
    d.pop("name")
    return {"A": d}


def _loaded(medical=False):
    disp = TacticalDispatcher()
    mission = {"drone": "A", "order_ids": [1], "stops": [[3, 0], [3, 4]], "return_home": True,
               "medical_stops": [[3, 0]] if medical else []}
    disp.assign(mission)
    disp.propose_actions(_view())                      # PICKUP
    return disp


STORM = dict(bad_weather=True, storm_return=True)


def test_drone_at_hub_waits_in_bad_weather():
    disp = _loaded()
    assert disp.propose_actions(_view(), **STORM) == {"fixed": {}, "moves": []}
    assert disp.status()["active"]["A"] == "WAITING_AT_HUB"
    out = disp.propose_actions(_view())                 # weather clears: launch
    assert out["moves"][0]["target"] == [3.0, 0.0]


def test_airborne_drone_turns_home_in_storm():
    disp = _loaded()
    out = disp.propose_actions(_view(pos=(1, 0), bat=96), **STORM)
    assert out["moves"] == [{"drone": "A", "target": [0.0, 0.0], "remaining": [], "return_home": False,
                             "emergency": True, "abort": True}]


def test_medical_stop_is_finished_first_with_fallback():
    disp = _loaded(medical=True)
    out = disp.propose_actions(_view(pos=(1, 0), bat=96), **STORM)
    assert out["moves"] == [{"drone": "A", "target": [3.0, 0.0], "remaining": [], "return_home": True,
                             "emergency": True, "fallback_home": True}]
    assert disp.status()["active"]["A"] == "MEDICAL_FINISH"


def test_aborted_trip_goes_home_charges_full_then_resumes():
    disp = _loaded()
    disp.propose_actions(_view(pos=(1, 0), bat=96), **STORM)
    assert disp.abort_to_hub(["A"]) == {"aborted": ["A"]}
    assert disp.storm_returns == 1
    # still away: keeps heading home even once the weather clears
    out = disp.propose_actions(_view(pos=(0.5, 0), bat=94))
    assert out["moves"][0]["target"] == [0.0, 0.0] and out["moves"][0]["emergency"] is True
    assert disp.status()["active"]["A"] == "STORM_RETURN"
    # home: charge to 100 before resuming
    assert disp.propose_actions(_view(bat=93))["fixed"] == {"A": {"action": "CHARGE"}}
    assert disp.status()["active"]["A"] == "CHARGING"
    out = disp.propose_actions(_view(bat=100))
    assert out["moves"][0]["target"] == [3.0, 0.0] and "emergency" not in out["moves"][0]


def test_hold_policy_unchanged_in_bad_weather():
    disp = _loaded()
    out = disp.propose_actions(_view(pos=(1, 0), bat=96), bad_weather=True, storm_return=False)
    assert out["moves"] == [{"drone": "A", "target": [3.0, 0.0], "remaining": [[3.0, 4.0]], "return_home": True}]


# ---------------------------------------------------------------- settings + full mission
def test_safe_mode_settings(monkeypatch):
    monkeypatch.setenv("KOVAI_MODE", "safe")
    s = Settings.from_env()
    assert s.storm_return and not s.allow_one_way
    monkeypatch.setenv("KOVAI_MODE", "all_home")
    assert not Settings.from_env().storm_return


def test_full_mission_safe_mode(monkeypatch):
    monkeypatch.setenv("KOVAI_MODE", "safe")
    r = run_headless(42)
    control = r["agent"].control
    assert r["crashed"] == 0
    assert r["away_from_hub_at_end"] == 0
    assert r["delivered"] >= 34
    assert control.dispatcher.storm_returns > 0
    assert not control.dispatcher.parked
