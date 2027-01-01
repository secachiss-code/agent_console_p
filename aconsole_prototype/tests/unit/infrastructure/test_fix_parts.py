"""Pieces of «Исправить»: the answer of a CLI, the saved change, the verdict."""

from __future__ import annotations

import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from bootstrap.fix_checks import verdict
from contracts.finding_fix_dto import FixTarget
from domain.analysis.analysis_dto import Finding
from domain.quality.finding_enums import FindingSeverity
from infrastructure.agents.headless_fix import command, read_answer, run_agent
from infrastructure.extensions.fix_patch import (
    apply_changes,
    apply_patch,
    encode_patch,
    patch_paths,
)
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


def test_each_cli_runs_without_a_terminal_and_reads_the_task_from_stdin(tmp_path: Path) -> None:
    claude = command("claude", Path("/bin/claude"), "haiku", tmp_path)
    assert claude[1:3] == ["-p", "--output-format"] and "Bash,WebFetch,WebSearch" in claude
    codex = command("codex", Path("/bin/codex"), "", tmp_path)
    assert codex[1] == "exec" and "workspace-write" in codex
    assert codex[-1] == "-" and "--model" not in codex
    assert command("opencode", Path("/bin/opencode"), "a/b", tmp_path)[1:3] == [
        "run", "--standalone"]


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


def test_a_change_never_goes_through_a_link_out_of_the_project(tmp_path: Path) -> None:
    root, outside = tmp_path / "project", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "docs").symlink_to(outside)
    _ = (outside / "old.txt").write_text("old", encoding="utf-8")
    (root / "link.txt").symlink_to(outside / "old.txt")
    for path in ("docs/new.txt", "docs/old.txt", "link.txt"):
        done = apply_changes(root, encode_patch({path: (None, b"changed")}))
        assert done.state == "failed" and not done.written, path
    assert apply_changes(root, encode_patch({"../x": (None, b"x")})).state == "failed"
    assert sorted(item.name for item in outside.iterdir()) == ["old.txt"]
    assert (outside / "old.txt").read_text(encoding="utf-8") == "old"


def test_a_change_keeps_the_mode_makes_folders_and_removes(tmp_path: Path) -> None:
    script = tmp_path / "run.sh"
    _ = script.write_bytes(b"old")
    script.chmod(0o750)
    _ = (tmp_path / "gone.txt").write_bytes(b"gone")
    done = apply_changes(tmp_path, encode_patch({
        "run.sh": (b"old", b"new"), "gone.txt": (b"gone", None), "a/b/c.txt": (None, b"made")}))
    assert done.state == "applied" and done.written == ("run.sh", "gone.txt", "a/b/c.txt")
    assert (script.read_bytes(), script.stat().st_mode & 0o777) == (b"new", 0o750)
    assert not (tmp_path / "gone.txt").exists()
    assert (tmp_path / "a/b/c.txt").read_bytes() == b"made"
    assert not list(tmp_path.rglob("*.aconsole-fix"))


def test_a_link_made_by_the_agent_brings_nothing_in(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    _ = (root / "a.py").write_text("x", encoding="utf-8")
    _ = (tmp_path / "key").write_text("private", encoding="utf-8")
    copy = WorkCopy(root, ["a.py"])
    try:
        (copy.folder / "stolen.txt").symlink_to(tmp_path / "key")
        (copy.folder / "a.py").unlink()
        (copy.folder / "a.py").symlink_to(tmp_path / "key")
        assert copy.changes() == {"a.py": None}
        assert copy.made("new.py") and not copy.made("a.py")
    finally:
        copy.close()


_AGENT = f"#!{sys.executable}" + """
import json, sys
task = sys.stdin.read()
print(json.dumps({"type": "item.completed",
                  "item": {"type": "command_execution", "aggregated_output": "x" * 300_000}}))
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message",
                  "text": "y" * 100_000 + task + str(len(sys.argv))}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 7, "output_tokens": 3}}))
"""


@pytest.mark.thread_unsafe
def test_a_long_answer_survives_and_the_task_is_not_an_argument(tmp_path: Path) -> None:
    agent = tmp_path / "codex"
    _ = agent.write_text(_AGENT, encoding="utf-8")
    agent.chmod(0o700)
    shown: list[str] = []
    answer = asyncio.run(run_agent("codex", agent, "", "the secret task", tmp_path, 30,
                                   output=lambda _kind, line: shown.append(line)))
    assert answer.ok and answer.text.endswith("the secret task9"), answer.text[-80:]
    assert (answer.tokens_in, answer.tokens_out) == (7, 3)
    assert max(map(len, shown)) == 64 * 1024
    assert "the secret task" not in " ".join(command("codex", agent, "", tmp_path))
