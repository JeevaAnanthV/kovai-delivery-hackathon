# KovaiDelivery: a four-agent drone fleet that never crashes

My solution to the [KovaiDelivery multi-agent challenge](https://github.com/genorai-tech/kovai-delivery-hackathon).
Four agents (Order Analyst, Resource Allocator, Safety Auditor, Tactical Dispatcher) negotiate over an A2A
JSON-RPC bus and ask an MCP server about the world and its physics. The engine and the mission runner are
untouched.

## Operating profiles

One setting, `KOVAI_MODE`, picks how much risk the fleet takes. All three crash nothing in the simulation. They differ
in what they would risk for a real operator, and I'd rather state that plainly than show only the biggest number.

| Profile | Delivered (seed 42) | Crashed | Drones home at the end | What a drone does when bad weather hits | What it risks for a real operator |
|---|---|---|---|---|---|
| `max_service` (default) | **144 / 200** | 0 | 36 (64 parked at customers) | Hovers where it is until the sky clears | 64 drones must be collected from customers' sites. Hovering is free in this engine; a real drone burns battery to hover and sits in the storm. |
| `all_home` | 76 / 200 | 0 | 100 | Hovers where it is until the sky clears | The same hovering exposure, but no drones left in the field. |
| `safe` | 34 / 200 | 0 | 100 | Turns back to the hub with its parcels (a medical stop is finished first only if the drone can still get home), recharges, then resumes | Nothing is in the air in bad weather except drones flying home, and every trip carries enough battery to fly home through a storm from any point. The price is service: with this fleet only 34 orders are close enough for that. |

Safe mode gives the same result on every weather seed I tried (11 seeds: 34 delivered, 0 crashed, all 100 drones home).
Its 34 is not a planning shortfall: it is exactly the number of orders a drone in this fleet can reach with a storm-proof
reserve (the maths is [below](#the-storm-reserve-safe-mode)). [The path to 200 safely](#the-path-to-200-safely) shows the
fleet change that lifts safe mode to 200 / 200.

### The brief's storm question, answered directly

> *If a storm hits at tick 100, which 30% of medical deliveries can we still guarantee, and how must the rest of the
> fleet be re-routed to the hub to avoid a crash?*

- **8 of the 43 medical orders (19%) can be guaranteed with this fleet, not 30%.** "Guaranteed" means the drone carrying
  it could turn for home through a storm from any point of its trip and still land with charge left. The other 35
  are beyond that reach for every drone class that can lift them. Promising 30% would mean flying drones that can't
  get home if the storm catches them on the far side, so I report 19% and show the fleet change that raises it
  ([The path to 200 safely](#the-path-to-200-safely)).
- **Re-routing (safe mode):** when the storm reaches the fleet at tick 100, 4 drones are in the air. All 4 turn for the
  hub and are home by tick 110. Across the whole mission no drone flies a single move away from the hub in a storm,
  the lowest battery any drone reaches is 17.5%, and nothing crashes. Safe mode delivers exactly the 8 guaranteed
  medical orders, and a test checks that the two sets match.
- In the other two profiles, drones out in the field hold position through the storm instead (9 are away from the hub
  at tick 100, and no drone moves in stormy weather all mission), which the engine allows for free but real hardware
  wouldn't.

The order list, the fleet at the moment the storm hits in each profile, and the script are in
[docs/results/STORM.md](docs/results/STORM.md) (`python scripts/storm_question.py`).

### What the starter's 84 really costs

The starter delivers 84 orders, more than `all_home` and safe mode. But I traced its run at seed 42, and most of those
84 were delivered by drones that never came back:

| Starter, seed 42 | |
|---|---|
| Orders delivered | 84 |
| ... a round trip could have done them | 51 |
| ... the drone could never have flown back from them | 33 |
| Drones at the hub at the end | 5 of 100 |
| Drones crashed (battery empty in the air) | 16 |
| Drones stuck in the field (not crashed, not home, never move again) | 79 |

The cause is a single check. After a delivery, the starter sends the drone one step towards the hub. From then on the
engine reports the drone as `IN_TRANSIT`, and the starter's return rule only looks for `IDLE`, so the drone is never sent
another order or move. It hangs where it stopped for the rest of the day. Counted like for like, with every drone required
back at the hub, the starter's 84 shrinks to at most 51, against 76 for `all_home`, with 0 crashes against 16.

## Results

Full mission (100 drones, 200 orders, 1,000 ticks, storm from tick 100), unmodified `kovai_engine.py`:

| | Delivered | Crashed drones | Efficiency (distance ÷ battery) | Medical delivered |
|---|---|---|---|---|
| Starter baseline | 84 / 200 | 16 | 0.26 | — |
| **This solution, `max_service` (default)** | **144 / 200** | **0** | **0.33** | 37 / 43 |
| This solution, `all_home` (every drone ends at the hub) | 76 / 200 | 0 | 0.39 | 16 / 43 |
| This solution, `safe` (storm-proof, every drone home) | 34 / 200 | 0 | 0.35 | 8 / 43 |

- Seed 42 is the seed `run_mission.py` uses. Across weather seeds 0–9 the default mode delivers 144–148 with zero crashes in every run. The safety test (`KOVAI_SEEDS=50 pytest tests/test_safety_seeds.py`) runs 50 weather sequences: zero crashes in all 50.
  In `all_home` mode it delivers 76 every time, and in `safe` mode 34 every time, with zero crashes and every drone home (seeds 0–9).
- **About 150 is the most any solution can deliver** on this data without editing the engine, so 144 is about 96% of what's
  possible. The proof is in [docs/results/CEILING.md](docs/results/CEILING.md).
- With the given fleet, the efficiency score can't go above 0.50 for any solution, because it equals 1 ÷ a drone's discharge rate when flying in clear weather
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
| Given + 40 long-range Heavies (1.2%/unit), safe mode | **200** | 0 |

The given fleet is short of heavy lift: 96 of 200 orders weigh over 5 kg, 19 of them are beyond any Heavy's reach,
while Speedsters end the day idle.

### The path to 200 safely

Safe mode with the given fleet delivers 34. The orders it can't take are too far for a storm-proof round trip, so the
fix is range, not cleverer planning. Same engine, same agents, safe mode, only the fleet file changes:

| Fleet (safe mode) | Drones | Delivered | Crashed | Drones home | Efficiency |
|---|---|---|---|---|---|
| As given | 100 | 34 | 0 | 100 | 0.35 |
| Given + 25 long-range Heavies (10 kg, speed 1, 1.2%/unit) | 125 | 189 | 0 | 125 | 0.62 |
| Given + 40 long-range Heavies (10 kg, speed 1, 1.2%/unit) | 140 | **200** | 0 | 140 | 0.62 |

So the proposal I'd put to an operator is: run `max_service` or `all_home` today if hovering through a storm is
acceptable for their drones, run `safe` if it isn't, and buy range (a heavy-lift drone that uses about 1.2% per unit, so
it can reach about 27 units out and still fly home through a storm) to bring safe mode to every order. Efficiency
passes 0.50 here because the new class drains less than a Speedster. Drone prices aren't in the data, so this compares
fleets by count and capability, not cost.

### The storm reserve (safe mode)

A trip leaves the hub, visits stops p1, p2, ... and comes back, flying in clear weather at r % of battery per unit.
Suppose bad weather starts when the drone is at point p, after L units of flying. It has used L·r, and flying home
through a storm costs twice the drain, 2·|p|·r, where |p| is the straight-line distance home. So the trip is
storm-proof if, at every point of the route,

> (L + 2·|p|) · r ≤ battery − margin

Along one straight leg, L grows evenly and |p| (distance to a fixed point) is convex, so L + 2·|p| is convex along the
leg and its largest value is at one end of the leg. Checking every stop, plus the arrival home, therefore covers every
point in between (`world.storm_reserve_ok`; a test samples points along legs to confirm it). For a single stop at
distance d the worst point is the stop itself: 3·d·r ≤ 99.5. That gives a storm-proof reach of 16.6 units for a
Speedster (2%/unit), 11.1 for a Standard (3%) and 6.6 for a Heavy (5%), and exactly 34 of the 200 orders fall inside
the reach of a class that can lift them. Wind (1.5×) is milder than a storm, so the same reserve covers it.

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
| `KOVAI_MODE` | `max_service` | `max_service` lets a drone make one final one-way trip and park at the customer. `all_home` brings every drone back to the hub. `safe` brings every drone home too, takes only trips that can fly home through a storm from any point, and turns airborne drones back to the hub when the weather turns (see [Operating profiles](#operating-profiles)). |
| `KOVAI_MCP` | `inproc` | `inproc` runs the MCP server in this process over in-memory streams. `stdio` starts it as a separate process. Both speak real MCP. |
| `KOVAI_FLY_IN` | `CLEAR` | The weathers drones may fly in, e.g. `CLEAR,WINDY`. Battery budgets use the worst multiplier in the list. |
| `KOVAI_MARGIN` | `0.5` | Battery % kept spare at the end of every plan. |
| `KOVAI_TRACE` | `runs/latest.jsonl` | Where the replay trace goes; set it to an empty string to turn it off. |
| `KOVAI_QUIET` | `0` | `1` hides the per-decision log lines. |

Example: `KOVAI_MODE=all_home KOVAI_MCP=stdio python run_mission.py` or `KOVAI_MODE=safe python run_mission.py`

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

Safe mode adds two rules on top: the auditor approves a trip only if it passes the storm-reserve check above, and in bad
weather the dispatcher turns every airborne drone for home. Those flights home are marked as emergency moves: the auditor
lets them fly in any weather, but budgets the rest of the route at the drain of the weather right now.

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
- **Hovering through storms, or turning back.** In the default and `all_home` modes, a drone caught by bad weather waits
  in place, because the engine charges nothing for a drone that doesn't move. That is safe in this simulation but not
  for real hardware, so `KOVAI_MODE=safe` turns drones back instead and plans for it, at the cost of most of the
  deliveries (34) unless the fleet gets more range.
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
scripts/                       evaluation, ceiling analysis, storm question, fleet proposal, replay builder
tests/                         pytest suite
docs/                          architecture, engine findings, decisions, results, replay
```

## The challenge

The original brief: route 100 drones of three classes to 200 orders around a hub, through a forced storm at tick 100, with
specialised agents that talk A2A (JSON-RPC) and use an MCP server. It is judged on architecture, efficiency (distance ÷ battery),
the share of orders delivered, and zero crashes. The starter repository, engine and data are from
[genorai-tech/kovai-delivery-hackathon](https://github.com/genorai-tech/kovai-delivery-hackathon).
