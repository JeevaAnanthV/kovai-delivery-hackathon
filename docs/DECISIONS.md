# Design decisions

Short records of the choices that shape the solution: the context, what I chose, and what it costs. Numbers are from the
full mission at seed 42 (the seed `run_mission.py` uses) unless stated otherwise.

## Operating profiles at a glance

| `KOVAI_MODE` | Delivered | Crashed | Drones home | In bad weather | Risk for a real operator |
|---|---|---|---|---|---|
| `max_service` (default) | 144 | 0 | 36 | hovers in place | 64 drones parked at customers; hovering through a storm is free here but not on real hardware |
| `all_home` | 76 | 0 | 100 | hovers in place | the same hovering exposure |
| `safe` | 34 | 0 | 100 | flies home, recharges, resumes | only 34 orders are storm-proof with this fleet (decision 10) |

The starter's 84 for comparison: 51 of its deliveries were round-trip reachable and 33 were too far for the drone ever to
return. It ends the day with 5 drones at the hub, 16 crashed and 79 stuck in the field, because after one step home the
engine reports a drone as `IN_TRANSIT` and the starter's return rule only matches `IDLE`.

## 1. A deterministic core, with an LLM optional

**Context.** The brief asks for agents with "actual reasoning", and recommends PydanticAI. The decisions here are matching,
routing and energy budgeting. They have exact answers that can be checked, and they happen about 9,300 times per run.

**Decision.** The four agents are plain, typed Python that exchange validated messages. The Order Analyst has a `classifier`
hook where a model (for example a PydanticAI agent) can tag messy order text. It is off by default, because the data's text
follows one fixed pattern that a strict parser reads exactly.

**Cost.** No natural-language reasoning in the default run. In return, a run takes about 5 s, needs no API key, costs nothing,
and gives the same result every time, which matters for a judge re-running it.

## 2. Fly only in clear weather

**Context.** A drone that isn't moved uses no battery, and the agent sees the weather before acting (engine finding 1). Storm
doubles drain and wind adds 50%.

**Decision.** By default the auditor approves MOVEs only in `CLEAR`. Drones caught by wind or storm wait in place. Battery budgets
use the worst multiplier among the allowed weathers, so the default plans at 1.0×.

**Measured alternative.** `KOVAI_FLY_IN=CLEAR,WINDY` (budgets at 1.5×) still has zero crashes, but delivers 113 instead of 144, at
efficiency 0.25 instead of 0.33. The extra flying time doesn't make up for the range lost to the 1.5× budget.

**Cost.** Waiting in place is only safe because this engine charges nothing for a drone that doesn't move. A real drone burns
battery to hover and is exposed to the storm while it does. Decision 10 is the answer for an operator who can't accept that.

## 3. One-way "final trips", and a 25-tick quiet window

**Context.** Of the 200 orders, 80 can be done as round trips. 101 can only be reached one-way: the drone delivers and parks at
the customer with charge left, which the engine doesn't count as a crash. 19 are out of every drone's range.

**Decision.** In `max_service` (the default), a drone may make one one-way trip, as its last. One-way trips start only when:
(a) no open order can still be done as a round trip, and (b) no new order has arrived for 25 ticks. The agent isn't told when
the order stream ends, so (b) is a judgement call: wait until the stream looks finished, so a drone doesn't park while
round-trip work may still be coming.

**Measured.** The window doesn't move the result. Windows of 5, 15, 25, 40 and 60 ticks all gave 144 at seed 42, and 148 at
seed 3. If the fleet must end at the hub, `KOVAI_MODE=all_home` delivers 76 of the 80 round-trippable orders, with no parked
drones.

**Cost.** In `max_service`, 64 drones end the day at customers' locations. The README states this openly so the reviewer can
choose the mode.

## 4. Match each order to the cheapest class that can lift it

**Context.** Efficiency per drone is exactly 1 ÷ discharge rate (engine finding 3): Speedster 0.50, Standard 0.33, Heavy 0.20.
Only the 34 Heavies can lift the 96 orders over 5 kg.

**Decision.** A drone first considers orders for which its class has the lowest rate that can carry them. It falls back to other
orders only when there are none of its own. Free drones are served cheapest class first.

**Cost.** A Heavy that could carry a light order sometimes waits while a Speedster takes it. That's deliberate: heavy capacity
is the bottleneck, and wasting a Heavy's range on a light order lowers both efficiency and the ceiling.

## 5. Batching by cheapest insertion

**Context.** Weight doesn't cost battery (engine finding 2), so only distance limits a batch.

**Decision.** The allocator starts from the highest-priority order the drone can reach (medical first). It then considers other
orders nearest to that seed, inserting each at the position in the route that adds the least distance. It keeps going while the
load fits and the whole route, including the way home on a round trip, stays inside the battery minus the margin.

**Cost.** Greedy, not optimal. An exact solver could squeeze out a few orders, but at about 96% of the ceiling the gain is small,
and the greedy rule is easy to explain and to check.

## 6. A 0.5% battery margin

**Decision.** Every plan must end with at least 0.5% battery spare (`KOVAI_MARGIN`). The engine's physics is exact and drones
only fly in the weather the plan assumes, so the margin only has to absorb floating-point rounding. A bigger "weather reserve" isn't
needed in the default and `all_home` modes, because the auditor holds drones instead of flying them through bad weather.
Safe mode adds a real weather reserve on top (decision 10).

