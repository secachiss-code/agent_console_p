"""K01: two concept editors share one CAS-protected revision history.

The test uses state revision 0004, the real project writer and read pool, and
the K01 use case over the SQLite concept unit of work. Revision 1 is created
first. Two editors then save with ``expected_revision=1``; exactly one commits
revision 2 and the other receives ``CONCEPT_REVISION_CONFLICT``. Repeating the
race at ``expected=2`` yields exactly one revision 3. The earlier revisions and
a neighbouring concept remain unchanged.

Two additional checks cover the card's boundaries: a path-like slug is refused
before the unit of work is called, and a forced failure while advancing the
head rolls back the revision row inserted in the same transaction.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast, override

import pytest

from application.use_cases.save_concept_revision import (
    ConceptBody,
    ConceptRevision,
    ConceptRevisionUnitOfWork,
    ConceptSource,
    SaveConceptRevision,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.persistence.concept_revision_store import (
    SqliteConceptRevisionUnitOfWork,
)
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_k01"
_OTHER_PROJECT = "prj_k01_other"
_SLUG = "index-strategy"
_NEIGHBOUR = "parser-baseline"
_NOW_MS = 1_700_000_000_000

_BODY = ConceptBody(
    title="Index Strategy",
    summary="Baseline concept",
    markdown_content="Revision one text.",
    sources=(
        {"title": "SQLite WAL", "url": "https://sqlite.org/wal.html"},
        ConceptSource(url="https://example.test/parser", title="Parser baseline"),
    ),
    research_mode="manual",
    author_role="human",
)


@dataclass(frozen=True, slots=True)
class _Rig:
    writer: SqliteWriterThread
    reads: SqliteReadPool
    uow: SqliteConceptRevisionUnitOfWork
    use_case: SaveConceptRevision


class _CountingUow(ConceptRevisionUnitOfWork):
    """A unit of work that proves a rejected slug never reaches I/O."""

    def __init__(self) -> None:
        self.calls: int = 0

    @property
    @override
    def project_id(self) -> str:
        return _PROJECT

    @override
    async def append_revision(
        self,
        slug: str,
        expected_revision: int,
        body: ConceptBody,
    ) -> ConceptRevision:
        self.calls += 1
        raise AssertionError(
            f"append_revision must not be called for {slug!r} at {expected_revision}",
        )


@pytest.mark.thread_unsafe
def test_expected_one_race_commits_one_revision_and_keeps_history(
    tmp_path: Path,
) -> None:
    asyncio.run(_expected_one_race(tmp_path))


@pytest.mark.thread_unsafe
def test_failed_head_shift_rolls_back_the_inserted_body(tmp_path: Path) -> None:
    asyncio.run(_failed_head_shift(tmp_path))


@pytest.mark.thread_unsafe
def test_path_slug_is_rejected_before_io(tmp_path: Path) -> None:
    asyncio.run(_path_slug(tmp_path))


async def _expected_one_race(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        first = await rig.use_case.execute(_PROJECT, _SLUG, 0, _BODY)
        assert first.revision_num == 1
        assert first.slug == _SLUG
        assert first.revision == 1
        assert first.markdown_content == _BODY.markdown_content
        assert first.status == "verified"
        assert await rig.uow.read_head(_SLUG) == 1

        neighbour_body = replace(
            _BODY,
            title="Parser Baseline",
            summary="Neighbour concept",
            markdown_content="Parser baseline text.",
        )
        neighbour = await rig.use_case.execute(
            _PROJECT,
            _NEIGHBOUR,
            0,
            neighbour_body,
        )
        assert neighbour.revision_num == 1

        # expected=0 creates; a second create for the same slug is a conflict.
        with pytest.raises(AconsoleError) as create_conflict:
            _ = await rig.use_case.execute(_PROJECT, _SLUG, 0, _BODY)
        assert create_conflict.value.code == ErrorCode.CONCEPT_REVISION_CONFLICT
        assert create_conflict.value.details["current_revision"] == 1

        left = replace(
            _BODY,
            summary="Left editor",
            markdown_content="Revision two from the left editor.",
        )
        right = replace(
            _BODY,
            summary="Right editor",
            markdown_content="Revision two from the right editor.",
        )
        race = await asyncio.gather(
            rig.use_case.execute(_PROJECT, _SLUG, 1, left),
            rig.use_case.execute(_PROJECT, _SLUG, 1, right),
            return_exceptions=True,
        )
        winner, loser = _one_winner_and_one_conflict(race)
        assert winner.revision_num == 2
        assert winner.markdown_content in (
            left.markdown_content,
            right.markdown_content,
        )
        assert loser.details["expected_revision"] == 1
        assert loser.details["current_revision"] == 2

        after_two = await rig.uow.read_history(_SLUG)
        assert [revision.revision_num for revision in after_two] == [1, 2]
        assert after_two[0].markdown_content == _BODY.markdown_content
        assert after_two[1].markdown_content == winner.markdown_content
        assert after_two[1].revision_id == winner.revision_id
        assert await rig.uow.read_head(_SLUG) == 2

        left_three = replace(
            _BODY,
            summary="Left editor three",
            markdown_content="Revision three from the left editor.",
        )
        right_three = replace(
            _BODY,
            summary="Right editor three",
            markdown_content="Revision three from the right editor.",
        )
        race_three = await asyncio.gather(
            rig.use_case.execute(_PROJECT, _SLUG, 2, left_three),
            rig.use_case.execute(_PROJECT, _SLUG, 2, right_three),
            return_exceptions=True,
        )
        winner_three, loser_three = _one_winner_and_one_conflict(race_three)
        assert winner_three.revision_num == 3
        assert loser_three.details["expected_revision"] == 2
        assert loser_three.details["current_revision"] == 3

        history = await rig.uow.read_history(_SLUG)
        assert [revision.revision_num for revision in history] == [1, 2, 3]
        assert history[0].markdown_content == _BODY.markdown_content
        assert history[1].markdown_content == winner.markdown_content
        assert history[2].markdown_content == winner_three.markdown_content
        assert [revision.revision_id for revision in history] == list(
            dict.fromkeys(revision.revision_id for revision in history),
        )
        assert await rig.uow.read_head(_SLUG) == 3

        neighbour_history = await rig.uow.read_history(_NEIGHBOUR)
        assert [revision.revision_num for revision in neighbour_history] == [1]
        assert neighbour_history[0].markdown_content == neighbour_body.markdown_content
        assert neighbour_history[0].revision_id == neighbour.revision_id

        # A unit of work scoped to another project cannot touch this slug.
        foreign = SqliteConceptRevisionUnitOfWork(
            _OTHER_PROJECT,
            rig.writer,
            rig.reads,
            clock_ms=lambda: _NOW_MS + 10,
        )
        with pytest.raises(AconsoleError) as foreign_error:
            _ = await SaveConceptRevision(foreign).execute(
                _OTHER_PROJECT,
                _SLUG,
                3,
                replace(_BODY, markdown_content="Foreign write."),
            )
        assert foreign_error.value.code == ErrorCode.SCOPE_VIOLATION
        assert await rig.uow.read_head(_SLUG) == 3
    finally:
        await _close(rig)


async def _failed_head_shift(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        created = await rig.use_case.execute(_PROJECT, "rollback-target", 0, _BODY)
        assert created.revision_num == 1

        await rig.writer.submit(lambda connection: _execute(connection, _FAIL_HEAD_TRIGGER))
        attempted = replace(
            _BODY,
            summary="Must roll back",
            markdown_content="This body must not survive a failed head shift.",
        )
        with pytest.raises(sqlite3.IntegrityError):
            _ = await rig.use_case.execute(_PROJECT, "rollback-target", 1, attempted)
        await rig.writer.submit(
            lambda connection: _execute(
                connection,
                "DROP TRIGGER trg_k01_fail_head",
            ),
        )

        assert await rig.uow.read_head("rollback-target") == 1
        history = await rig.uow.read_history("rollback-target")
        assert [revision.revision_num for revision in history] == [1]
        assert history[0].revision_id == created.revision_id
        assert history[0].markdown_content == _BODY.markdown_content
        assert all(revision.markdown_content != attempted.markdown_content for revision in history)
    finally:
        await _close(rig)


async def _path_slug(tmp_path: Path) -> None:
    counting = _CountingUow()
    with pytest.raises(AconsoleError) as before_io:
        _ = await SaveConceptRevision(counting).execute(
            _PROJECT,
            "../outside",
            0,
            _BODY,
        )
    assert before_io.value.code == ErrorCode.SCOPE_VIOLATION
    assert counting.calls == 0

    rig = await _open(tmp_path)
    try:
        with pytest.raises(AconsoleError) as real:
            _ = await rig.use_case.execute(_PROJECT, "../outside", 0, _BODY)
        assert real.value.code == ErrorCode.SCOPE_VIOLATION
        assert _scalar(rig.reads, "SELECT COUNT(*) FROM concept_documents") == 0
        assert _scalar(rig.reads, "SELECT COUNT(*) FROM concept_revisions") == 0
    finally:
        await _close(rig)


async def _open(tmp_path: Path) -> _Rig:
    state_path = tmp_path / "state.db"
    _ = await asyncio.to_thread(upgrade, state_path, "0004")
    writer = SqliteWriterThread(state_path, connect=open_project_writer)
    writer.start()

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    _ = await writer.submit(ping)
    reads = SqliteReadPool(state_path, size=2, connect=open_project_reader)
    uow = SqliteConceptRevisionUnitOfWork(
        _PROJECT,
        writer,
        reads,
        clock_ms=lambda: _NOW_MS,
    )
    return _Rig(
        writer=writer,
        reads=reads,
        uow=uow,
        use_case=SaveConceptRevision(uow),
    )


async def _close(rig: _Rig) -> None:
    rig.reads.close()
    await rig.writer.aclose()


def _one_winner_and_one_conflict(
    outcomes: Sequence[object],
) -> tuple[ConceptRevision, AconsoleError]:
    winners = [item for item in outcomes if isinstance(item, ConceptRevision)]
    conflicts = [item for item in outcomes if isinstance(item, AconsoleError)]
    assert len(winners) == 1, outcomes
    assert len(conflicts) == 1, outcomes
    return winners[0], conflicts[0]


def _execute(connection: sqlite3.Connection, sql: str) -> None:
    connection.execute(sql).close()


def _scalar(reads: SqliteReadPool, sql: str) -> object:
    with reads.connection() as connection:
        cursor = connection.execute(sql)
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    if not isinstance(raw, tuple) or not raw:
        raise AssertionError("expected one scalar row")
    return cast(object, raw[0])


_FAIL_HEAD_TRIGGER = """
CREATE TRIGGER trg_k01_fail_head
BEFORE UPDATE OF current_revision ON concept_documents
WHEN OLD.slug = 'rollback-target'
BEGIN
    SELECT RAISE(ABORT, 'simulated head shift failure');
END
""".strip()
