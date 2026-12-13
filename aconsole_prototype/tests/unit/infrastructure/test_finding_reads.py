"""Counts, marks and parts of the list agree with a plain comparison in memory."""

from __future__ import annotations

import random
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from application.interfaces.outbound.project_state_protocol import FindingsFilter, MarkedFinding
from domain.analysis.analysis_dto import Finding
from domain.analysis.analysis_enums import SessionMark
from domain.analysis.session_comparison import fingerprint
from domain.quality.finding_enums import FindingSeverity
from infrastructure.persistence.finding_reads import FindingsList, file_findings, read_findings
from infrastructure.persistence.migrations.state.upgrade import upgrade
from infrastructure.persistence.project_connection import open_project_writer
from infrastructure.persistence.session_marks import find_baseline
from infrastructure.persistence.state_fact_reads import compare_session, count_findings

pytestmark = pytest.mark.thread_unsafe

type Scope = tuple[str, str]
type Reports = dict[Scope, tuple[Finding, ...]]
_RANK = {"info": 0, "warning": 1, "error": 2}
_PATHS = ("a.py", "pkg/a.py", "pkg/b.py", "pkg-x/c.py", "pkg/sub/d.py")


def _findings(dice: random.Random, paths: tuple[str, ...]) -> tuple[Finding, ...]:
    found: list[Finding] = []
    for _ in range(dice.randrange(5)):
        path, rule, text = dice.choice(paths), dice.choice("RS"), dice.choice("xy")
        found.append(Finding(
            rule, dice.choice(list(FindingSeverity)), path, dice.randrange(1, 4), 1,
            f"message {dice.random()}", fingerprint(rule, path, text)))
    return tuple(found)


def _save(connection: sqlite3.Connection, key: str, found: tuple[Finding, ...]) -> None:
    connection.execute("INSERT INTO analysis_results VALUES (?, 'run')", (key,)).close()
    connection.executemany(
        "INSERT INTO analysis_findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(key, number, item.rule, item.severity, item.path, item.line, item.column,
          item.message, item.fingerprint) for number, item in enumerate(found)]).close()


def _expected(
    now: Reports, then: dict[Scope, tuple[Finding, ...] | None], tools: dict[str, bool],
) -> dict[str, SessionMark]:
    """Marks by message: one multiset of severities for every check and fingerprint."""
    saved: defaultdict[tuple[str, str], list[int]] = defaultdict(list)
    for (check, _), found in then.items():
        for item in found or ():
            saved[check, item.fingerprint].append(_RANK[item.severity])
    marks: dict[str, SessionMark] = {}
    groups: defaultdict[tuple[str, str], list[Finding]] = defaultdict(list)
    for (check, scope), found in now.items():
        comparable = tools[check] and (
            then[check, scope] is not None if (check, scope) in then else scope != "")
        for item in found:
            if comparable:
                groups[check, item.fingerprint].append(item)
            else:
                marks[item.message] = SessionMark.NO_BASE
    for key, items in groups.items():
        ranks = sorted(saved[key], reverse=True)
        items.sort(key=lambda item: (-_RANK[item.severity], item.line))
        for place, item in enumerate(items):
            marks[item.message] = (
                SessionMark.NEW if place >= len(ranks)
                else SessionMark.WORSE if _RANK[item.severity] > ranks[place]
                else SessionMark.KNOWN)
    return marks


def _pages(connection: sqlite3.Connection, chosen: FindingsFilter) -> list[MarkedFinding]:
    """Read the whole list in parts of three."""
    base = find_baseline(connection, "ses")
    items: list[MarkedFinding] = []
    seen: list[FindingsList] = []
    while not seen or len(items) < seen[0].total:
        part = read_findings(connection, base, chosen, items[-1].position if items else None, 3)
        assert part.items or not part.total
        seen.append(part)
        items.extend(part.items)
    assert len({(part.version, part.total) for part in seen}) == 1
    return items


