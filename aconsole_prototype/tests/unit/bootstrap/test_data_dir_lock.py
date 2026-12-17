"""A2: one daemon per data folder, checked with real daemon processes.

A second daemon on another port, directly or through a symbolic link to the
same folder, stops with code 1 before it opens the settings or binds its port.
Another folder starts freely. The lock is free again after a normal stop,
after a crash, and after a start that failed once the lock was taken.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from bootstrap.data_dir_lock import LOCK_NAME, DataDirLock

pytestmark = pytest.mark.thread_unsafe

_MAIN = Path(__file__).resolve().parents[3] / "main.py"
_PROBE = """
import sys
from pathlib import Path
from bootstrap.data_dir_lock import DataDirLock
sys.exit(DataDirLock.take(Path(sys.argv[1])) is None)
"""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])  # pyright: ignore[reportAny]


def _env(tmp_path: Path, settings: Path, port: int) -> dict[str, str]:
    extra = tmp_path / "keyring"
    if not extra.exists():
        extra.mkdir()
        _ = (extra / "keyring.py").write_text(
            "def get_password(service, account):\n    return 'a2-key'\n", encoding="utf-8")
    return {**os.environ, "ACONSOLE_SETTINGS_DB": str(settings), "ACONSOLE_PORT": str(port),
            "PYTHONPATH": os.pathsep.join([str(extra), *sys.path]),
            "ACONSOLE_SHUTDOWN_TIMEOUT": "3"}


def _start(tmp_path: Path, settings: Path, port: int) -> subprocess.Popen[str]:
    daemon = subprocess.Popen([sys.executable, str(_MAIN)], env=_env(tmp_path, settings, port),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert daemon.stdout is not None
    line = str(daemon.stdout.readline())  # pyright: ignore[reportAny]
    assert "listening" in line, (line, daemon.stderr.read() if daemon.stderr else "")
    return daemon


def _refused(tmp_path: Path, settings: Path) -> str:
    port = _free_port()
    started = time.monotonic()
    done = subprocess.run([sys.executable, str(_MAIN)], env=_env(tmp_path, settings, port),
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 1, done.stderr
    assert "already used by another AConsole daemon" in done.stderr
    assert "Traceback" not in done.stderr
    assert time.monotonic() - started < 15
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", port))  # the refused daemon never bound it
    return done.stderr


def _stop(daemon: subprocess.Popen[str], how: signal.Signals = signal.SIGTERM) -> int:
    daemon.send_signal(how)
    code = daemon.wait(20)
    for stream in (daemon.stdout, daemon.stderr):
        if stream is not None:
            stream.close()
    return code


def test_second_daemon_on_the_same_folder_stops_before_opening_settings(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(data, target_is_directory=True)
    first = _start(tmp_path, data / "settings.db", _free_port())
    try:
        assert (data / LOCK_NAME).is_file()
        assert str(data) in _refused(tmp_path, data / "settings.db")
        _ = _refused(tmp_path, alias / "settings.db")
        # A second settings file in the same folder shares projects/ too.
        _ = _refused(tmp_path, data / "other.db")
        assert not (data / "other.db").exists()

        other = tmp_path / "other"
        independent = _start(tmp_path, other / "settings.db", _free_port())
        assert _stop(independent) == 0
    finally:
        assert _stop(first) == 0

    again = _start(tmp_path, data / "settings.db", _free_port())
    assert _stop(again, signal.SIGKILL) == -signal.SIGKILL
    after_crash = _start(tmp_path, data / "settings.db", _free_port())
    assert _stop(after_crash) == 0


def test_failed_start_after_the_lock_leaves_it_free(tmp_path: Path) -> None:
    data = tmp_path / "data"
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = int(taken.getsockname()[1])  # pyright: ignore[reportAny]
        done = subprocess.run([sys.executable, str(_MAIN)],
                              env=_env(tmp_path, data / "settings.db", port),
                              capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 1, done.stderr
    assert "address already in use" in done.stderr
    lock = DataDirLock.take(data / "settings.db")
    assert lock is not None
    lock.release()


def test_lock_in_one_process_refuses_another_descriptor(tmp_path: Path) -> None:
    held = DataDirLock.take(tmp_path / "settings.db")
    assert held is not None
    with held:
        probe = subprocess.run(
            [sys.executable, "-c", _PROBE, str(tmp_path / "settings.db")],
            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}, check=False)
        assert probe.returncode == 1
    free = DataDirLock.take(tmp_path / "settings.db")
    assert free is not None
    free.release()
