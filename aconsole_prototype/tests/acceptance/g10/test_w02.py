"""W02: release and PTY commands live in one generated contract.

The Python catalog and the TypeScript catalog must expose the same method set,
each newly approved name exactly once, and never revive a dead name. Two
independent generator runs must produce byte-identical files, including the
checked-in client catalog.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import gen_ts_contracts
from contracts.rpc_catalog import RpcCatalog
from gen_ts_contracts import main as generate_contracts

_NEW_METHODS = (
    "approval.release",
    "session.create",
    "approval.removeRule",
    "feature.activate",
    "workspace.open",
    "profile.register",
    "pty.create",
    "pty.resize",
    "pty.subscribe",
    "pty.stop",
    "pty.status",
    "workspace.readPanel",
    "pty.runningLimits",
    "approval.pending",
    "approval.answer",
    "approval.config",
    "approval.saveSettings",
    "approval.addRule",
    "approval.deleteRule",
    "session.rename",
    "session.delete",
    "project.list",
    "project.forget",
    "project.close",
    "project.keepOpen",
    "project.touch",
    "analysis.status",
    "analysis.findings",
    "analysis.runs",
    "analysis.fileContext",
    "analysis.groups",
    "analysis.snippet",
    "analysis.run",
    "analysis.resetBaseline",
    "fix.start",
    "fix.queue",
    "fix.detail",
    "fix.apply",
    "fix.discard",
    "fix.preview",
    "fix.profiles",
    "fix.models",
    "fix.batch",
    "fix.events",
    "fix.control",
    "fix.settings",
    "extension.list",
    "extension.refresh",
    "extension.install",
    "extension.uninstall",
    "extension.configure",
    "web.list",
    "web.read",
    "web.ask",
    "web.open",
    "web.import",
    "web.keep",
    "web.verify",
    "web.delete",
    "web.configure",
    "web.claim",
    "web.delivery",
    "web.resolve",
    "web.options",
    "web.attach",
    "web.file",
    "web.saveSkill",
    "web.usage",
    "web.receive",
    "web.saveFile",
    "concept.read",
    "concept.save",
    "concept.restore",
    "concept.delete",
    "concept.configure",
    "concept.ask",
    "concept.decide",
    "usage.read",
    "usage.events",
    "usage.configure",
    "cache.settings.read",
    "cache.settings.configure",
    "cache.local.clear",
)
_UI = Path(__file__).resolve().parents[3] / "src" / "presentation" / "client" / "src" / "contracts"
_CATALOG_ENTRY = re.compile(r'^  "([^"]+)",$', re.MULTILINE)


def test_new_commands_are_declared_once_without_dead_names() -> None:
    RpcCatalog.assert_clean()
    assert RpcCatalog.LIVE[-len(_NEW_METHODS) :] == _NEW_METHODS
    assert len(RpcCatalog.LIVE) == len(set(RpcCatalog.LIVE))
    assert set(_NEW_METHODS).isdisjoint(RpcCatalog.DEAD)

    text = (_UI / "catalog.ts").read_text(encoding="utf-8")
    ts_methods = _ts_live_methods(text)

    assert set(ts_methods) == set(RpcCatalog.LIVE)
    assert len(ts_methods) == len(set(ts_methods))
    for method in _NEW_METHODS:
        assert RpcCatalog.LIVE.count(method) == 1
        assert ts_methods.count(method) == 1
    for dead in (*RpcCatalog.DEAD, *RpcCatalog.DEAD_EVENTS):
        assert dead not in text


@pytest.mark.thread_unsafe
def test_two_generations_are_byte_identical_and_match_python_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"

    monkeypatch.setattr(gen_ts_contracts, "_OUT", first)
    generate_contracts()
    first_bytes = _snapshot(first)

    monkeypatch.setattr(gen_ts_contracts, "_OUT", second)
    generate_contracts()
    second_bytes = _snapshot(second)

    assert first_bytes == second_bytes
    assert first_bytes == _snapshot(_UI)

    text = first_bytes["catalog.ts"].decode("utf-8")
    ts_methods = _ts_live_methods(text)
    assert ts_methods == RpcCatalog.LIVE
    assert set(ts_methods) == set(RpcCatalog.LIVE)
    for method in _NEW_METHODS:
        assert ts_methods.count(method) == 1
    for dead in RpcCatalog.DEAD:
        assert dead not in text


def _ts_live_methods(text: str) -> tuple[str, ...]:
    start = text.index("export const liveRpcMethods = [")
    end = text.index("] as const;", start)
    return tuple(_CATALOG_ENTRY.findall(text[start:end]))


def _snapshot(root: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(root.glob("*.ts"))}