@pytest.mark.parametrize("seed", range(25))
def test_marks_and_parts_agree_with_a_plain_comparison(tmp_path: Path, seed: int) -> None:
    dice = random.Random(seed)
    database = tmp_path / "state.db"
    upgrade(database)
    connection = open_project_writer(database)
    connection.execute("PRAGMA foreign_keys = OFF").close()
    connection.execute("INSERT INTO session_baselines VALUES ('ses', 3, 4)").close()
    tools = {"files": dice.random() < 0.8, "whole": dice.random() < 0.8}
    scopes: list[tuple[Scope, tuple[str, ...]]] = [
        *((("files", path), (path,)) for path in _PATHS), (("whole", ""), _PATHS)]
    now: Reports = {}
    then: dict[Scope, tuple[Finding, ...] | None] = {}
    for check, same in tools.items():
        connection.execute("INSERT INTO session_baseline_checks VALUES ('ses', 'ext', ?, ?)",
                           (check, "tool" if same else "other")).close()
    for (check, scope), paths in scopes:
        kind = dice.choice(("same", "changed", "changed", "added", "unchecked", "gone"))
        key = f"{check}:{scope}"
        if kind != "gone":
            now[check, scope] = _findings(dice, paths)
            _save(connection, key, now[check, scope])
            connection.execute(
                "INSERT INTO analysis_targets VALUES ('ext', ?, ?, ?, 'tool', 'fresh', 'run')",
                (check, scope, key)).close()
        if kind != "added":
            before = None if kind == "unchecked" else _findings(dice, paths)
            base_key = None if kind == "unchecked" else f"old:{key}"
            if kind == "same":
                before, base_key = now[check, scope], key
            elif before is not None:
                _save(connection, f"old:{key}", before)
            then[check, scope] = before
            connection.execute("INSERT INTO session_baseline_scopes VALUES ('ses', 'ext', ?, ?, ?)",
                               (check, scope, base_key)).close()

    expected = _expected(now, then, tools)
    every = [item for found in now.values() for item in found]
    for chosen in (
        FindingsFilter(), FindingsFilter(appeared=True), FindingsFilter(path="pkg"),
        FindingsFilter(path="a.py", appeared=True), FindingsFilter(rule="R", severity="error"),
        FindingsFilter(path="pkg/sub", rule="S"), FindingsFilter(severity="error", appeared=True),
    ):
        items = _pages(connection, chosen)
        places = [(item.item.finding.path, item.item.finding.line, item.item.finding.rule)
                  for item in items]
        assert places == sorted(places)
        assert {item.item.finding.message: item.mark for item in items} == {
            item.message: expected[item.message] for item in every
            if (chosen.path in ("", item.path) or item.path.startswith(f"{chosen.path}/"))
            and chosen.rule in ("", item.rule) and chosen.severity in ("", item.severity)
            and (not chosen.appeared or expected[item.message] in ("new", "worse"))}
        assert len(items) == len({item.position for item in items})

    facts = compare_session(connection, "ses")
    marks = Counter((expected[item.message], item.severity) for item in every)
    assert {key: count for key, count in facts.appeared.items() if count} == {
        severity: count for severity in FindingSeverity
        if (count := marks[SessionMark.NEW, severity]
                     + marks[SessionMark.WORSE, severity])}
    assert facts.without_base == sum(mark == "no_base" for mark in expected.values())
    assert count_findings(connection) == Counter(item.severity for item in every)
    for path in _PATHS:
        found = file_findings(connection, find_baseline(connection, "ses"), path, 100)
        assert {item.item.finding.message: item.mark for item in found} == {
            item.message: expected[item.message] for item in every if item.path == path}
    connection.close()


def test_the_version_names_exactly_the_filtered_list(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    upgrade(database)
    connection = open_project_writer(database)
    connection.execute("PRAGMA foreign_keys = OFF").close()

    def report(path: str, key: str, *rules: str) -> None:
        _save(connection, key, tuple(Finding(
            rule, FindingSeverity.ERROR, path, 1, 1, "text", rule + path) for rule in rules))
        connection.execute("""INSERT OR REPLACE INTO analysis_targets
            VALUES ('ext', 'scan', ?, ?, 'tool', 'fresh', 'run')""", (path, key)).close()

    def version(path: str) -> str:
        return read_findings(connection, None, FindingsFilter(path=path), None, 1).version

    report("a/x.py", "one", "R")
    report("b/y.py", "two", "R")
    first, second, every = version("a"), version("b"), version("")
    report("a/z.py", "three")
    assert (version("a"), version("")) == (first, every)
    report("a/x.py", "four", "S")
    assert version("a") != first
    assert version("b") == second
    assert version("") != every
    connection.close()
