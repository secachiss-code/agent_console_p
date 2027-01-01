"""Token totals and code search over the session, the project and all projects."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.bootstrap.workspace_rig import (
    WorkspaceRig,
    rows_of,
    tokens,
)

from application.use_cases.token_usage_event import TokenUsageEvent
from bootstrap import browser_terminal_approvals, workspace_index_panel
from contracts.browser_command_dto import SessionRefParams
from core.errors.aconsole_error import AconsoleError
from infrastructure.agents.usage_log_dto import UsageLogKind, UsageSource
from infrastructure.index.project_indexer_dto import IndexState
from infrastructure.persistence.project_state_location import project_state_path
from infrastructure.persistence.token_usage_telemetry import insert_event

pytestmark = pytest.mark.thread_unsafe


def _event(project: str, session: str, ident: str, size: int) -> TokenUsageEvent:
    return TokenUsageEvent(
        project_id=project, tab_id=session, work_session_id=session, agent_kind="codex",
        model_name="m", source="usage_log", upstream_event_id=ident, fresh_input_tokens=size,
        cache_read_tokens=3 * size)


async def _spend(rig: WorkspaceRig, session: str, *sizes: int) -> None:
    resources = await rig.resources()
    for number, size in enumerate(sizes):
        event = _event(rig.project, session, f"{session}-{number}", size)
        _ = await resources.writer.submit(lambda connection, e=event: insert_event(connection, e))


def _saved(base: Path, project: str) -> int:
    """The same sum, read by plain SQL from the project's file."""
    path = project_state_path(base / "data" / "projects", project)
    with closing(sqlite3.connect(path)) as connection:
        row: tuple[int] = connection.execute(  # pyright: ignore[reportAny]
            """SELECT SUM(fresh_input_tokens + cache_read_tokens + cache_write_tokens
            + output_tokens) FROM token_usage_events""").fetchone()
    return row[0]


def test_session_project_and_overall_totals_match_sql(tmp_path: Path) -> None:
    async def first() -> str:
        async with WorkspaceRig(tmp_path, "alpha") as rig:
            _ = rig.profile("codex", "")
            kept, closed = [await rig.session(title, "codex") for title in ("Kept", "Closed")]
            await _spend(rig, kept, 10)
            await _spend(rig, closed, 100, 1)
            _ = await rig.space.sessions.delete(rig.who, SessionRefParams(session_id=closed))
            assert await rig.total(kept) == 40
            assert await rig.total(kept, "project") == _saved(tmp_path, rig.project) == 444
            return rig.project

    async def second(alpha: str) -> None:
        async with WorkspaceRig(tmp_path, "beta") as rig:
            session = await rig.session("Beta", "codex")
            await _spend(rig, session, 5)
            answer = await rig.panel(session, "tokens", "all")
            assert answer["notice"] == ""
            rows = rows_of(answer)
            assert rows[0]["cache_read_pct"] == 75.0
            assert [tokens(row) for row in rows] == [464, 20, 444]
            assert tokens(rows[0]) == _saved(tmp_path, alpha) + _saved(tmp_path, rig.project)

            state = project_state_path(tmp_path / "data" / "projects", alpha)
            _ = state.write_bytes(b"not a database" * 100)
            partial = await rig.panel(session, "tokens", "all")
            assert "alpha" in str(partial["notice"]) and "Partial" in str(partial["notice"])
            assert await rig.total(session, "all") == 20
            state.unlink()
            assert "no saved database" in str(
                (await rig.panel(session, "tokens", "all"))["notice"])
            assert not state.exists()

    asyncio.run(second(asyncio.run(first())))


