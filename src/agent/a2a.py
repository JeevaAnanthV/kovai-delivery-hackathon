"""A2A: agents talk only through JSON-RPC 2.0 messages on this bus.

Each agent registers the methods it serves. A call is a request envelope; the reply is a response envelope
carrying either `result` or `error`. Envelopes are validated with pydantic and every one is kept in the
message log (for the replay page and the tests). IDs come from a counter, never from `random`: the engine's
weather uses Python's shared random generator, so any random call here would change the weather.
"""
from __future__ import annotations

import itertools
import json
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field


class RpcError(BaseModel):
    code: int
    message: str


class Envelope(BaseModel):
    jsonrpc: str = Field(default="2.0", pattern=r"^2\.0$")
    id: int
    sender: str
    receiver: str
    method: Optional[str] = None
    params: Optional[dict] = None
    result: Any = None
    error: Optional[RpcError] = None
    tick: int = 0


class A2AError(RuntimeError):
    pass


class Bus:
    METHOD_NOT_FOUND = -32601
    INTERNAL_ERROR = -32603

    def __init__(self, keep_log: bool = True):
        self._handlers: dict[str, dict[str, Callable[..., Any]]] = {}
        self._ids = itertools.count(1)
        self.tick = 0
        self.keep_log = keep_log
        self.log: list[dict] = []          # envelopes for the current tick (drained by the trace writer)
        self.total_messages = 0
        self.counts: dict[str, int] = {}

    def register(self, agent: str, methods: dict[str, Callable[..., Any]]) -> None:
        self._handlers.setdefault(agent, {}).update(methods)

    def _record(self, env: Envelope) -> None:
        self.total_messages += 1
        self.counts[env.method or "reply"] = self.counts.get(env.method or "reply", 0) + 1
        if self.keep_log:
            self.log.append(_summarise(env))

    def call(self, sender: str, receiver: str, method: str, params: Optional[dict] = None) -> Any:
        """Send a request and return the result; raises A2AError when the receiver answers with an error."""
        req = Envelope(id=next(self._ids), sender=sender, receiver=receiver, method=method,
                       params=json.loads(json.dumps(params or {}, default=_jsonable)), tick=self.tick)
        self._record(req)
        handler = self._handlers.get(receiver, {}).get(method)
        if handler is None:
            resp = Envelope(id=req.id, sender=receiver, receiver=sender, tick=self.tick,
                            error=RpcError(code=self.METHOD_NOT_FOUND, message=f"{receiver} has no method {method}"))
        else:
            try:
                result = handler(**(req.params or {}))
                resp = Envelope(id=req.id, sender=receiver, receiver=sender, tick=self.tick,
                                result=json.loads(json.dumps(result, default=_jsonable)))
            except Exception as exc:  # an agent failing must not take the fleet down; the caller decides
                resp = Envelope(id=req.id, sender=receiver, receiver=sender, tick=self.tick,
                                error=RpcError(code=self.INTERNAL_ERROR, message=f"{type(exc).__name__}: {exc}"))
        self._record(resp)
        if resp.error:
            raise A2AError(resp.error.message)
        return resp.result

    def drain(self) -> list[dict]:
        out, self.log = self.log, []
        return out


PREVIEW = 160


def _summarise(env: Envelope) -> dict:
    """A compact copy of an envelope for the trace: full routing fields, payload cut to a short preview."""
    out = {"id": env.id, "from": env.sender, "to": env.receiver}
    if env.method:
        out["method"] = env.method
        out["params"] = _preview(env.params)
    elif env.error:
        out["error"] = env.error.message
    else:
        out["result"] = _preview(env.result)
    return out


def _preview(v: Any) -> str:
    text = json.dumps(_shrink(v), separators=(",", ":"))
    return text if len(text) <= PREVIEW else text[: PREVIEW - 1] + "…"


def _shrink(v: Any, depth: int = 0) -> Any:
    """Big payloads (the whole fleet, the order queue) become a count so the trace stays small and fast."""
    if isinstance(v, dict):
        if len(v) > 8:
            return f"{{{len(v)} entries}}"
        return {k: _shrink(x, depth + 1) for k, x in v.items()} if depth < 2 else "{…}"
    if isinstance(v, list):
        if len(v) > 6:
            return f"[{len(v)} items]"
        return [_shrink(x, depth + 1) for x in v] if depth < 2 else "[…]"
    return v


def _jsonable(o: Any) -> Any:
    if isinstance(o, BaseModel):
        return o.model_dump(mode="json")
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")