**Cost.** None measurable. A larger margin shortens every drone's reach.

## 7. MCP in-process by default, stdio available

**Context.** The brief asks for a real MCP server ("in a real solution, this would be a separate process").

**Decision.** One FastMCP server, two transports, both speaking MCP JSON-RPC. `inproc` (in-memory streams) is the default for
speed. `KOVAI_MCP=stdio` starts it as a separate process and gives identical results. Tools that would be called many times per
tick are batched (`validate_moves`, `estimate_route_energy`), so a run makes about 1,400 tool calls.

**Cost.** The default doesn't show a separate process. One environment variable turns it on, and a test runs the stdio path.

## 8. Pinning `mcp>=1.2,<2`

**Decision.** The MCP Python SDK 2.x renamed FastMCP and changed other APIs. I pinned the 1.x line, which is widely deployed
and documented, so `pip install -r requirements.txt` gives a version this code was tested with (1.30).

## 9. `run_mission.py` and the engine are untouched

**Decision.** The engine may not be changed, and I left the runner alone too, so reviewers can run the official command and
compare. Settings come from environment variables. `src/harness.py` copies the runner's loop for tests and multi-seed evaluation
(same order injection, storm override and stop condition, no sleep). A test checks both files against the starter commit.

## 10. Safe mode: plan every trip to survive a storm

**Context.** Decision 2 leans on an engine quirk: hovering costs nothing. An operator flying real drones would rather have
nothing in the air in a storm, and would want every drone able to get home whenever the weather turns.

**Decision.** `KOVAI_MODE=safe` adds a storm protocol and storm-proof planning:

- In bad weather (anything outside `KOVAI_FLY_IN`), drones at the hub don't launch, and every airborne drone turns for home
  with its parcels (`dispatch.abort_to_hub`). Back at the hub it recharges to 100% and resumes the same trip once the weather
  clears.
- If the drone's next stop holds a medical order, it finishes that stop first, but only if the auditor confirms it can still
  fly home in the current weather afterwards. Otherwise mission control swaps the move for a flight home.
- Those flights are emergency moves: the auditor lets them fly in any weather, but budgets the whole remaining route at the
  drain multiplier of the weather right now (2× in a storm).
- The auditor approves only round trips that pass the storm reserve (`world.storm_reserve_ok`, through
  `validate_mission(..., storm_reserve=True)`).

**The storm-reserve maths.** A trip flies in clear weather at r % per unit. If a storm starts at point p after L units of
flying, the drone has used L·r and needs 2·|p|·r more to get home. So the trip is safe if (L + 2·|p|)·r ≤ battery − margin
at every point. Along a straight leg L grows linearly and |p| is convex, so L + 2·|p| is convex along the leg and peaks at
one of its ends: checking each stop, plus the arrival home, covers every point between them. For a single stop at distance d
the worst point is the stop itself, 3·d·r ≤ 99.5, which gives a reach of 16.6 units for a Speedster, 11.1 for a Standard and
6.6 for a Heavy. Wind (1.5×) is milder than a storm, so the same reserve covers it.

**Measured.** 34 delivered, 0 crashed, all 100 drones home, on seed 42 and on every other weather seed I ran (0–9). Exactly 34
of the 200 orders lie within the storm-proof reach of a class that can lift them, so 34 is the ceiling for this fleet, and the
planner hits it. Depending on the weather, a mission has between 2 and 20 turn-backs (drones sent home mid-trip).

**Cost.** Service: 34 orders instead of 76 or 144. The fix is range rather than planning: adding 40 long-range heavy drones
(10 kg, 1.2%/unit) brings safe mode to 200 / 200 with every drone home, and 25 of them reach 189 (`scripts/whatif.py`).

## Known limitations

- **The last delivery lands at tick 288, and capacity ends the run, not time.** At seed 42, the 56 undelivered orders are:
  19 out of every drone's range; 33 heavy orders reachable only one-way, after all 34 Heavies have used their one-way trip;
  and 4 medium orders reachable only one-way, after all 28 Standards have parked. 36 Speedsters are left idle at the hub,
  but none of the remaining orders is light enough for them.
- **Greedy planning.** Trips are built one at a time, so two drones never coordinate a better split of nearby orders. Pairing up
  medium one-way orders more cleverly could recover some of the 4 medium orders above.
- **No re-planning in flight.** A trip is fixed once assigned. Waiting is free, so this costs time, not safety.
- **Medical orders out of range.** 6 of the 43 medical orders are never delivered. All 6 weigh over 5 kg and are more than 20 units
  out, beyond even a one-way Heavy trip, so no solution on this engine can deliver them.

## With more time

- Plan trips with a small solver (a VRP with a battery constraint) at the moments many drones are free together, for example
  after the storm.
- Pair medium one-way orders into shared Standard trips where two fit in 5 kg and lie on one line out from the hub.
- Choose the one-way order set as an assignment problem (which drone parks where), not greedily, to get closer to the ≈150 ceiling.
- Use the clear-weather windows actively: hold short trips for short windows, long trips for long ones.
- Run the Order Analyst's classifier against deliberately noisy order text, and measure tag accuracy against the strict parser.
