"""A2A bus: JSON-RPC 2.0 envelopes, errors, and compact trace summaries."""
import pytest
from pydantic import ValidationError

from src.agent.a2a import PREVIEW, A2AError, Bus, Envelope
from src.agent.models import Order, Priority


def make_bus():
    bus = Bus()
    bus.register("echo", {"echo.say": lambda text: {"said": text},
                          "echo.fail": lambda: (_ for _ in ()).throw(ValueError("boom")),
                          "echo.big": lambda items: {"n": len(items)}})
    return bus


def test_call_returns_result_and_logs_request_and_reply():
    bus = make_bus()
    bus.tick = 7
    assert bus.call("me", "echo", "echo.say", {"text": "hi"}) == {"said": "hi"}
    req, resp = bus.drain()
    assert req["method"] == "echo.say" and req["from"] == "me" and req["to"] == "echo"
    assert resp["from"] == "echo" and resp["to"] == "me" and "result" in resp
    assert req["id"] == resp["id"]
    assert bus.drain() == []
    assert bus.total_messages == 2 and bus.counts["echo.say"] == 1 and bus.counts["reply"] == 1


def test_ids_increase():
    bus = make_bus()
    for _ in range(3):
        bus.call("me", "echo", "echo.say", {"text": "x"})
    ids = [m["id"] for m in bus.drain() if "method" in m]
    assert ids == sorted(ids) and len(set(ids)) == 3


def test_envelope_is_jsonrpc_2():
    env = Envelope(id=1, sender="a", receiver="b", method="m", params={})
    assert env.jsonrpc == "2.0"
    with pytest.raises(ValidationError):
        Envelope(jsonrpc="1.0", id=1, sender="a", receiver="b")


def test_method_not_found_is_an_error_envelope():
    bus = make_bus()
    with pytest.raises(A2AError, match="has no method"):
        bus.call("me", "echo", "echo.nope")
    with pytest.raises(A2AError):
        bus.call("me", "ghost", "anything")
    errors = [m for m in bus.drain() if "error" in m]
    assert len(errors) == 2


def test_handler_exception_becomes_error_envelope():
    bus = make_bus()
    with pytest.raises(A2AError, match="ValueError: boom"):
        bus.call("me", "echo", "echo.fail")
    _, resp = bus.drain()
    assert resp["error"].startswith("ValueError")


def test_pydantic_and_tuple_params_are_serialised():
    bus = Bus()
    got = {}
    bus.register("x", {"x.take": lambda order, point: got.update(order=order, point=point) or True})
    order = Order(id=1, text="t", mass=1, destination=(1, 2), priority=Priority.MEDICAL, tag="Medical")
    bus.call("me", "x", "x.take", {"order": order, "point": (3, 4)})
    assert got["order"]["destination"] == [1.0, 2.0]
    assert got["point"] == [3, 4]


def test_trace_summaries_stay_small():
    bus = make_bus()
    bus.call("me", "echo", "echo.big", {"items": list(range(5000))})
    for m in bus.drain():
        text = m.get("params") or m.get("result")
        assert len(text) <= PREVIEW


def test_keep_log_off_records_counts_only():
    bus = Bus(keep_log=False)
    bus.register("echo", {"echo.say": lambda text: text})
    bus.call("me", "echo", "echo.say", {"text": "a"})
    assert bus.drain() == [] and bus.total_messages == 2
