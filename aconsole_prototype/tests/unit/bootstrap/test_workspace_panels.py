"""Token totals and code search over the session, the project and all projects."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from workspace_rig import (  # pyright: ignore[reportImplicitRelativeImport]
    WorkspaceRig,
    rows_of,
    tokens,
)

from application.use_cases.token_usage_event import TokenUsageEvent
from contracts.browser_command_dto import SessionRefParams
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
