from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from infrastructure.agents.usage_log_locator import codex_rollout, daemon_path
from infrastructure.pty.local_pty_launch import LocalPtyLaunch


def _rollout(home: Path, name: str, cwd: str, created: str) -> Path:
    folder = home / ".codex" / "sessions" / "2026" / "12" / "09"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rollout-{name}.jsonl"
    meta = {"type": "session_meta", "payload": {"id": name, "cwd": cwd, "timestamp": created}}
    _ = path.write_text(json.dumps(meta) + "\n", encoding="utf-8")
    return path


@pytest.mark.thread_unsafe
def test_rollout_is_matched_by_project_cwd_and_start_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / ".containers" / "containers" / "agent-codex"
    executable = home / "bin" / "codex"
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.delenv("CODEX_HOME", raising=False)
    now = time.time()
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    old = _rollout(home, "old", str(project), "2026-01-01T00:00:00Z")
    other = _rollout(home, "other", "/elsewhere", created)
    mine = _rollout(home, "mine", str(project), created)
    os.utime(old, (now - 3600, now - 3600))
    launch = LocalPtyLaunch(project, executable)

    assert codex_rollout(launch, now, frozenset()) == str(mine)
    assert codex_rollout(launch, now, frozenset({str(mine)})) is None
    assert str(other) != str(mine)


def test_host_paths_are_seen_under_run_host() -> None:
    assert daemon_path("/home/u/x.jsonl", on_host=True) == Path("/run/host/home/u/x.jsonl")
    assert daemon_path("/run/host/home/u/x", on_host=True) == Path("/run/host/home/u/x")
    assert daemon_path("/home/u/x.jsonl", on_host=False) == Path("/home/u/x.jsonl")
