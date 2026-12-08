"""MCP server tools, through a real MCP client session."""
import pytest

from src.agent.mcp_client import MCPClient

TOOLS = {"sync_world", "world_state", "energy_model", "estimate_route_energy", "validate_mission",
         "point_of_no_return", "validate_moves", "fleet_capacity"}


def d(pos=(0, 0), bat=100.0, capacity=2.0, discharge=2.0, speed=3.0, status="IDLE", load=0.0):
    return {"pos": list(pos), "bat": bat, "load": load, "capacity": capacity, "status": status,
            "speed": speed, "discharge": discharge}


def state(weather="CLEAR", **extra):
    s = {
        "time": 5, "weather": weather,
        "drones": {
            "S": d(),
            "S_low": d(bat=10.0),
            "S_away": d(pos=(3, 4), bat=50.0),
            "H": d(capacity=10.0, discharge=5.0, speed=1.0),
            "X": d(status="CRASHED"),
        },
        "pending_orders": [
            {"id": 1, "text": "[Medical] a", "mass": 1.5, "destination": [3, 4], "status": "PENDING"},
            {"id": 2, "text": "[Standard] b", "mass": 1.0, "destination": [3, 4], "status": "PENDING"},
            {"id": 3, "text": "[Urgent] c", "mass": 0.5, "destination": [30, 0], "status": "PENDING"},
        ],
        "stats": {},
    }
    s.update(extra)
    return s


@pytest.fixture(scope="module")
def mcp():
    client = MCPClient("inproc")
    yield client
    client.close()


@pytest.fixture
def synced(mcp):
    def _sync(weather="CLEAR"):
        mcp.call("sync_world", state=state(weather))
        return mcp
    return _sync


def mission(drone="S", ids=(1,), stops=((3, 4),), home=True):
    return {"drone": drone, "order_ids": list(ids), "stops": [list(s) for s in stops], "return_home": home}


def test_tool_list(mcp):
    assert {t.name for t in mcp.tools} == TOOLS


def test_sync_and_world_state(synced):
    m = synced()
    assert m.call("world_state", fields=["time", "weather"]) == {"time": 5, "weather": "CLEAR"}
    assert len(m.call("world_state")["drones"]) == 5


def test_energy_model(synced):
    model = synced().call("energy_model")
    assert model["drain_multiplier"] == {"CLEAR": 1.0, "WINDY": 1.5, "STORMY": 2.0}
    c2 = model["classes"]["2kg"]
    assert c2["reach_round_trip"] == 25.0 and c2["reach_one_way"] == 50.0 and c2["efficiency_ceiling"] == 0.5
    assert model["classes"]["10kg"]["reach_round_trip"] == 10.0


def test_estimate_route_energy(synced):
    out = synced().call("estimate_route_energy", routes=[
        {"rate": 2, "stops": [[3, 4]], "return_home": True},
        {"rate": 5, "stops": [[3, 4]], "return_home": False, "multiplier": 2.0},
        {"rate": 2, "stops": [[3, 4]], "return_home": True, "start": [3, 0]},
    ])
    assert out[0] == {"length": 10.0, "energy": 20.0}
    assert out[1] == {"length": 5.0, "energy": 50.0}
    assert out[2]["length"] == pytest.approx(4 + 5)


def test_validate_mission_approves_a_safe_trip(synced):
    v = synced().call("validate_mission", mission=mission(ids=(1,)), margin=0.5)
    assert v["approved"] and v["reserve_after"] == pytest.approx(80.0)


@pytest.mark.parametrize("m, why", [
    (mission(drone="nope"), "unknown drone"),
    (mission(drone="X"), "crashed"),
    (mission(drone="S_away"), "start at the hub"),
    (mission(ids=(99,)), "not pending"),
    (mission(ids=(1, 2)), "over capacity"),
    (mission(ids=(1,), stops=((1, 1),)), "missing from the route"),
    (mission(drone="S_low"), "margin"),
    (mission(ids=(3,), stops=((30, 0),)), "margin"),
])
def test_validate_mission_rejections(synced, m, why):
    v = synced().call("validate_mission", mission=m, margin=0.5)
    assert not v["approved"] and why in v["reason"]


def test_validate_mission_one_way_needs_less(synced):
    m = synced()
    far = mission(ids=(3,), stops=((30, 0),), home=False)
    assert not m.call("validate_mission", mission=dict(far, return_home=True), margin=0.5)["approved"]
    v = m.call("validate_mission", mission=far, margin=0.5)
    assert v["approved"] and v["reserve_after"] == pytest.approx(40.0)


def move(drone="S", target=(3, 4), remaining=(), home=True):
    return {"drone": drone, "target": list(target), "remaining": [list(r) for r in remaining], "return_home": home}


@pytest.mark.parametrize("weather", ["STORMY", "WINDY"])
def test_validate_moves_holds_in_bad_weather(synced, weather):
    out = synced(weather).call("validate_moves", moves=[move()], margin=0.5, fly_in=["CLEAR"])
    assert out[0]["approved"] is False and out[0]["reason"] == f"hold: {weather}"


def test_validate_moves_windy_allowed_when_configured_with_wind_budget(synced):
    out = synced("WINDY").call("validate_moves", moves=[move()], margin=0.5, fly_in=["CLEAR", "WINDY"], multiplier=1.5)
    assert out[0]["approved"] and out[0]["spare"] == pytest.approx(100 - 30)


def test_validate_moves_low_battery_and_crashed(synced):
    out = synced().call("validate_moves", margin=0.5, fly_in=["CLEAR"], moves=[
        move(drone="S_low", target=(3, 4)),
        move(drone="X"),
        move(drone="S_away", target=(0, 0), home=False),
        move(drone="S", target=(3, 0), remaining=[(3, 4)]),
    ])
    low, crashed, home, ok = out
    assert not low["approved"] and "route needs" in low["reason"]
    assert not crashed["approved"]
    assert home["approved"] and home["spare"] == pytest.approx(40.0)
    assert ok["approved"] and ok["spare"] == pytest.approx(100 - 2 * (3 + 4 + 5))


def test_point_of_no_return(synced):
    out = synced().call("point_of_no_return", drone_ids=["S_away"])
    assert out == {"S_away": {"distance_home": 5.0, "energy_home": 10.0, "spare": 40.0}}
    stormy = synced().call("point_of_no_return", drone_ids=["S_away"], multiplier=2.0)
    assert stormy["S_away"]["spare"] == pytest.approx(30.0)


def test_fleet_capacity(synced):
    out = synced().call("fleet_capacity")
    assert out["2kg"] == {"total": 4, "at_hub": 2, "flying": 1, "crashed": 1}
    assert out["10kg"]["total"] == 1


def test_stdio_transport_smoke():
    client = MCPClient("stdio")
    try:
        assert {t.name for t in client.tools} == TOOLS
        client.call("sync_world", state=state())
        assert client.call("point_of_no_return", drone_ids=["S_away"])["S_away"]["spare"] == 40.0
    finally:
        client.close()
