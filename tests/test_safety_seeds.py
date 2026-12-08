"""Zero crashes across many weather sequences.

Default: seeds 0-11. KOVAI_SEEDS=50 extends the sweep to seeds 0-49 (marked slow).
"""
import os

import pytest

from src.harness import run_headless

DEFAULT = 12
EXTENDED = int(os.environ.get("KOVAI_SEEDS", "0"))


@pytest.mark.parametrize("seed", range(DEFAULT))
def test_no_crashes(seed):
    r = run_headless(seed)
    assert r["crashed"] == 0
    assert r["delivered"] >= 130


@pytest.mark.slow
@pytest.mark.skipif(EXTENDED <= DEFAULT, reason="set KOVAI_SEEDS=50 for the long sweep")
@pytest.mark.parametrize("seed", range(DEFAULT, max(EXTENDED, DEFAULT)))
def test_no_crashes_extended(seed):
    r = run_headless(seed)
    assert r["crashed"] == 0
