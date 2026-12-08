# What the engine really does

The README describes the simulation in general terms. The rules that matter are in `src/simulation/kovai_engine.py` and
`run_mission.py`, which can't be changed. Reading them closely turned up five things the brief doesn't say, plus a detail about
the storm. Each one changed the design. Line numbers refer to the files as shipped in the starter repository.

Each snippet runs from the repository root with `python -c` or in a REPL.

## 1. Standing still is free, and the weather is known before you act

`Drone.move_towards` (lines 16–48) is the only place battery goes down. A drone given no action, or a `PICKUP`, `DELIVER`
or `CHARGE`, never calls it. In `KovaiSim.step` (lines 148–162), actions are applied (lines 152–154) **before** the weather
may change (lines 157–160). So the weather in the state the agent receives is the weather its moves will fly in.

```python
from src.simulation.kovai_engine import KovaiSim
s = KovaiSim(fleet_config=[{"name": "A", "capacity": 2, "speed": 3, "discharge_rate": 2}])
s.process_action("A", "MOVE", {"target": (6, 0)})        # fly out 3 units
before = s.drones["A"].battery
s.weather = "STORMY"
for _ in range(50):
    s.step(actions={}, weather_override="STORMY")        # 50 storm ticks, no action
assert s.drones["A"].battery == before                   # nothing drained, no crash
```

**What I do about it:** the Safety Auditor approves a MOVE only when the current weather is one we fly in (clear, by default).
Otherwise the drone simply waits where it is, at zero cost. That removes the reason crashes happen at all, and battery budgets
only need clear-weather margins, so drones keep their full range.

## 2. The weight a drone carries doesn't change battery drain

The README says heavy loads drain more. The engine computes drain at lines 22–26 and 35/41 from the drone's
`discharge_rate`, the distance and the weather multiplier (storm ×2, wind ×1.5, line 23). `current_load` is never used there.

```python
from src.simulation.kovai_engine import Drone
a, b = Drone("A", 10, 100, 1, 5), Drone("B", 10, 100, 1, 5)
b.current_load = 9.5
a.move_towards((4, 0)); b.move_towards((4, 0))
assert a.battery == b.battery == 95
```

**What I do about it:** batching is free in battery terms. A drone carries as many orders as its capacity allows, and the only
cost of batching is the extra distance, which the allocator keeps low with cheapest insertion.

## 3. Efficiency has a hard ceiling of 0.50

The score is `distance_traveled / battery_used` (run_mission.py line 104). The engine adds `math.dist` to the distance and
`old_bat - new_bat` to the battery used (lines 122–123). In clear weather that battery is distance × discharge rate, so for each
drone the ratio is exactly `1 / discharge_rate`: Speedster 0.50, Standard 0.33, Heavy 0.20. Wind and storm only lower it. No
solution can score above 0.50 on this engine, and a mix that has to use Heavies for the 96 orders over 5 kg sits well below that.

```python
from src.simulation.kovai_engine import KovaiSim
s = KovaiSim(fleet_config=[{"name": "S", "capacity": 2, "speed": 3, "discharge_rate": 2}])
for _ in range(5):
    s.process_action("S", "MOVE", {"target": (15, 0)})
print(s.total_distance / s.total_battery_used)           # 0.5
```

**What I do about it:** every order goes to the lowest-drain class that can lift it, and nothing flies in wind or storm. A
reported efficiency above 0.50 means the engine was changed.

## 4. The JSON trap: `(0, 0)` vs `[0, 0]`

The hub checks compare positions with `==` against a tuple: `charge()` at line 52 and `PICKUP` at line 134. When a MOVE
arrives, the engine sets `position = target` exactly (line 34). A target that went through JSON, as it does with real JSON-RPC
or MCP, arrives as a list, and in Python `[0, 0] == (0, 0)` is `False`. That drone reaches the hub but can never charge or pick up
again, and there is no error.

```python
import json
from src.simulation.kovai_engine import KovaiSim
s = KovaiSim(fleet_config=[{"name": "A", "capacity": 2, "speed": 3, "discharge_rate": 2}])
s.process_action("A", "MOVE", {"target": (3, 0)})
target = json.loads(json.dumps({"t": (0, 0)}))["t"]      # [0, 0]
s.process_action("A", "MOVE", {"target": target})
print(s.drones["A"].position, s.drones["A"].charge())    # [0, 0] False
```

**What I do about it:** every position is normalised with `world.as_point` (a tuple of floats) on the way into the engine
(`Action.to_engine`) and on the way into the models. A unit test covers it.

## 5. The agent can change the weather

Random weather comes from Python's shared `random` module (lines 159–160), seeded once by `run_mission.py` (line 47). Any
`random` call the agent makes in between moves that sequence along, so a different weather history follows. The starter agent's
own message envelope used `random.randint` for ids. Change an agent's log line and you'd get a different storm pattern and
different scores.

```python
import random
random.seed(42); a = [random.random() for _ in range(3)]
random.seed(42); random.randint(1000, 9999); b = [random.random() for _ in range(3)]
assert a != b                                            # one extra draw shifts every later weather roll
```

**What I do about it:** nothing in `src/agent` uses `random`. A2A message ids come from a counter. `tests/test_determinism.py`
checks that a tick leaves the global random state untouched, and that the same seed gives the same result.

## Also: the storm can last longer than tick 150

`run_mission.py` forces `STORMY` for ticks 100–150 (lines 79–81). From tick 151 the override stops, but `step` only changes the
weather on a random roll (10% per tick, and even then one in three rolls picks STORMY again). So the storm continues until a roll
lands on another weather. Across the whole run, random weather is clear only about a third of the time; in the seed-42 run, 359 of
1,000 ticks were clear. A plan that assumes clear skies right after tick 150 runs late, which is one more reason the auditor
looks at the weather live instead of at a schedule.
