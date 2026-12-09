from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from bootstrap.free_threading import GIL_TOLERATED, free_threaded_build, runtime_status

_APP = Path(__file__).resolve().parents[3]
_SRC = _APP / "src"
_ENABLED = re.compile(r"enabled to load module '([^']+)'")

# Import every daemon module in a fresh interpreter without a GIL override and
# report which extensions turned the GIL back on.
_SCRIPT = """
import importlib, pathlib, sys, warnings
warnings.simplefilter("always")
src = pathlib.Path(sys.argv[1])
for path in sorted(src.rglob("*.py")):
    parts = path.relative_to(src).with_suffix("").parts
    if "client" in parts or parts[-1] in {"__main__", "env"} or "versions" in parts:
        continue
    name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
    importlib.import_module(name)
"""


@pytest.mark.thread_unsafe
@pytest.mark.skipif(not free_threaded_build(), reason="needs a free-threaded interpreter")
def test_only_confined_extensions_reenable_the_gil() -> None:
    env = {k: v for k, v in os.environ.items() if k != "PYTHON_GIL"}
    env["PYTHONPATH"] = str(_SRC)
    completed = subprocess.run(
        [sys.executable, "-c", _SCRIPT, str(_SRC)],
        capture_output=True, text=True, env=env, timeout=120, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    enabled = set(_ENABLED.findall(completed.stderr))
    assert enabled <= GIL_TOLERATED, f"new GIL-enabling extensions: {enabled - GIL_TOLERATED}"


@pytest.mark.thread_unsafe
@pytest.mark.skipif(not free_threaded_build(), reason="needs a free-threaded interpreter")
def test_daemon_modules_keep_the_gil_off_when_started_with_python_gil_0() -> None:
    env = {**os.environ, "PYTHON_GIL": "0", "PYTHONPATH": str(_SRC)}
    script = _SCRIPT + "\nprint(sys._is_gil_enabled())\n"
    completed = subprocess.run(
        [sys.executable, "-c", script, str(_SRC)],
        capture_output=True, text=True, env=env, timeout=120, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().splitlines()[-1] == "False"


def test_runtime_status_reports_both_flags() -> None:
    status = runtime_status()
    assert set(status) == {"free_threaded_build", "gil_enabled"}
    assert all(isinstance(value, bool) for value in status.values())
