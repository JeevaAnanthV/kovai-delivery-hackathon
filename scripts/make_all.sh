#!/usr/bin/env bash
# Regenerate every result and visual from scratch:
#   1. run the official mission with the real runner, recording the replay trace
#   2. build the self-contained replay page (docs/replay/index.html)
#   3. evaluate against the baseline over 11 weather seeds (docs/results/)
#   4. derive the upper bound from the data (docs/results/CEILING.md)
#   5. screenshot the replay for the README (docs/img/), if Playwright is available
#   6. fleet proposal: what it would take to deliver all 200 orders (docs/results/WHATIF.md)
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-.venv/bin/python}"
[ -x "$PY" ] || PY=python3

echo "== 1/6 official mission (run_mission.py, seed 42) with trace"
KOVAI_TRACE=runs/latest.jsonl KOVAI_QUIET=1 "$PY" run_mission.py | tail -5

echo "== 2/6 replay page"
"$PY" scripts/build_replay.py runs/latest.jsonl docs/replay/index.html

echo "== 3/6 evaluation (about two minutes)"
"$PY" scripts/evaluate.py

echo "== 4/6 ceiling"
"$PY" scripts/ceiling.py

echo "== 5/6 screenshots"
if "$PY" -c "import playwright" 2>/dev/null; then "$PY" scripts/screenshots.py
elif python3 -c "import playwright" 2>/dev/null; then python3 scripts/screenshots.py
else echo "playwright not installed: skipping screenshots (pip install playwright && playwright install chromium)"; fi
echo "== 6/6 fleet proposal (what it would take to reach 200/200)"
"$PY" scripts/whatif.py
echo "done"