def test_zero_is_shown_only_for_a_source_that_was_read(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("codex", "")
            session = await rig.session("Quiet", "codex")
            log = tmp_path / "quiet.jsonl"
            source = UsageSource(kind=UsageLogKind.CLAUDE_TRANSCRIPT, provider_session_id="q",
                                 session_id=session, path=str(log))
            collector = rig.space.services.usage(await rig.resources())
            assert await rig.total(session) is None
            await collector.bind(source)
            assert not await collector.sync(source)
            waiting = await rig.panel(session, "tokens", "session")
            assert waiting["data"] is None and "not written" in str(waiting["empty"])
            _ = log.write_text('{"type": "user"}\n', encoding="utf-8")
            assert await collector.sync(source)
            assert await rig.total(session) == 0
            log.unlink()
            assert not await collector.sync(source)
            lost = await rig.panel(session, "tokens", "session")
            assert "does not exist" in str(lost["empty"])

    asyncio.run(scenario())


def test_status_and_search_never_start_an_index_pass(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("codex", "")
            session = await rig.session("Index", "codex")
            _ = (rig.root / "a.py").write_text("needle = 1\n", encoding="utf-8")
            indexer = rig.space.services.indexer(await rig.resources())
            for selection in (None, "needle"):
                status = (await rig.panel(session, "index", selection))["status"]
                assert isinstance(status, dict) and status["state"] is IndexState.IDLE
            assert indexer.status.state is IndexState.IDLE

            _ = await rig.panel(session, "index", reindex=True)
            finished = await indexer.refresh()
            for _ in range(3):
                _ = await rig.panel(session, "index")
                await asyncio.sleep(0)
            # A new pass would have replaced the finished status object.
            assert indexer.status is finished and finished.files == 1
            hits = rows_of(await rig.panel(session, "index", "needle"))
            assert [hit["path"] for hit in hits] == ["a.py"]

    asyncio.run(scenario())


def test_search_in_all_projects_separates_equal_paths(tmp_path: Path) -> None:
    async def index(name: str, text: str, copies: int) -> str:
        async with WorkspaceRig(tmp_path, name) as rig:
            for number in range(copies):
                _ = (rig.root / f"f{number}.py").write_text(text, encoding="utf-8")
            status = await rig.space.services.indexer(await rig.resources()).refresh()
            assert status.files == copies
            return rig.project

    async def scenario() -> None:
        alpha = await index("alpha", "needle = 'alpha'\n", 150)
        beta = await index("beta", "needle = 'beta'\n", 2)
        async with WorkspaceRig(tmp_path, "empty") as rig:
            _ = rig.profile("codex", "")
            session = await rig.session("Search", "codex")
            answer = await rig.panel(session, "index", "needle", scope="all")
            hits = rows_of(answer)
            assert len(hits) == 100
            same = {(hit["project_id"], hit["project_name"], hit["content_snippet"])
                    for hit in hits if hit["path"] == "f0.py" and hit["line"] == 1}
            assert same == {(alpha, "alpha", "needle = 'alpha'"), (beta, "beta", "needle = 'beta'")}
            assert sum(hit["project_id"] == beta for hit in hits) == 2
            assert "empty" in str(answer["notice"]) and "not indexed" in str(answer["notice"])
            # The search changed neither the open project nor its index.
            assert rig.space.services.indexer(await rig.resources()).status.files == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Etc/GMT+12"])
def test_usage_report_adds_up_to_the_totals_and_keeps_deleted_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, zone: str,
) -> None:
    monkeypatch.setenv("TZ", zone)  # These two never share a date.

    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("codex", "")
            kept, closed = [await rig.session(title, "codex") for title in ("Kept", "Closed")]
            await _spend(rig, kept, 10, 5)
            await _spend(rig, closed, 100)
            _ = await rig.space.sessions.delete(rig.who, SessionRefParams(session_id=closed))
            for scope, requests in (("session", 2), ("project", 3), ("all", 3)):
                report = (await rig.panel(kept, "tokens", scope))["report"]
                assert isinstance(report, dict)
                rows = rows_of({"data": report["rows"]})
                spent = sum(int(str(row[key])) for row in rows
                            for key in ("fresh", "cache_read", "cache_write", "output"))
                assert spent == await rig.total(kept, scope)
                assert sum(int(str(row["requests"])) for row in rows) == requests
                assert {row["day"] for row in rows} == {report["today"]}

    asyncio.run(scenario())


def test_claude_subagents_are_read_after_the_session_was_finished(tmp_path: Path) -> None:
    def line(ident: str) -> str:
        return json.dumps({"type": "assistant", "sessionId": "c", "message": {
            "id": ident, "model": "m", "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 2}}}) + "\n"

    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("codex", "")
            session = await rig.session("Claude", "codex")
            log = tmp_path / "c.jsonl"
            _ = log.write_text(line("a"), encoding="utf-8")
            source = UsageSource(kind=UsageLogKind.CLAUDE_TRANSCRIPT, provider_session_id="c",
                                 session_id=session, path=str(log))
            collector = rig.space.services.usage(await rig.resources())
            await collector.bind(source)
            assert await collector.sync(source, final_read=True)
            nested = tmp_path / "c" / "subagents" / "deep"
            nested.mkdir(parents=True)
            _ = (nested.parent / "agent-1.jsonl").write_text(line("b"), encoding="utf-8")
            _ = (nested / "agent-2.jsonl").write_text(line("d"), encoding="utf-8")
            await collector.recover()
            await collector.recover()
            assert await rig.total(session) == 9

    asyncio.run(scenario())


def test_index_covers_documents_skips_secrets_and_finds_parts_of_words(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("codex", "")
            session = await rig.session("Index", "codex")
            for name, text in (("a.py", "def readUsagePanel():\n    pass\n"),
                               ("notes.md", "Индексация проекта\n"), ("auth.json", "{}"),
                               ("build/out.js", "readUsagePanel()"), ("broken.py", "def (")):
                path = rig.root / name
                path.parent.mkdir(exist_ok=True)
                _ = path.write_text(text, encoding="utf-8")
            indexer = rig.space.services.indexer(await rig.resources())
            indexer.watch()
            status = await indexer.refresh()
            assert (status.files, status.skipped) == (2, ("broken.py",))
            for query, found in (("readUs", "a.py"), ("UsagePan", "a.py"), ("():", "a.py"),
                                 ("индексац", "notes.md")):
                hits = rows_of(await rig.panel(session, "index", query))
                assert [hit["path"] for hit in hits] == [found], query
            found = (await rig.panel(session, "index", view="map", role="all"))["data"]
            assert isinstance(found, dict)
            languages = rows_of({"data": found["languages"]})
            assert {row["language"] for row in languages} == {"python", "markdown"}
            detail = (await rig.panel(session, "index", view="file", path="a.py"))["data"]
            assert isinstance(detail, dict) and detail["role"] == "source"
            _ = (rig.root / "a.py").write_text("def readUsagePanel():\n    return 1\n")
            _ = await indexer.refresh()
            changes = (await rig.panel(session, "index", view="changes"))["data"]
            assert isinstance(changes, dict)
            assert [row["path"] for row in rows_of({"data": changes["files"]})] == ["a.py"]
            with pytest.raises(AconsoleError):
                _ = await rig.panel(session, "index", view="file", path="../etc/passwd")

    asyncio.run(scenario())


def test_a_slow_search_does_not_hold_the_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def slow(*_: object) -> tuple[dict[str, object], ...]:
        time.sleep(0.4)
        return ({"path": "a.py", "line": 1, "content_snippet": "x", "symbol_name": ""},)

    monkeypatch.setattr(workspace_index_panel, "line_hits", slow)

    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = rig.profile("codex", "")
            session = await rig.session("Search", "codex")
            found = [asyncio.create_task(rig.panel(session, "index", "zz")) for _ in range(2)]
            longest, last = 0.0, time.monotonic()
            while not all(task.done() for task in found):
                await asyncio.sleep(0.01)
                longest, last = max(longest, time.monotonic() - last), time.monotonic()
            assert all(len(rows_of(task.result())) == 1 for task in found)
            assert longest < 0.3

    asyncio.run(scenario())


def test_the_server_of_a_failed_launch_is_stopped_before_the_daemon_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            agent = rig.approvals.register(rig.project, "s", "opencode", str(tmp_path), None, None)
            ended: list[bool] = []

            class Server:
                async def stop(self) -> None:
                    await asyncio.sleep(0.1)
                    ended.append(True)

            monkeypatch.setattr(browser_terminal_approvals, "_servers", {agent.token: Server()})
            browser_terminal_approvals.abandon(rig.approvals, agent, None, None)
            await rig.terminals.close_before(asyncio.get_running_loop().time() + 5)
            assert ended == [True]

    asyncio.run(scenario())
