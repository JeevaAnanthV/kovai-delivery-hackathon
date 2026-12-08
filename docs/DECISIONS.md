# Design decisions

Short records of the choices that shape the solution: the context, what I chose, and what it costs. Numbers are from the
full mission at seed 42 (the seed `run_mission.py` uses) unless stated otherwise.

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
needed, because the auditor holds drones instead of flying them through bad weather.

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
