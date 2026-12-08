# Architecture

The solution is a team of four agents run by a thin mission-control loop. Agents never call each other directly: every
hand-off is a JSON-RPC 2.0 request and response on the A2A bus. Agents never read the engine or re-derive physics: questions
about the world go to the MCP server.

## Components

```mermaid
flowchart LR
    runner["run_mission.py<br/>(unchanged)"] -->|state| KA["KovaiAgent<br/>my_agent.py"]
    KA --> MC["Mission control<br/>mission_control.py"]
    subgraph bus["A2A bus · JSON-RPC 2.0 · a2a.py"]
        OA["Order Analyst"]
        RA["Resource Allocator"]
        SA["Safety Auditor"]
        TD["Tactical Dispatcher"]
    end
    MC <-->|requests / responses| bus
    MC -->|sync_world, energy_model| MCP
    SA -->|validate_mission, validate_moves| MCP["MCP server<br/>mcp_server.py · FastMCP"]
    MCP --- W["world.py<br/>engine physics"]
    MC -->|actions, targets as tuples| runner
    MC -->|one line per tick| TR["runs/latest.jsonl<br/>replay trace"]
```

| Part | File | Role |
|---|---|---|
| Mission control | `mission_control.py` | Runs one tick: decides the order of messages, enforces the negotiation limit, writes the trace. Holds no planning logic. |
| Order Analyst | `agents/order_analyst.py` | Parses order text into typed `Order`s (priority, mass, destination) and returns the service queue. |
| Resource Allocator | `agents/allocator.py` | Builds one trip for one drone: cheapest class, batching by cheapest insertion, round trips before one-way. |
| Safety Auditor | `agents/auditor.py` | Approves or rejects every trip and every MOVE, using MCP tools against the live state. |
| Tactical Dispatcher | `agents/dispatcher.py` | Runs each drone's trip as a state machine and proposes one action per drone per tick. Its trip table is the team's memory between ticks. |
| A2A bus | `a2a.py` | Validates envelopes (pydantic), routes them to registered methods, turns exceptions into JSON-RPC errors, and logs every message. |
| MCP server | `mcp_server.py` | Holds the latest world state and answers world and physics questions (8 tools). |
| MCP client | `mcp_client.py` | Synchronous wrapper with its own event loop thread. Transport is `inproc` (in-memory streams) or `stdio` (separate process). |
| Physics | `world.py` | The engine's rules written down once: drain, weather multipliers, routes, the tuple normalisation. |

## One tick

```mermaid
sequenceDiagram
    autonumber
    participant MC as Mission control
    participant MCP as MCP server
    participant OA as Order Analyst
    participant RA as Resource Allocator
    participant SA as Safety Auditor
    participant TD as Dispatcher
    participant E as Engine
    MC->>MCP: sync_world(state)
    MC->>OA: orders.ingest(pending)
    MC->>OA: orders.queue(pending_ids)
    OA-->>MC: queue (priority, then distance)
    loop each drone at the hub with 100% battery
        MC->>RA: allocation.propose(drone, queue, claimed, allow_one_way)
        RA-->>MC: Mission (orders, stops, return_home, energy)
        MC->>SA: audit.review(mission)
        SA->>MCP: validate_mission(mission, margin)
        MCP-->>SA: approved / reason
        alt approved
            MC->>TD: dispatch.assign(mission)
        else rejected (up to 3 rounds)
            MC->>RA: allocation.propose(... exclude_seeds)
        end
    end
    MC->>TD: dispatch.propose_actions(drones)
    TD-->>MC: fixed actions + MOVE requests
    MC->>SA: audit.preflight(moves)
    SA->>MCP: validate_moves(moves, margin, fly_in)
    MCP-->>SA: per-move verdicts
    SA-->>MC: approved / held
    MC->>E: actions (MOVE targets as tuples)
```

On the first tick, mission control also fetches `energy_model` once. That gives the allocator the drone classes and multipliers.
Drones of a class that came up empty are remembered until the set of open orders changes, so idle drones don't trigger repeated
identical requests.

## The dispatcher's trip state machine

```mermaid
stateDiagram-v2
    [*] --> Free
    Free --> Charging: at hub, battery < 100
    Charging --> Free: battery = 100
    Free --> Loading: dispatch.assign
    Loading --> Loading: PICKUP (one order per tick)
    Loading --> Flying: all orders on board
    Flying --> Holding: auditor holds the MOVE (weather or battery)
    Holding --> Flying: weather clears
    Flying --> Delivering: within 0.1 of the stop
    Delivering --> Flying: more stops
    Delivering --> Returning: last stop, round trip
    Delivering --> Parked: last stop, one-way trip
    Returning --> Free: at hub
    Parked --> [*]
```

`Holding` isn't stored. It is simply a tick where the drone's MOVE wasn't approved, so the drone stays put at zero cost.

## A2A message format

Every request and response is an `Envelope` (see `a2a.py`):

