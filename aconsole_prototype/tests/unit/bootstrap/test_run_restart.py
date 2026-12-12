"""``run.sh --restart`` lets a running daemon finish before it starts a new one."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.thread_unsafe,
    pytest.mark.skipif(shutil.which("fuser") is None, reason="run.sh finds the daemon by fuser"),
]

_RUN = Path(__file__).resolve().parents[4] / "run.sh"
_DAEMON = """
import os, signal, socket, sys, time
from pathlib import Path
log = Path(os.environ["FAKE_LOG"])
def say(text):
    with log.open("a") as file:
        file.write(text + "\\n")
server = socket.create_server(("127.0.0.1", int(os.environ["ACONSOLE_PORT"])))
if os.environ.get("FAKE_ROLE") != "old":
    say("new started")
    sys.exit(0)
def stop(*_):
    server.close()
    say("old asked to stop")
    if os.environ["FAKE_HANGS"] == "0":
        time.sleep(0.5)
        say("old closed its databases")
        os._exit(0)
signal.signal(signal.SIGTERM, stop)
say("old ready")
while True:
    time.sleep(0.05)
"""


@pytest.mark.parametrize("hangs", [False, True])
def test_restart_stops_the_daemon_by_its_own_shutdown(tmp_path: Path, hangs: bool) -> None:
    _ = shutil.copy(_RUN, tmp_path / "run.sh")
    main = tmp_path / "aconsole_prototype" / "main.py"
    page = tmp_path / "aconsole_prototype" / "pack" / "presentation" / "index.html"
    python = tmp_path / ".venv" / "bin" / "python"
    for path in (main, page, python):
        path.parent.mkdir(parents=True, exist_ok=True)
    _ = main.write_text(_DAEMON)
    _ = page.write_text("")
    _ = python.write_text(
        f'#!/bin/sh\n[ "$1" = -c ] && exit 0\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = str(probe.getsockname()[1])  # pyright: ignore[reportAny]
    log = tmp_path / "log"
    log.touch()
    env = {name: value for name, value in os.environ.items()
           if not name.startswith("ACONSOLE_") and name != "PYTHON_GIL"}
    env |= {"ACONSOLE_PORT": port, "FAKE_LOG": str(log), "FAKE_HANGS": str(int(hangs)),
            "ACONSOLE_STOP_TIMEOUT": "2"}
    old = subprocess.Popen([sys.executable, str(main)], env={**env, "FAKE_ROLE": "old"})
    try:
        end = time.monotonic() + 20
        while "old ready" not in log.read_text():
            assert time.monotonic() < end
            time.sleep(0.02)
        result = subprocess.run(["bash", str(tmp_path / "run.sh"), "--restart"], env=env,
                                capture_output=True, text=True, timeout=30, check=False)
        assert result.returncode == 0, result.stderr
        code = old.wait(5)
    finally:
        old.kill()
        _ = old.wait()
    steps = ["old ready", "old asked to stop", "old closed its databases", "new started"]
    if hangs:
        steps.remove("old closed its databases")
    assert log.read_text().splitlines() == steps
    assert (code == -9) is hangs
    assert ("принудительно" in result.stderr) is hangs
