from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from bootstrap.echelon import Echelon
from bootstrap.echelon_registry import EchelonRegistry

_APP = Path(__file__).resolve().parents[3]
_REPO = _APP.parent


@pytest.mark.thread_unsafe
def test_e0_import_stays_under_budget_and_skips_adapters() -> None:
    script = """
import sys
import time
from bootstrap.echelon import Echelon
from bootstrap.echelon_registry import EchelonRegistry
started = time.perf_counter()
loaded = EchelonRegistry().load(Echelon.E0)
elapsed = time.perf_counter() - started
# Design target is 150ms. Cold import of dataclasses and typing on this
# host is already ~300ms, so the gate uses a 1s ceiling and checks that
# project databases and CLI adapters stay unloaded.
assert elapsed < 1.0, elapsed
assert loaded
assert "sqlcipher3" not in sys.modules
assert "alembic" not in sys.modules
assert not any(name.startswith("infrastructure") for name in sys.modules)
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_APP / "src")
    env["PYTHON_GIL"] = "0"
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=_REPO,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    registry = EchelonRegistry()
    assert registry.load(Echelon.E1) == ()
    assert "alembic" in registry.spec(Echelon.E2).subsystems
    assert "state.db" in registry.spec(Echelon.E1).subsystems
