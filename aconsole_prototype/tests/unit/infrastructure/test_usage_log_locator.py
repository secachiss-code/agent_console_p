from __future__ import annotations

from pathlib import Path

import pytest

from infrastructure.agents.usage_log_dto import UsageLogKind, UsageSource
from infrastructure.agents.usage_log_locator import daemon_path, log_path
from infrastructure.agents.usage_source_error import UsageSourceError


def _codex(home: Path, ident: str, path: str | None = None) -> UsageSource:
    return UsageSource(kind=UsageLogKind.CODEX_ROLLOUT, provider_session_id=ident,
                       session_id="ses", path=path, executable=str(home / "bin" / "codex"))


@pytest.mark.thread_unsafe
def test_rollout_is_found_by_its_exact_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / ".containers" / "containers" / "agent-codex"
    folder = home / ".codex" / "sessions" / "2026" / "12" / "09"
    folder.mkdir(parents=True)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    # Two launches of the same second in one folder: only the id tells them apart.
    logs = {ident: folder / f"rollout-2026-12-09T10-00-00-{ident}.jsonl" for ident in ("a1", "b2")}
    for log in logs.values():
        _ = log.write_text("{}\n", encoding="utf-8")

    assert log_path(_codex(home, "a1")) == logs["a1"]
    assert log_path(_codex(home, "b2", str(logs["b2"]))) == logs["b2"]
    with pytest.raises(UsageSourceError) as caught:
        _ = log_path(_codex(home, "c3"))
    assert caught.value.missing


def test_host_paths_are_seen_under_run_host() -> None:
    assert daemon_path("/home/u/x.jsonl", on_host=True) == Path("/run/host/home/u/x.jsonl")
    assert daemon_path("/run/host/home/u/x", on_host=True) == Path("/run/host/home/u/x")
    assert daemon_path("/home/u/x.jsonl", on_host=False) == Path("/home/u/x.jsonl")
