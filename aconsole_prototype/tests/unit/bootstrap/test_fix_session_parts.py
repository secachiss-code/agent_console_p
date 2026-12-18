"""Parts of the visible fix session: snippet, event log, model lists, prompt and launch."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from bootstrap.finding_snippet import read_snippet
from bootstrap.fix_launch import FixLaunches
from bootstrap.fix_prompt import build_prompt, module_section, project_section
from contracts.finding_fix_dto import FixTarget
from contracts.finding_group_dto import SnippetQuery
from contracts.project_state_dto import LinkItem, SymbolItem
from infrastructure.agents.cli_models import parse_opencode
from infrastructure.agents.headless_fix import merge, opencode_config
from infrastructure.persistence.fix_event_log import FixEventLog, redact

pytestmark = pytest.mark.thread_unsafe


def test_a_snippet_marks_the_line_only_for_the_indexed_bytes(tmp_path: Path) -> None:
    data = b"".join(f"line {number}\n".encode() for number in range(1, 31))
    _ = (tmp_path / "a.py").write_bytes(data)
    indexed = hashlib.sha256(data).hexdigest()
    same = read_snippet(tmp_path, "a.py", SnippetQuery(path="a.py", line=10, around=2),
                        (indexed, "parsed"))
    assert (same.state, same.first_line, same.target) == ("ok", 8, 10)
    assert same.lines == ("line 8", "line 9", "line 10", "line 11", "line 12")
    moved = read_snippet(tmp_path, "a.py", SnippetQuery(path="a.py", line=10), ("old", "parsed"))
    assert (moved.state, moved.target) == ("changed", 0) and moved.reason
    assert read_snippet(tmp_path, "a.py", SnippetQuery(path="a.py", line=99),
                        (indexed, "parsed")).state == "range"
    assert read_snippet(tmp_path, "b.py", SnippetQuery(path="b.py", line=1),
                        ("x", "parsed")).state == "missing"
    assert read_snippet(tmp_path, "a.py", SnippetQuery(path="a.py", line=1),
                        None).state == "missing"
    assert read_snippet(tmp_path, "a.py", SnippetQuery(path="a.py", line=1),
                        (indexed, "too_large")).state == "unread"


def test_the_event_log_numbers_hides_secrets_and_reads_on(tmp_path: Path) -> None:
    log = FixEventLog(tmp_path)
    assert log.add("fix_a_1", "stage", "Проверка") == 1
    assert log.add("fix_a_1", "out", "Authorization: Bearer abcdefghijklmnopqrstu") == 2
    assert log.add("fix_a_1", "err", "plain") == 3
    assert log.add("../x", "out", "no") == 0
    found, more = log.read("fix_a_1", 1, 1)
    assert ([event.seq for event in found], more) == ([2], True)
    assert "abcdefghijklmnop" not in found[0].text
    again = FixEventLog(tmp_path)
    assert again.add("fix_a_1", "note", "after a restart") == 4
    assert [event.seq for event in again.read("fix_a_1", 0, 10)[0]] == [1, 2, 3, 4]
    assert "sk-" not in redact("key sk-ant-api03-abcdefghijklmnop")


def test_opencode_models_are_read_from_its_listing() -> None:
    models = parse_opencode("Loading...\nopencode/grok-code\nanthropic/claude-x-5\nnot a model\n")
    assert [(model.model_id, model.provider) for model in models] == [
        ("opencode/grok-code", "opencode"), ("anthropic/claude-x-5", "anthropic")]


def test_opencode_config_keeps_every_model_and_the_permissions() -> None:
    cache: dict[str, object] = {"provider": {"p": {"models": {"a": {"options": {"ttl": "1h"}}}}}}
    other: dict[str, object] = {"provider": {"p": {"models": {"b": {"options": {"ttl": "5m"}}}}}}
    merged = merge(cache, other)
    assert merged == {"provider": {"p": {"models": {"a": {"options": {"ttl": "1h"}},
                                                     "b": {"options": {"ttl": "5m"}}}}}}
    assert '"bash": "deny"' in opencode_config(merged) and '"ttl": "1h"' in opencode_config(merged)


def test_the_prompt_starts_the_same_for_two_findings_of_one_file(tmp_path: Path) -> None:
    _ = (tmp_path / "a.py").write_text("x = 1\ny = 2\nz = 3\n")
    symbols = (SymbolItem(name="f", kind="function", line_start=1, line_end=3),)
    links = (LinkItem(direction="out", kind="import", path="b.py"),)
    project = project_section(["src/a.py", "tests/t.py", "a.py"])
    module = module_section("a.py", links, symbols)

    def target(line: int) -> FixTarget:
        return FixTarget(extension_id="ruff", check_id="lint", rule="F841", path="a.py",
                         line=line, message="unused")

    first = build_prompt(target(1), tmp_path, 1, symbols, project, module)
    second = build_prompt(target(2), tmp_path, 2, symbols, project, module)
    assert first.stable == second.stable and first.tail != second.tail
    assert first.text.startswith(first.stable)
    assert "src, tests" in first.stable and "b.py" in first.stable
    assert first.info("p", 1, 0).stable_hash == second.info("p", 0, 1).stable_hash


def test_a_fix_launch_without_policy_says_so() -> None:
    launches = FixLaunches(lambda _session: None)
    assert launches.cached("b", "k", lambda: "built") == "built"
    assert (launches.hits, launches.misses) == (0, 1)
