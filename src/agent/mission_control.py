"""Mission control: runs one tick of the agent team.

Per tick, in this order (every arrow is an A2A JSON-RPC message on the bus, every world/physics question an
MCP tool call):
  1. sync the world state to the MCP server
  2. mission_control -> order_analyst   orders.ingest, orders.queue
  3. for each drone free at the hub with a full battery:
       mission_control -> allocator      allocation.propose
       mission_control -> auditor        audit.review      (rejected? ask the allocator again, max 3 rounds)
       mission_control -> dispatcher     dispatch.assign
  4. mission_control -> dispatcher       dispatch.propose_actions
  5. mission_control -> auditor          audit.preflight   (MOVEs the auditor holds are dropped this tick)
  6. approved actions go to the engine, targets converted to tuples
"""
from __future__ import annotations

from . import world
from .a2a import A2AError, Bus
from .agents import OrderAnalyst, ResourceAllocator, SafetyAuditor, TacticalDispatcher
from .config import Settings
from .mcp_client import MCPClient
from .models import Action
from .trace import TraceWriter

ME = "mission_control"
MAX_NEGOTIATION_ROUNDS = 3
QUIET_TICKS = 25   # one-way trips wait until no new order has arrived for this long (see docs/DECISIONS.md)


class MissionControl:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings.from_env()
        s = self.settings
        multiplier = max(world.DRAIN_MULTIPLIER[w] for w in s.fly_in)
        self.mcp = MCPClient(s.mcp_transport)
        self.bus = Bus()
        self.analyst = OrderAnalyst()
        self.allocator = ResourceAllocator(margin=s.margin, multiplier=multiplier, storm_reserve=s.storm_return)
        self.auditor = SafetyAuditor(self.mcp, margin=s.margin, fly_in=s.fly_in, multiplier=multiplier,
                                     storm_reserve=s.storm_return)
        self.dispatcher = TacticalDispatcher()
        for agent in (self.analyst, self.allocator, self.auditor, self.dispatcher):
            self.bus.register(agent.name, agent.methods())
        self.claimed: set[int] = set()
        self.trace = TraceWriter(s.trace_path)
        self.model_loaded = False
        self.events: list[dict] = []
        self._nothing_for: set[tuple] = set()
        self._last_weather = "CLEAR"
        self._seen_orders: set[int] = set()
        self._last_new_order_tick = 0

    def log(self, msg: str) -> None:
        if not self.settings.quiet:
            print(msg)

    # ------------------------------------------------------------------------------------------------
    def tick(self, state: dict) -> dict:
        t = state["time"]
        self.bus.tick = t
        self.events = []
        self.mcp.call("sync_world", state=_jsonable_state(state))
        if not self.model_loaded:
            self.allocator.load_energy_model(self.mcp.call("energy_model"))
            self.model_loaded = True

        pending = state["pending_orders"]
        self.bus.call(ME, "order_analyst", "orders.ingest", {"orders": pending})
        queue = self.bus.call(ME, "order_analyst", "orders.queue", {"pending_ids": [o["id"] for o in pending]})
        self._note_new_orders(state)

        self._allocate(state, queue)

        bad_weather = state["weather"] not in self.settings.fly_in
        proposal = self.bus.call(ME, "dispatcher", "dispatch.propose_actions",
                                 {"drones": state["drones"], "bad_weather": bad_weather,
                                  "storm_return": self.settings.storm_return})
        verdict = self.bus.call(ME, "auditor", "audit.preflight", {"moves": proposal["moves"]})
        approved = set(verdict["approved"])
        if self.settings.storm_return and bad_weather:
            # A medical stop the auditor won't allow in this weather turns into a flight home instead.
            held = {h["drone"] for h in verdict["held"]}
            fallback = [m for m in proposal["moves"] if m.get("fallback_home") and m["drone"] in held]
            if fallback:
                home_moves = [{"drone": m["drone"], "target": [0.0, 0.0], "remaining": [], "return_home": False,
                               "emergency": True, "abort": True} for m in fallback]
                second = self.bus.call(ME, "auditor", "audit.preflight", {"moves": home_moves})
                proposal["moves"] = [m for m in proposal["moves"] if m["drone"] not in {f["drone"] for f in fallback}] + home_moves
                approved |= set(second["approved"])
                verdict["held"] = [h for h in verdict["held"] if h["drone"] not in set(second["approved"])] + second["held"]
            aborting = [m["drone"] for m in proposal["moves"] if m.get("abort") and m["drone"] in approved]
            if aborting:
                self.bus.call(ME, "dispatcher", "dispatch.abort_to_hub", {"drones": aborting})
                self.log(f"⛈️  [Dispatcher] {state['weather']}: {len(aborting)} drone(s) turning back to the hub")
        if verdict["held"] and state["weather"] != self._last_weather and state["weather"] not in self.settings.fly_in:
            self.log(f"🛡️  [Auditor] {state['weather']}: holding {len(verdict['held'])} drone(s) in place until it clears")
        self._last_weather = state["weather"]

        actions: dict[str, dict] = {}
        for drone, a in proposal["fixed"].items():
            actions[drone] = Action(drone=drone, **a).to_engine()
        for m in proposal["moves"]:
            if m["drone"] in approved:
                actions[m["drone"]] = Action(drone=m["drone"], action="MOVE", target=m["target"]).to_engine()
        self._write_trace(state, actions, verdict["held"])
        return actions

    # ------------------------------------------------------------------------------------------------
    def _allocate(self, state: dict, queue: list[dict]) -> None:
        if not queue:
            return
        busy = set(self.dispatcher.busy())
        free = [(n, d) for n, d in state["drones"].items()
                if n not in busy and d["status"] != "CRASHED" and world.at_hub(d["pos"]) and d["bat"] >= 100 and d["load"] == 0]
        if not free:
            return
        free.sort(key=lambda nd: (nd[1]["discharge"], nd[0]))
        unclaimed = [o for o in queue if o["id"] not in self.claimed]
        stream_quiet = state["time"] - self._last_new_order_tick >= QUIET_TICKS
        allow_one_way = (self.settings.allow_one_way and stream_quiet
                         and not any(self.allocator.round_trippable(o) for o in unclaimed))
        unclaimed_key = frozenset(o["id"] for o in unclaimed)
        for name, d in free:
            # Every free drone has a full battery, so drones of one class get the same answer for the same
            # open orders. Remember "nothing to do" per class and skip asking again until the orders change.
            cls_key = (d["capacity"], d["discharge"], allow_one_way, unclaimed_key)
            if cls_key in self._nothing_for:
                continue
            excluded: list[int] = []
            for _ in range(MAX_NEGOTIATION_ROUNDS):
                drone = dict(d, name=name)
                try:
                    mission = self.bus.call(ME, "allocator", "allocation.propose",
                                            {"drone": drone, "queue": queue, "claimed": sorted(self.claimed),
                                             "allow_one_way": allow_one_way, "exclude_seeds": excluded})
                except A2AError as exc:
                    self.log(f"⚠️  [Allocator] {name}: {exc}")
                    break
                if not mission:
                    if not excluded:
                        self._nothing_for.add(cls_key)
                    break
                verdict = self.bus.call(ME, "auditor", "audit.review", {"mission": mission})
                if verdict["approved"]:
                    self.bus.call(ME, "dispatcher", "dispatch.assign", {"mission": mission})
                    self.claimed.update(mission["order_ids"])
                    unclaimed_key = unclaimed_key - set(mission["order_ids"])
                    self.events.append({"type": "assign", "drone": name, "orders": mission["order_ids"],
                                        "one_way": not mission["return_home"]})
                    self.log(f"📡 [A2A] {name} ← {mission['order_ids']} ({mission['reason']}); auditor: {verdict['reason']}")
                    break
                self.log(f"🛡️  [Auditor] rejected {name} {mission['order_ids']}: {verdict['reason']}")
                excluded.append(mission["order_ids"][0])

    def _note_new_orders(self, state: dict) -> None:
        new = {o["id"] for o in state["pending_orders"]} - self._seen_orders
        if new:
            self._seen_orders |= new
            self._last_new_order_tick = state["time"]

    def _write_trace(self, state: dict, actions: dict, held: list[dict]) -> None:
        if not self.trace.path:
            self.bus.drain()
            return
        drones = {n: [round(d["pos"][0], 2), round(d["pos"][1], 2), round(d["bat"], 1), d["status"][0],
                      round(d["load"], 2)] for n, d in state["drones"].items()}
        self.trace.write({"t": state["time"], "w": state["weather"], "d": drones,
                          "s": state["stats"], "p": len(state["pending_orders"]),
                          "a": {n: a["action"][0] for n, a in actions.items()},
                          "h": len(held), "e": self.events, "m": self.bus.drain()})

    def close(self) -> None:
        self.trace.close()
        self.mcp.close()


def _jsonable_state(state: dict) -> dict:
    return {"time": state["time"], "weather": state["weather"],
            "drones": {n: dict(d, pos=list(d["pos"])) for n, d in state["drones"].items()},
            "pending_orders": [dict(o, destination=list(o["destination"])) for o in state["pending_orders"]],
            "stats": state.get("stats", {})}
