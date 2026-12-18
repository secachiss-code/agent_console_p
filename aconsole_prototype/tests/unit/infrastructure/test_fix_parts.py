"""Pieces of «Исправить»: the answer of a CLI, the saved change, the verdict."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from bootstrap.fix_checks import verdict
from contracts.finding_fix_dto import FixTarget
from domain.analysis.analysis_dto import Finding
from domain.quality.finding_enums import FindingSeverity
from infrastructure.agents.headless_fix import command, read_answer
from infrastructure.extensions.fix_patch import apply_patch, patch_paths
from infrastructure.extensions.fix_workcopy import WorkCopy

_TARGET = FixTarget(extension_id="ruff", check_id="lint", rule="F841", path="a.py", line=2,
                    message="unused", severity="error")


def test_answers_of_the_three_clis_give_words_and_tokens() -> None:
    claude = read_answer(json.dumps({"type": "result", "result": "done", "is_error": False,
                                     "total_cost_usd": 0.5, "usage": {
                                         "input_tokens": 7, "output_tokens": 3,
                                         "cache_read_input_tokens": 100}}))
    assert (claude.ok, claude.text, claude.tokens_in, claude.tokens_out,
            claude.tokens_cached, claude.cost_usd) == (True, "done", 7, 3, 100, 0.5)
    codex = read_answer("\n".join(json.dumps(event) for event in (
        {"type": "thread.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "fixed"}},
        {"type": "turn.completed", "usage": {"input_tokens": 9, "cached_input_tokens": 4,
                                             "output_tokens": 2}})))
    assert (codex.ok, codex.text, codex.tokens_in, codex.tokens_cached) == (True, "fixed", 9, 4)
    opencode = read_answer("noise\n" + "\n".join(json.dumps(event) for event in (
        {"type": "text", "part": {"text": "ok"}},
        {"type": "step_finish", "part": {"cost": 0.1, "tokens": {
            "input": 5, "output": 1, "cache": {"read": 2}}}})))
    assert (opencode.text, opencode.tokens_in, opencode.tokens_cached) == ("ok", 5, 2)
    assert not read_answer(json.dumps({"type": "result", "is_error": True})).ok


def test_each_cli_runs_without_a_terminal_and_cannot_run_commands(tmp_path: Path) -> None:
    claude = command("claude", Path("/bin/claude"), "haiku", "task", tmp_path)
    assert claude[1:3] == ["-p", "task"] and "Bash,WebFetch,WebSearch" in claude
    codex = command("codex", Path("/bin/codex"), "", "task", tmp_path)
    assert codex[1] == "exec" and "workspace-write" in codex and "--model" not in codex
    assert command("opencode", Path("/bin/opencode"), "a/b", "t", tmp_path)[1:2] == ["run"]


def test_a_saved_change_goes_in_only_onto_the_bytes_it_was_made_on(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    _ = (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    copy = WorkCopy(root, ["a.py"])
    try:
        _ = (copy.folder / "a.py").write_text("x = 2\n", encoding="utf-8")
        _ = (copy.folder / "b.py").write_text("y\n", encoding="utf-8")
        changes = copy.changes()
        assert sorted(changes) == ["a.py", "b.py"]
        assert "-x = 1" in copy.diff(changes) and "+y" in copy.diff(changes)
        patch = copy.patch(changes)
    finally:
        copy.close()
    assert patch_paths(patch) == ("a.py", "b.py")
    _ = (root / "a.py").write_text("x = 3\n", encoding="utf-8")
    assert "a.py changed" in apply_patch(root, patch)
    assert not (root / "b.py").exists()
    _ = (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    assert apply_patch(root, patch) == ""
    assert (root / "a.py").read_text(encoding="utf-8") == "x = 2\n"


def test_verdict_wants_the_finding_gone_and_no_new_error() -> None:
    def found(rule: str, severity: FindingSeverity = FindingSeverity.ERROR) -> Finding:
        return Finding(rule, severity, "a.py", 1, 1, "m")

    before = Counter({("a.py", "F841", "error"): 1, ("a.py", "E501", "warning"): 1})
    assert verdict(_TARGET, before, [found("E501", FindingSeverity.WARNING)]) == ""
    assert "still" in verdict(_TARGET, before, [found("F841")])
    assert "new error" in verdict(_TARGET, before, [found("F821")])
