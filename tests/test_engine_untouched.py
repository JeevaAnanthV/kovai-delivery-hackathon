"""The engine and the mission runner must be byte-identical to the upstream starter (commit 8c0859c)."""
import hashlib
import subprocess

import pytest

from tests.conftest import ROOT

UPSTREAM = "8c0859c"


@pytest.mark.parametrize("path", ["src/simulation/kovai_engine.py", "run_mission.py"])
def test_file_matches_upstream(path):
    upstream = subprocess.run(["git", "show", f"{UPSTREAM}:{path}"], cwd=ROOT, capture_output=True, check=True).stdout
    local = (ROOT / path).read_bytes()
    assert hashlib.sha256(local).hexdigest() == hashlib.sha256(upstream).hexdigest(), f"{path} was modified"
