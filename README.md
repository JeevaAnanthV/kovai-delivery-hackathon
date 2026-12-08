# KovaiDelivery: a four-agent drone fleet that never crashes

My solution to the [KovaiDelivery multi-agent challenge](https://github.com/genorai-tech/kovai-delivery-hackathon).
Four agents (Order Analyst, Resource Allocator, Safety Auditor, Tactical Dispatcher) negotiate over an A2A
JSON-RPC bus and ask an MCP server about the world and its physics. The engine and the mission runner are
untouched.

## Results

Full mission (100 drones, 200 orders, 1,000 ticks, storm from tick 100), unmodified `kovai_engine.py`:

| | Delivered | Crashed drones | Efficiency (distance ÷ battery) | Medical delivered |
|---|---|---|---|---|
| Starter baseline | 84 / 200 | 16 | 0.26 | — |
| **This solution, `max_service` (default)** | **144 / 200** | **0** | **0.33** | 37 / 43 |
| This solution, `all_home` (every drone ends at the hub) | 76 / 200 | 0 | 0.39 | 16 / 43 |

- Seed 42 is the seed `run_mission.py` uses. Across weather seeds 0–9 the default mode delivers 144–148 with zero crashes in every run. The safety test (`KOVAI_SEEDS=50 pytest tests/test_safety_seeds.py`) runs 50 weather sequences: zero crashes in all 50.
  In `all_home` mode it delivers 76 every time (seeds 0–4), with zero crashes.
- **About 150 is the most any solution can deliver** on this data without editing the engine, so 144 is about 96% of what's
  possible. The proof is in [docs/results/CEILING.md](docs/results/CEILING.md).
- The efficiency score can't go above 0.50 for any solution, because it equals 1 ÷ a drone's discharge rate when flying in clear weather
  ([why](docs/ENGINE_FINDINGS.md#3-efficiency-has-a-hard-ceiling-of-050)).

![Deliveries compared](docs/results/deliveries_comparison.png)

![Deliveries over the mission](docs/results/deliveries_over_time.png)

![Replay during the storm: drones in the air hold position, the auditor's preflight approves nothing](docs/img/replay-t120-storm-hold.png)

More numbers, per seed and per priority, are in [docs/results/RESULTS.md](docs/results/RESULTS.md). A replay of the whole mission on a
map, with every agent message, is in [docs/replay/index.html](docs/replay/index.html). Open it in a browser; it works offline.

## Beyond the brief: what it would take to reach 200/200

The submitted result uses the fleet as given. Separately, I asked the operator's question: what is the smallest fleet
change that delivers every order? Same engine, same agents, only the fleet file changes
([docs/results/WHATIF.md](docs/results/WHATIF.md), `python scripts/whatif.py`):

| Fleet | Delivered | Crashed |
|---|---|---|
| As given (submitted) | 144 | 0 |
| Same 100 drones, rebalanced to 15 / 25 / 60 | 168 | 0 |
| Given + 30 long-range Heavies (3.5%/unit) | **200** | 0 |
| Given + 25 long-range Heavies (1.8%/unit), every drone home | **200** | 0 |

The given fleet is short of heavy lift: 96 of 200 orders weigh over 5 kg, 19 of them are beyond any Heavy's reach,
while Speedsters end the day idle.

## Quick start

Requires Python 3.10+ (the MCP SDK needs it).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python run_mission.py          # the official runner, unchanged
pytest                         # unit tests, MCP tests, full-mission and multi-seed safety tests
```

Settings are environment variables, so `run_mission.py` stays exactly as shipped:

| Variable | Default | Meaning |
|---|---|---|
| `KOVAI_MODE` | `max_service` | `max_service` lets a drone make one final one-way trip and park at the customer. `all_home` brings every drone back to the hub. |
| `KOVAI_MCP` | `inproc` | `inproc` runs the MCP server in this process over in-memory streams. `stdio` starts it as a separate process. Both speak real MCP. |
| `KOVAI_FLY_IN` | `CLEAR` | The weathers drones may fly in, e.g. `CLEAR,WINDY`. Battery budgets use the worst multiplier in the list. |
| `KOVAI_MARGIN` | `0.5` | Battery % kept spare at the end of every plan. |
| `KOVAI_TRACE` | `runs/latest.jsonl` | Where the replay trace goes; set it to an empty string to turn it off. |
| `KOVAI_QUIET` | `0` | `1` hides the per-decision log lines. |

Example: `KOVAI_MODE=all_home KOVAI_MCP=stdio python run_mission.py`

## How it works

```
             ┌──────────────── A2A bus (JSON-RPC 2.0, every message logged) ────────────────┐
             │                                                                              │
     Order Analyst ──► Resource Allocator ──► Safety Auditor ──► Tactical Dispatcher ──► engine
             │                                      │
             └─────────── MCP server: world state + physics tools (official Python SDK) ────┘
```

Each tick, mission control:

1. pushes the world state to the MCP server (`sync_world`);
2. asks the **Order Analyst** to parse new orders and return the queue: medical first, then urgent, express, fragile, standard, nearest first within each;
3. for every drone waiting at the hub with a full battery, asks the **Resource Allocator** for a trip. The **Safety Auditor** checks it
   through MCP (`validate_mission`). If the auditor rejects it, the allocator tries again, up to three rounds. Once approved, the
   **Tactical Dispatcher** takes it on;
4. asks the dispatcher for one action per drone, and sends every MOVE to the auditor for a pre-flight check (`validate_moves`);
5. hands the approved actions to the engine. A MOVE the auditor holds is skipped, and that drone waits in place, which uses no battery.

The core rule fits in one line, and it is why nothing crashes:

> A drone moves only if the weather right now is one we fly in, and its battery covers the **entire rest of its route** (including the
> way home on a round trip) plus 0.5%.

Planning choices:

- **Cheapest class first.** Efficiency is 1 ÷ discharge rate, so each order goes to the lowest-drain class that can lift it:
  Speedster up to 2 kg, Standard up to 5 kg, Heavy above that.
- **Batching.** A trip starts from the highest-priority order the drone can reach. Nearby orders are added by cheapest insertion
  while the load fits and the whole route stays within the battery.
- **Round trips first.** A one-way trip is that drone's last trip, and it only starts once no open order can still be done as a round
  trip and no new order has arrived for 25 ticks.

The MCP server has 8 tools: `sync_world`, `world_state`, `energy_model`, `estimate_route_energy`, `validate_mission`,
`point_of_no_return`, `validate_moves` and `fleet_capacity`. Diagrams, the message format and the tool reference are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## What the engine really does

Reading `kovai_engine.py` turned up five things the brief doesn't say. They shaped the design. Details, line numbers and
reproductions are in [docs/ENGINE_FINDINGS.md](docs/ENGINE_FINDINGS.md).

1. **A drone that doesn't move uses no battery, and the agent sees the weather before it acts.** Waiting out a storm costs
   nothing.
2. **The weight a drone carries doesn't affect battery drain**, despite what the README says. Drain is distance × discharge rate ×
   weather multiplier.
3. **Efficiency has a hard ceiling of 0.50**: 1 ÷ discharge rate for the cheapest drone (Speedster, 2%/unit).
4. **The JSON trap.** A target sent through JSON comes back as the list `[0, 0]`. The engine checks the hub with `== (0, 0)`, so that
   drone can never charge or pick up again. Every target is turned back into a tuple at the engine boundary.
5. **The agent can change the weather.** Weather is drawn from Python's shared `random` generator, so any `random` call in the agent
   changes the weather that follows. Nothing in this solution calls `random`, so a seed always gives the same mission.

The storm also doesn't end exactly at tick 150. After the override stops, the weather stays stormy until the next random change.

## Trade-offs I chose, and the alternatives

- **Parking drones at customers (`max_service`).** 101 orders can only be reached one-way. A drone that delivers one and parks
  with charge left isn't crashed, so the default allows it, once per drone, as its final trip. If the fleet must end the day at the
  hub, `KOVAI_MODE=all_home` gives 76 deliveries (the round-trip ceiling is 80).
- **Flying only in clear weather.** Waiting is free, so the default never flies in wind or storm. With `KOVAI_FLY_IN=CLEAR,WINDY` the
  fleet still has zero crashes (budgets use the 1.5× wind multiplier), but it delivers fewer (113) at lower efficiency (0.25).
- **No LLM in the loop.** The order text follows a single fixed pattern, so a strict parser reads it exactly, and the run
  stays fast and repeatable. The Order Analyst has a `classifier` hook for messier text.

Each decision has a short write-up in [docs/DECISIONS.md](docs/DECISIONS.md), including the limitations and what I'd do with more time.

## Project layout

```
run_mission.py                 official runner (unchanged)
src/simulation/kovai_engine.py engine (unchanged; a test checks its hash)
src/agent/
  my_agent.py                  KovaiAgent, the entry point run_mission.py imports
  mission_control.py           one tick of the team: the order of messages, and the trace
  agents/order_analyst.py      parses order text, priority queue
  agents/allocator.py          builds trips: class matching, batching, one-way policy
  agents/auditor.py            approves trips and every move (via MCP)
  agents/dispatcher.py         per-drone trip state machine (its memory between ticks)
  a2a.py                       JSON-RPC 2.0 envelope, bus and message log
  mcp_server.py                MCP server (FastMCP) with the world and physics tools
  mcp_client.py                sync client: in-process or stdio transport
  models.py                    pydantic models for orders, drones, trips, verdicts, actions
  world.py                     the engine's physics written down once
  config.py, trace.py          settings and the replay trace writer
src/harness.py                 headless copy of the run loop for tests and evaluation
scripts/                       evaluation, ceiling analysis, replay builder
tests/                         pytest suite
docs/                          architecture, engine findings, decisions, results, replay
```

## The challenge

The original brief: route 100 drones of three classes to 200 orders around a hub, through a forced storm at tick 100, with
specialised agents that talk A2A (JSON-RPC) and use an MCP server. It is judged on architecture, efficiency (distance ÷ battery),
the share of orders delivered, and zero crashes. The starter repository, engine and data are from
[genorai-tech/kovai-delivery-hackathon](https://github.com/genorai-tech/kovai-delivery-hackathon).