| Field | Meaning |
|---|---|
| `jsonrpc` | Always `"2.0"` (validated). |
| `id` | From a counter, never `random` (see engine finding 5). A response carries its request's id. |
| `sender`, `receiver` | Agent names: `mission_control`, `order_analyst`, `allocator`, `auditor`, `dispatcher`. |
| `method`, `params` | On requests. `params` are serialised to JSON and back, so only JSON-safe data crosses the bus. |
| `result` or `error` | On responses. `error` is `{code, message}`, with -32601 for an unknown method and -32603 when the agent raised. |
| `tick` | The simulation tick the message belongs to. |

A real exchange from tick 0 of the seed-42 run: the allocator's proposal for `Drone_001`, and the auditor's verdict on it.

```json
{"jsonrpc": "2.0", "id": 3, "sender": "mission_control", "receiver": "allocator", "tick": 0,
 "method": "allocation.propose",
 "params": {"drone": {"name": "Drone_001", "pos": [0.0, 0.0], "bat": 100, "load": 0, "capacity": 2.0,
                      "speed": 3.0, "discharge": 2.0, "status": "IDLE"},
            "queue": ["…pending orders, priority first…"], "claimed": [], "allow_one_way": false, "exclude_seeds": []}}

{"jsonrpc": "2.0", "id": 3, "sender": "allocator", "receiver": "mission_control", "tick": 0,
 "result": {"drone": "Drone_001", "order_ids": [1186], "stops": [[5.0, 12.0]], "return_home": true,
            "route_length": 26.0, "energy": 52.0, "battery_at_start": 100.0,
            "reason": "1 order(s), 1.6/2 kg, round trip"}}

{"jsonrpc": "2.0", "id": 4, "sender": "mission_control", "receiver": "auditor", "tick": 0,
 "method": "audit.review", "params": {"mission": {"drone": "Drone_001", "order_ids": [1186], "…": "…"}}}

{"jsonrpc": "2.0", "id": 4, "sender": "auditor", "receiver": "mission_control", "tick": 0,
 "result": {"approved": true, "reason": "needs 52.0%, 48.0% left at the end", "reserve_after": 48.0}}
```

The trace keeps a compact copy of every envelope: routing fields in full, payloads cut to a short preview. A seed-42 run sends
about 9,300 A2A messages and 1,400 MCP tool calls.

## MCP tools

The server is `FastMCP("kovai-logistics")` from the official MCP Python SDK. Run it on its own with
`python -m src.agent.mcp_server` (stdio).

| Tool | Arguments | Returns | Used by |
|---|---|---|---|
| `sync_world` | `state` | tick, drone and pending counts | mission control, every tick |
| `world_state` | `fields?` | the stored state, or just the named fields | debugging, external clients |
| `energy_model` | none | drain and speed multipliers, charge rate, arrival tolerance, per-class capacity, speed, rate, reach and efficiency ceiling | allocator, once |
| `estimate_route_energy` | `routes[]` of `{rate, stops, return_home, start?, multiplier?}` | `[{length, energy}]` | external clients and tests (batch) |
| `validate_mission` | `mission, margin, multiplier` | `{approved, reason, reserve_after}` | auditor, per proposal |
| `point_of_no_return` | `drone_ids?, multiplier` | per drone: distance home, energy home, spare | external clients and tests |
| `validate_moves` | `moves[], margin, fly_in, multiplier` | per move: approved, spare, reason | auditor, every tick |
| `fleet_capacity` | none | per class: total, at hub, flying, crashed | external clients and tests |

Why `inproc` by default: both transports run the same server code over real MCP JSON-RPC. In-memory streams avoid process
start-up and pipe overhead, so a full mission runs in about 5 s headless. `KOVAI_MCP=stdio` runs the server as a separate process
and gives the same result.

## Data flow and determinism

- The engine state goes to the MCP server once per tick. Agents only see what mission control passes them, or what MCP returns.
- Positions are normalised to tuples (`world.as_point`) on every path into the engine. JSON would otherwise turn `(0, 0)` into
  `[0, 0]` (engine finding 4).
- No code in `src/agent` calls `random`. The engine's weather comes from the shared generator seeded by `run_mission.py`, so the
  same seed always gives the same mission. `tests/test_determinism.py` checks this.
- Physics lives in `world.py` and is served by MCP. The allocator plans with the same functions the auditor checks against, so
  proposals are rarely rejected, but the check still runs on every trip and every move.

## Plugging in an LLM for order text

The Order Analyst takes an optional `classifier: Callable[[str], str]` that returns a tag (`medical`, `urgent`, `express`,
`fragile`, `standard`). It only runs when the strict pattern `[Tag] Order_N for Sector (x,y)` doesn't match, and the keyword
fallback runs only if it returns nothing valid. With PydanticAI that is a few lines:

```python
from typing import Literal
from pydantic_ai import Agent

tagger = Agent("<provider:model>", output_type=Literal["medical", "urgent", "express", "fragile", "standard"],
               system_prompt="Classify the delivery priority of this order text.")
analyst = OrderAnalyst(classifier=lambda text: tagger.run_sync(text).output)
```

I didn't enable it by default. The data's order text follows one fixed pattern, and a model in the loop would make runs
slower, cost money, and no longer give the same result every time.
