"""G5 research gate: concept CAS, one job, import, cache, provider, cursors.

The route uses one temporary project state database and a local fake HTTP
provider. It creates a concept revision through K01, races two editors at the
same expected head, submits one manual K04 job and imports its result through
K05, then repeats a K04 request across a worker restart and polls the D22 row
through K06. A second job receives a 403 from K08 and becomes
``action_required``. Exact K02 cache lookup is checked before any provider
call. K09 reads the same tail twice until ACK and then proves that the
Perplexity and ChatGPT cursors are independent. K07 switches the L2 profile
under a critical quota after that ACK and keeps the published cursors.

The fake provider transcript is inspected byte-for-byte: only the redacted
context leaves the application boundary. ``socket.socket.connect`` is patched
to fail, so the stand cannot reach a real host. Provenance ids and cursor
values are written to ``G5_EVIDENCE_DIR/provenance.json`` when that variable
is set, otherwise beside the test's temporary state database.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, TypeGuard

import pytest

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.concept_source import ConceptSource
from application.use_cases.poll_research_job import PollResearchJob, ResearchState
from application.use_cases.read_provider_delta import ReadProviderDelta
from application.use_cases.read_provider_delta_dto import ProviderMessage
from application.use_cases.read_research_cache import (
    ReadResearchCache,
    ResearchQuery,
    request_hash,
)
from application.use_cases.route_model_profile import (
    ModelProfile,
    NodeLevel,
    ProviderCursor,
    choose,
)
from application.use_cases.save_concept_revision import SaveConceptRevision
from application.use_cases.submit_research import (
    JobRef,
    ResearchRequest,
    ResearchTask,
    SubmissionDiagnostics,
    SubmitResearch,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from domain.enums.domain_enums import JobKind, JobStatus
from domain.policies.quota_policy import QuotaPolicy
from domain.policies.quota_window_state import QuotaWindowState
from infrastructure.research.api_research_provider import (
    ApiResearchProvider,
    HttpRequest,
    HttpResponse,
)
from infrastructure.research.manual_research_dto import SourceRef

if TYPE_CHECKING:
    from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
    from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_g5_research"
_OTHER_PROJECT = "prj_g5_other"
_SLUG = "g5-research-route"
_SESSION = "ses_g5_research"
_API_URL = "http://127.0.0.1:9/g5-research"
_NOW_MS = 1_700_000_000_000
_SAFE_PROMPT = "Summarize the index strategy for the release gate."
_SECRET_TOKEN = "sk-g5-fixture-secret-1234567890"
_CONFIG_SECRET = "fixture-g5-config-secret-42"
_MANUAL_BODY = "# Index Strategy\n\nUse covering indexes for the hot predicate."
_MANUAL_SOURCES = (
    SourceRef(url="https://sqlite.org/queryplanner.html", title="Query planner"),
    SourceRef(url="https://example.test/covering-index", title="Covering index"),
)
_ANSWER_BODY = '{"answer":"The covering index is the right choice.","sources":["https://sqlite.org/queryplanner.html"]}'
_COUNT_JOBS_BY_REF = "SELECT COUNT(*) FROM async_jobs WHERE ref_id = ?"
_COUNT_REPLAYS = (
    "SELECT COUNT(*) FROM operation_replays WHERE operation = 'research.submit' AND request_id = ?"
)
_SELECT_RESULT = "SELECT result_json FROM async_jobs WHERE job_id = ?"
_SELECT_MESSAGES = " ".join(
    (
        "SELECT msg_id, session_id, provider, role, compact_summary,",
        "created_at_epoch_ms FROM session_messages",
        "WHERE session_id = ?",
        "ORDER BY created_at_epoch_ms, msg_id",
    )
)
_SELECT_CURSOR = " ".join(
    (
        "SELECT last_synced_local_msg_id FROM obscura_remote_threads",
        "WHERE local_session_id = ? AND provider = ?",
    )
)
_ADVANCE_CURSOR = " ".join(
    (
        "UPDATE obscura_remote_threads",
        "SET last_synced_local_msg_id = ?, updated_at_epoch_ms = ?",
        "WHERE local_session_id = ? AND provider = ?",
        "AND last_synced_local_msg_id IS ?",
    )
)
_INSERT_CACHE = " ".join(
    (
        "INSERT INTO search_cache (",
        "request_hash, query_text, focus_mode, response_markdown, sources_json,",
        "created_at_epoch_ms, ttl_seconds) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_INSERT_MESSAGE = " ".join(
    (
        "INSERT INTO session_messages (",
        "msg_id, session_id, parent_msg_id, role, provider, compact_summary,",
        "created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_INSERT_CURSOR = " ".join(
    (
        "INSERT INTO obscura_remote_threads (",
        "local_session_id, provider, remote_conversation_id,",
        "last_synced_local_msg_id, turn_count, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?)",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    project_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.project_ids:
            object.__setattr__(self, "project_ids", frozenset({self.project_id}))


@dataclass
class _FakeHttp:
    """A local provider transcript; no external client is involved."""

    responses: list[object]
    requests: list[HttpRequest] = field(default_factory=list)

    async def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("provider was called more times than the fixture allows")
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        if not isinstance(response, HttpResponse):
            raise AssertionError("fixture returned an unknown provider response")
        return response


@dataclass
class _Worker:
    """Claim one D22 task, run K08, and store the outcome before returning."""

    project_id: str
    writer: SqliteWriterThread
    provider: ApiResearchProvider
    tasks: list[str] = field(default_factory=list)
    stopped: bool = False

    def stop(self) -> None:
        self.stopped = True

    async def enqueue(self, task: ResearchTask) -> None:
        if self.stopped:
            raise AssertionError(f"stopped worker received job {task.job_id}")
        from infrastructure.persistence.job_repository import JobRepository

        self.tasks.append(task.job_id)
        claimed = await JobRepository().claim_next_async(
            self.writer,
            self.project_id,
            JobKind.PERPLEXITY_DEEP,
            _now_ms(),
        )
        if claimed is None or claimed.job_id != task.job_id:
            raise AssertionError("worker did not claim the submitted task")
        outcome = await self.provider.run(
            task.request,
            deadline=time.monotonic() + 30.0,
        )
        completed = await JobRepository().complete_async(
            self.writer,
            self.project_id,
            task.job_id,
            outcome.to_job_outcome(),
            _now_ms(),
        )
        if completed is None or completed.job_id != task.job_id:
            raise AssertionError("worker could not complete the claimed task")


@dataclass
class _Diagnostics:
    events: list[SubmissionDiagnostics] = field(default_factory=list)

    def record(self, event: SubmissionDiagnostics) -> None:
        self.events.append(event)


@dataclass(frozen=True, slots=True)
class _Db:
    state: Path
    writer: SqliteWriterThread
    reads: SqliteReadPool


@dataclass(frozen=True, slots=True)
class _SqliteDeltaReader:
    """Read provider messages after one cursor from the real state database."""

    project_id: str
    reads: SqliteReadPool

    def read_after(
        self,
        session_id: str,
        provider_cursor: ProviderCursor | None,
    ) -> Sequence[ProviderMessage]:
        with self.reads.connection() as connection:
            cursor = connection.execute(_SELECT_MESSAGES, (session_id,))
            try:
                raw = cursor.fetchall()
            finally:
                cursor.close()
        messages = _provider_messages(raw, session_id)
        if provider_cursor is None:
            return messages
        selected = [
            message for message in messages if message.provider_id == provider_cursor.provider_id
        ]
        anchor = next(
            (
                position
                for position, message in enumerate(selected)
                if message.cursor == provider_cursor.cursor
            ),
            None,
        )
        if anchor is None:
            return ()
        return selected[anchor + 1 :]


@dataclass(slots=True)
class _SqliteCursorStore:
    """Compare-and-set one cursor per session and provider in state.db."""

    project_id: str
    writer: SqliteWriterThread
    reads: SqliteReadPool
    sessions: Mapping[str, str]

    def session_project(self, session_id: str) -> str | None:
        return self.sessions.get(session_id)

    def read_cursor(self, session_id: str, provider_id: str) -> str | None:
        with self.reads.connection() as connection:
            cursor = connection.execute(_SELECT_CURSOR, (session_id, provider_id))
            try:
                raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            finally:
                cursor.close()
        if not _is_row(raw) or len(raw) != 1:
            return None
        value = raw[0]
        return value if isinstance(value, str) else None

    async def advance_cursor(
        self,
        session_id: str,
        provider_id: str,
        expected: str | None,
        next_cursor: str,
    ) -> bool:
        return await self.writer.submit(
            lambda connection: _advance_cursor(
                connection,
                session_id,
                provider_id,
                expected,
                next_cursor,
            ),
        )


@pytest.mark.thread_unsafe
def test_g5_research_route_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket.socket, "connect", _blocked_connect)
    monkeypatch.setattr(socket, "create_connection", _blocked_create_connection)
    asyncio.run(_route(tmp_path))


async def _route(tmp_path: Path) -> None:
    from infrastructure.persistence.concept_revision_store import (
        SqliteConceptRevisionUnitOfWork,
    )
    from infrastructure.persistence.research_cache_store import SqliteResearchCacheStore
    from infrastructure.persistence.research_job_reader import SqliteResearchJobReader
    from infrastructure.persistence.research_job_store import SqliteResearchJobUnitOfWork
    from infrastructure.research.manual_research_provider import ManualResearchProvider

    state = tmp_path / "state" / "project-a.db"
    state.parent.mkdir(parents=True)
    db = await _open_db(state)
    other_state = tmp_path / "other" / "project-b.db"
    other_state.parent.mkdir(parents=True)
    other = await _open_db(other_state)
    principal = _Principal(_PROJECT)
    diagnostics = _Diagnostics()
    http = _FakeHttp(
        [
            HttpResponse(200, _ANSWER_BODY),
            HttpResponse(403),
        ]
    )
    provider = ApiResearchProvider(http, url=_API_URL)
    try:
        revisions = SqliteConceptRevisionUnitOfWork(
            _PROJECT,
            db.writer,
            db.reads,
            clock_ms=lambda: _NOW_MS,
        )
        save = SaveConceptRevision(revisions)
        first = await save.execute(
            _PROJECT,
            _SLUG,
            0,
            _concept_body("Baseline", "Revision one.", "manual"),
        )
        assert first.revision_num == 1
        assert first.project_id == _PROJECT
        assert first.slug == _SLUG
        assert await revisions.read_head(_SLUG) == 1

        race = await asyncio.gather(
            save.execute(
                _PROJECT,
                _SLUG,
                1,
                _concept_body("Left editor", "Revision two from the left editor.", "manual"),
            ),
            save.execute(
                _PROJECT,
                _SLUG,
                1,
                _concept_body("Right editor", "Revision two from the right editor.", "manual"),
            ),
            return_exceptions=True,
        )
        winner, conflict = _race_outcome(race)
        assert winner.revision_num == 2
        assert conflict.code == ErrorCode.CONCEPT_REVISION_CONFLICT
        assert conflict.details["expected_revision"] == 1
        assert conflict.details["current_revision"] == 2
        assert await revisions.read_head(_SLUG) == 2

        submit = SubmitResearch(
            SqliteResearchJobUnitOfWork(_PROJECT, db.writer),
            diagnostics=diagnostics,
        )
        manual_ref = await submit.submit(
            principal,
            "req_g5_manual_import",
            ResearchRequest(
                fields=("Import the reviewed manual research result.",),
                mode="manual",
            ),
        )
        assert isinstance(manual_ref, JobRef)
        assert manual_ref.created is True
        assert await _job_status(db.reads, manual_ref.job_id) is JobStatus.QUEUED

        manual = ManualResearchProvider(_PROJECT, db.writer)
        imported = await manual.import_result(
            manual_ref.job_id,
            _MANUAL_BODY,
            _MANUAL_SOURCES,
            slug=_SLUG,
            expected_revision=2,
        )
        assert imported.status == "complete"
        assert imported.job_status is JobStatus.SUCCEEDED
        assert imported.reused is False
        assert imported.revision_num == 3
        assert imported.revision_id
        assert imported.sources == _MANUAL_SOURCES

        repeated_import = await manual.import_result(
            manual_ref.job_id,
            _MANUAL_BODY,
            _MANUAL_SOURCES,
            slug=_SLUG,
            expected_revision=2,
        )
        assert repeated_import.reused is True
        assert repeated_import.revision_id == imported.revision_id
        assert repeated_import.revision_num == imported.revision_num

        history = await revisions.read_history(_SLUG)
        assert [revision.revision_num for revision in history] == [1, 2, 3]
        assert len({revision.revision_id for revision in history}) == 3
        assert history[0].revision_id == first.revision_id
        assert history[1].revision_id == winner.revision_id
        assert history[2].revision_id == imported.revision_id
        assert history[2].markdown_content == _MANUAL_BODY
        assert tuple(_source_url(source) for source in history[2].sources) == tuple(
            source.url for source in _MANUAL_SOURCES
        )
        assert await revisions.read_head(_SLUG) == 3

        with pytest.raises(AconsoleError) as stale_error:
            _ = await save.execute(
                _PROJECT,
                _SLUG,
                1,
                _concept_body("Stale editor", "This body must not be stored.", "manual"),
            )
        assert stale_error.value.code == ErrorCode.CONCEPT_REVISION_CONFLICT
        assert stale_error.value.details["current_revision"] == 3
        assert await revisions.read_head(_SLUG) == 3

        cache_query = ResearchQuery(
            text="  Index   Strategy\n for large tables ",
            mode="perplexity_concept",
            focus="internet",
        )
        equivalent = ResearchQuery(
            text="Index Strategy for large tables",
            mode="perplexity_concept",
            focus="internet",
        )
        cache_key = request_hash(_PROJECT, cache_query)
        await db.writer.submit(
            lambda connection: _insert_cache(
                connection,
                cache_key,
                equivalent.query_text,
                equivalent.focus,
                _MANUAL_BODY,
                JsonSerializer.dumps(
                    [{"url": source.url, "title": source.title} for source in _MANUAL_SOURCES],
                ),
            ),
        )
        cache = ReadResearchCache(SqliteResearchCacheStore(_PROJECT, db.reads))
        hit = cache.read_exact(_PROJECT, equivalent, _NOW_MS + 1)
        assert hit is not None
        assert hit.match_kind == "exact"
        assert hit.request_hash == cache_key
        assert hit.project_id == _PROJECT
        assert hit.response_markdown == _MANUAL_BODY
        assert hit.mode == "perplexity_concept"
        assert hit.focus_mode == "internet"
        assert tuple(_source_url(source) for source in hit.sources) == tuple(
            source.url for source in _MANUAL_SOURCES
        )
        assert (
            cache.read_exact(
                _PROJECT,
                ResearchQuery(
                    text=equivalent.query_text,
                    mode="perplexity_deep",
                    focus="internet",
                ),
                _NOW_MS + 1,
            )
            is None
        )
        assert http.requests == []
        assert http.responses

        worker = _Worker(_PROJECT, db.writer, provider)
        submit_with_worker = SubmitResearch(
            SqliteResearchJobUnitOfWork(_PROJECT, db.writer),
            worker=worker,
            diagnostics=diagnostics,
        )
        api_request = _api_request()
        api_first = await submit_with_worker.submit(
            principal,
            "req_g5_api_ok",
            api_request,
        )
        assert api_first.created is True
        assert api_first.job_id
        assert worker.tasks == [api_first.job_id]
        assert len(http.requests) == 1
        _assert_redacted_payload(http.requests[0])
        assert await _job_status(db.reads, api_first.job_id) is JobStatus.SUCCEEDED
        assert await _count(db.reads, _COUNT_JOBS_BY_REF, "req_g5_api_ok") == 1
        assert await _count(db.reads, _COUNT_REPLAYS, "req_g5_api_ok") == 1

        worker.stop()
        restarted = _Worker(_PROJECT, db.writer, provider)
        submit_after_restart = SubmitResearch(
            SqliteResearchJobUnitOfWork(_PROJECT, db.writer),
            worker=restarted,
            diagnostics=diagnostics,
        )
        api_replay = await submit_after_restart.submit(
            principal,
            "req_g5_api_ok",
            api_request,
        )
        assert api_replay.created is False
        assert api_replay.reused is True
        assert api_replay.job_id == api_first.job_id
        assert api_replay.digest == api_first.digest
        assert restarted.tasks == []
        assert len(http.requests) == 1
        assert await _count(db.reads, _COUNT_JOBS_BY_REF, "req_g5_api_ok") == 1
        assert await _count(db.reads, _COUNT_REPLAYS, "req_g5_api_ok") == 1

        poll = PollResearchJob(SqliteResearchJobReader(_PROJECT, db.reads))
        queued_view = await poll.poll(principal, api_first.job_id)
        assert queued_view.state is ResearchState.TERMINAL
        assert queued_view.status is JobStatus.SUCCEEDED
        assert queued_view.terminal is True
        assert queued_view.outcome is not None
        assert queued_view.outcome.kind.value == "complete"
        assert queued_view.action_required is False

        forbidden_ref = await submit_after_restart.submit(
            principal,
            "req_g5_api_forbidden",
            api_request,
        )
        assert forbidden_ref.created is True
        assert forbidden_ref.job_id != api_first.job_id
        assert restarted.tasks == [forbidden_ref.job_id]
        assert len(http.requests) == 2
        _assert_redacted_payload(http.requests[1])
        forbidden_view = await poll.poll(principal, forbidden_ref.job_id)
        assert forbidden_view.state is ResearchState.TERMINAL
        assert forbidden_view.status is JobStatus.FAILED
        assert forbidden_view.action_required is True
        assert forbidden_view.reason_code == "provider_forbidden"
        assert forbidden_view.error is not None
        assert forbidden_view.error.code == "provider_forbidden"
        assert forbidden_view.message is not None
        assert _SECRET_TOKEN not in forbidden_view.message
        assert _CONFIG_SECRET not in forbidden_view.message
        assert await _count(db.reads, _COUNT_JOBS_BY_REF, "req_g5_api_forbidden") == 1

        other_poll = PollResearchJob(SqliteResearchJobReader(_OTHER_PROJECT, other.reads))
        with pytest.raises(AconsoleError) as foreign:
            _ = await other_poll.poll(_Principal(_OTHER_PROJECT), api_first.job_id)
        with pytest.raises(AconsoleError) as missing:
            _ = await other_poll.poll(
                _Principal(_OTHER_PROJECT),
                "job_g5_missing",
            )
        assert foreign.value.code == ErrorCode.INVALID_PARAMS
        assert foreign.value.details["check"] == "job"
        assert str(foreign.value) == str(missing.value)
        assert api_first.job_id not in str(foreign.value)
        with pytest.raises(AconsoleError) as scoped:
            _ = await poll.poll(_Principal(_OTHER_PROJECT), api_first.job_id)
        assert scoped.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert scoped.value.details["check"] == "project"

        await _seed_messages(db.writer)
        delta_reader = _SqliteDeltaReader(_PROJECT, db.reads)
        cursor_store = _SqliteCursorStore(
            _PROJECT,
            db.writer,
            db.reads,
            {_SESSION: _PROJECT, "ses_g5_foreign": _OTHER_PROJECT},
        )
        delta = ReadProviderDelta(delta_reader, cursor_store)

        first_read = await delta.read_delta(
            principal,
            _SESSION,
            "perplexity",
            ProviderCursor("perplexity", "msg_g5_p2"),
        )
        second_read = await delta.read_delta(
            principal,
            _SESSION,
            "perplexity",
            ProviderCursor("perplexity", "msg_g5_p2"),
        )
        for read in (first_read, second_read):
            assert [message.message_id for message in read.messages] == ["msg_g5_p3"]
            assert read.confirmed_cursor == ProviderCursor("perplexity", "msg_g5_p2")
            assert read.proposed_next == ProviderCursor("perplexity", "msg_g5_p3")
            assert read.count == 1
        assert first_read == second_read
        assert cursor_store.read_cursor(_SESSION, "perplexity") == "msg_g5_p2"

        acked = await delta.acknowledge(
            principal,
            _SESSION,
            "perplexity",
            ProviderCursor("perplexity", "msg_g5_p3"),
        )
        assert acked == ProviderCursor("perplexity", "msg_g5_p3")
        assert cursor_store.read_cursor(_SESSION, "perplexity") == "msg_g5_p3"
        after_ack = await delta.read_delta(principal, _SESSION, "perplexity", None)
        assert after_ack.empty is True
        assert after_ack.confirmed_cursor == ProviderCursor("perplexity", "msg_g5_p3")

        chatgpt_read = await delta.read_delta(principal, _SESSION, "chatgpt", None)
        assert [message.message_id for message in chatgpt_read.messages] == ["msg_g5_c2"]
        assert chatgpt_read.proposed_next == ProviderCursor("chatgpt", "msg_g5_c2")
        assert cursor_store.read_cursor(_SESSION, "perplexity") == "msg_g5_p3"
        _ = await delta.acknowledge(
            principal,
            _SESSION,
            "chatgpt",
            ProviderCursor("chatgpt", "msg_g5_c2"),
        )
        assert cursor_store.read_cursor(_SESSION, "chatgpt") == "msg_g5_c2"
        assert cursor_store.read_cursor(_SESSION, "perplexity") == "msg_g5_p3"
        perplexity_after = await delta.read_delta(principal, _SESSION, "perplexity", None)
        chatgpt_after = await delta.read_delta(principal, _SESSION, "chatgpt", None)
        assert perplexity_after.empty is True
        assert chatgpt_after.empty is True
        published_perplexity = cursor_store.read_cursor(_SESSION, "perplexity")
        published_chatgpt = cursor_store.read_cursor(_SESSION, "chatgpt")
        assert published_perplexity == "msg_g5_p3"
        assert published_chatgpt == "msg_g5_c2"

        message_count = await _count_all(db.reads, "SELECT COUNT(*) FROM session_messages")
        policy = QuotaPolicy(warn_pct=80.0, critical_pct=95.0)
        profiles = _profiles(published_perplexity, published_chatgpt)
        before = choose(
            NodeLevel.L2,
            policy.evaluate(_window("opencode", 50.0), is_leaf_l2_task=True),
            profiles,
        )
        assert before.paused is False
        assert before.provider_id == "opencode"
        assert before.cursor_for("perplexity") == published_perplexity
        assert before.cursor_for("chatgpt") == published_chatgpt
        after = choose(
            NodeLevel.L2,
            policy.evaluate(_window("opencode", 99.0), is_leaf_l2_task=True),
            profiles,
        )
        assert after.paused is False
        assert after.provider_id == "chatgpt_instant"
        assert after.provider_id != before.provider_id
        assert after.cursor_for("perplexity") == published_perplexity
        assert after.cursor_for("chatgpt") == published_chatgpt
        assert cursor_store.read_cursor(_SESSION, "perplexity") == published_perplexity
        assert cursor_store.read_cursor(_SESSION, "chatgpt") == published_chatgpt
        assert await _count_all(db.reads, "SELECT COUNT(*) FROM session_messages") == message_count

        assert len(http.requests) == 2
        assert all(request.url == _API_URL for request in http.requests)
        assert diagnostics.events
        for event in diagnostics.events:
            rendered = repr(event)
            assert _SECRET_TOKEN not in rendered
            assert _CONFIG_SECRET not in rendered
        api_events = [
            event
            for event in diagnostics.events
            if event.request_id in ("req_g5_api_ok", "req_g5_api_forbidden")
        ]
        assert len(api_events) == 3
        assert all(event.replacements >= 2 for event in api_events)
        for job_id in (api_first.job_id, forbidden_ref.job_id):
            stored = await _scalar(db.reads, _SELECT_RESULT, job_id)
            assert isinstance(stored, str)
            assert _SECRET_TOKEN not in stored
            assert _CONFIG_SECRET not in stored

        provenance = {
            "project_id": _PROJECT,
            "slug": _SLUG,
            "revisions": {
                "initial": first.revision_id,
                "race_winner": winner.revision_id,
                "imported": imported.revision_id,
                "history": [revision.revision_id for revision in history],
                "head": await revisions.read_head(_SLUG),
            },
            "jobs": {
                "manual": {
                    "job_id": manual_ref.job_id,
                    "status": JobStatus.SUCCEEDED.value,
                    "revision": imported.revision_num,
                },
                "api_ok": {
                    "job_id": api_first.job_id,
                    "status": queued_view.status.value,
                    "replay_created": api_replay.created,
                    "replay_job_id": api_replay.job_id,
                },
                "api_forbidden": {
                    "job_id": forbidden_ref.job_id,
                    "status": forbidden_view.status.value,
                    "action_required": forbidden_view.action_required,
                    "reason_code": forbidden_view.reason_code,
                },
            },
            "cache": {
                "request_hash": cache_key,
                "match_kind": hit.match_kind,
                "equivalent_query_hit": True,
                "different_mode_hit": False,
            },
            "cursors": {
                "perplexity_read_1": first_read.confirmed_cursor.cursor
                if first_read.confirmed_cursor
                else None,
                "perplexity_proposed": first_read.next_cursor.cursor
                if first_read.next_cursor
                else None,
                "perplexity_acked": published_perplexity,
                "chatgpt_acked": published_chatgpt,
                "routing_before": dict(before.provider_cursors),
                "routing_after": dict(after.provider_cursors),
            },
            "provider": {
                "requests": len(http.requests),
                "urls": [request.url for request in http.requests],
                "payload_sha256": [
                    hashlib.sha256(request.body).hexdigest() for request in http.requests
                ],
                "secret_leaks": False,
                "diagnostics_events": len(diagnostics.events),
            },
            "state": {
                "api_ok_jobs": await _count(db.reads, _COUNT_JOBS_BY_REF, "req_g5_api_ok"),
                "api_ok_replays": await _count(db.reads, _COUNT_REPLAYS, "req_g5_api_ok"),
                "session_messages": message_count,
            },
        }
        _write_provenance(tmp_path, provenance)
    finally:
        await _close_db(other)
        await _close_db(db)


def _api_request() -> ResearchRequest:
    return ResearchRequest(
        fields=(
            f"Authorization: Bearer {_CONFIG_SECRET}",
            f"context: api_key={_SECRET_TOKEN}",
            _SAFE_PROMPT,
        ),
        explicit_secret_values=(_CONFIG_SECRET,),
        mode="perplexity_deep",
        focus="internet",
    )


def _concept_body(title: str, markdown: str, mode: str) -> ConceptBody:
    return ConceptBody(
        title=title,
        summary=title,
        markdown_content=markdown,
        sources=(ConceptSource(url="https://sqlite.org/queryplanner.html", title="Query planner"),),
        research_mode=mode,
        author_role="human",
    )


def _race_outcome(
    values: Sequence[object],
) -> tuple[ConceptRevision, AconsoleError]:
    winner: ConceptRevision | None = None
    conflict: AconsoleError | None = None
    for value in values:
        if isinstance(value, AconsoleError):
            conflict = value
        elif isinstance(value, ConceptRevision):
            winner = value
    if winner is None or conflict is None:
        raise AssertionError("the CAS race did not produce one winner and one conflict")
    return winner, conflict


def _assert_redacted_payload(request: HttpRequest) -> None:
    body = request.body.decode("utf-8")
    assert _SECRET_TOKEN not in body
    assert _CONFIG_SECRET not in body
    assert "[REDACTED]" in body
    assert _SAFE_PROMPT in body
    payload = JsonSerializer.loads(body)
    assert isinstance(payload, dict)
    fields = payload.get("context")
    assert isinstance(fields, list)
    assert all(_SECRET_TOKEN not in str(field) for field in fields)
    assert all(_CONFIG_SECRET not in str(field) for field in fields)


def _provider_messages(
    raw: Sequence[tuple[object, ...]] | list[tuple[object, ...]],
    session_id: str,
) -> tuple[ProviderMessage, ...]:
    messages: list[ProviderMessage] = []
    for sequence, row in enumerate(raw):
        assert isinstance(row, tuple) and len(row) == 6
        message_id, row_session, provider, role, summary, _created = row
        assert isinstance(message_id, str)
        assert isinstance(row_session, str)
        assert isinstance(provider, str)
        assert isinstance(role, str)
        assert isinstance(summary, str)
        messages.append(
            ProviderMessage(
                message_id=message_id,
                session_id=row_session,
                provider_id=provider,
                role=role,
                text=summary,
                cursor=message_id,
                sequence=sequence,
            ),
        )
    assert all(message.session_id == session_id for message in messages)
    return tuple(messages)


def _advance_cursor(
    connection: sqlite3.Connection,
    session_id: str,
    provider_id: str,
    expected: str | None,
    next_cursor: str,
) -> bool:
    cursor = connection.execute(
        _ADVANCE_CURSOR,
        (next_cursor, _now_ms(), session_id, provider_id, expected),
    )
    try:
        return cursor.rowcount == 1
    finally:
        cursor.close()


def _insert_cache(
    connection: sqlite3.Connection,
    key: str,
    query_text: str,
    focus: str,
    body: str,
    sources_json: str,
) -> None:
    connection.execute(
        _INSERT_CACHE,
        (key, query_text, focus, body, sources_json, _NOW_MS, 86_400),
    ).close()


async def _seed_messages(writer: SqliteWriterThread) -> None:
    def operation(connection: sqlite3.Connection) -> None:
        values = (
            ("msg_g5_p1", "perplexity", "First provider message.", 1),
            ("msg_g5_p2", "perplexity", "Second provider message.", 2),
            ("msg_g5_p3", "perplexity", "Third provider message.", 3),
            ("msg_g5_c1", "chatgpt", "First chat message.", 4),
            ("msg_g5_c2", "chatgpt", "Second chat message.", 5),
        )
        for message_id, provider, summary, offset in values:
            connection.execute(
                _INSERT_MESSAGE,
                (
                    message_id,
                    _SESSION,
                    None,
                    "assistant",
                    provider,
                    summary,
                    _NOW_MS + offset,
                ),
            ).close()
        connection.execute(
            _INSERT_CURSOR,
            (_SESSION, "perplexity", "conv_perplexity", "msg_g5_p2", 2, _NOW_MS),
        ).close()
        connection.execute(
            _INSERT_CURSOR,
            (_SESSION, "chatgpt", "conv_chatgpt", "msg_g5_c1", 1, _NOW_MS),
        ).close()

    await writer.submit(operation)


def _profiles(
    perplexity_cursor: str | None,
    chatgpt_cursor: str | None,
) -> tuple[ModelProfile, ...]:
    cursors = {
        "opencode": "cursor-opencode-g5",
        "chatgpt_instant": "cursor-chatgpt-g5",
        "perplexity": perplexity_cursor or "",
        "chatgpt": chatgpt_cursor or "",
    }
    return (
        ModelProfile(
            profile_id="profile-opencode",
            provider_id="opencode",
            levels=frozenset({NodeLevel.L2}),
            session_id=_SESSION,
            provider_cursors=cursors,
        ),
        ModelProfile(
            profile_id="profile-chatgpt",
            provider_id="chatgpt_instant",
            levels=frozenset({NodeLevel.L2}),
            fallback=True,
            session_id=_SESSION,
            provider_cursors=cursors,
        ),
    )


def _window(provider_id: str, utilization_pct: float) -> QuotaWindowState:
    return QuotaWindowState(
        provider_id=provider_id,
        window_kind="5h",
        utilization_pct=utilization_pct,
    )


def _source_url(source: object) -> str:
    if isinstance(source, ConceptSource):
        return source.url
    if isinstance(source, str):
        return source
    if _is_mapping(source):
        value = source.get("url")
        return value if isinstance(value, str) else ""
    return ""


async def _open_db(state: Path) -> _Db:
    from infrastructure.persistence.migrations.state import upgrade
    from infrastructure.persistence.project_connection import (
        open_project_reader,
        open_project_writer,
    )
    from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
    from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

    upgrade(state)
    writer = SqliteWriterThread(state, connect=open_project_writer)
    writer.start()

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    _ = await writer.submit(ping)
    reads = SqliteReadPool(state, size=3, connect=open_project_reader)
    return _Db(state, writer, reads)


async def _close_db(db: _Db) -> None:
    db.reads.close()
    await db.writer.aclose()


async def _job_status(reads: SqliteReadPool, job_id: str) -> JobStatus | None:
    with reads.connection() as connection:
        cursor = connection.execute("SELECT status FROM async_jobs WHERE job_id = ?", (job_id,))
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    if not _is_row(raw) or len(raw) != 1 or not isinstance(raw[0], str):
        return None
    return JobStatus(raw[0])


async def _count(reads: SqliteReadPool, sql: str, parameter: str) -> int:
    value = await _scalar(reads, sql, parameter)
    assert isinstance(value, int)
    return value


async def _count_all(reads: SqliteReadPool, sql: str) -> int:
    value = await _scalar(reads, sql)
    assert isinstance(value, int)
    return value


async def _scalar(reads: SqliteReadPool, sql: str, *parameters: str) -> object:
    def operation() -> object:
        with reads.connection() as connection:
            cursor = connection.execute(sql, parameters)
            try:
                raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            finally:
                cursor.close()
        if not _is_row(raw) or len(raw) != 1:
            return None
        return raw[0]

    return await asyncio.to_thread(operation)


def _write_provenance(tmp_path: Path, provenance: Mapping[str, object]) -> None:
    raw = os.environ.get("G5_EVIDENCE_DIR")
    target = Path(raw) / "provenance.json" if raw else tmp_path / "g5_provenance.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = target.write_text(
        json.dumps(provenance, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _blocked_connect(_self: socket.socket, address: object) -> None:
    raise AssertionError(f"G5 stand reached a real socket connect for {address!r}")


def _blocked_create_connection(address: object, *_args: object, **_kwargs: object) -> None:
    raise AssertionError(f"G5 stand reached a real socket connection for {address!r}")


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


__all__ = ["test_g5_research_route_end_to_end"]
