"""T06: admit one hook, bind it to the tab, and delegate idempotency.

The test uses the real T03 guard and the real D16 use case over the state
ledger. A broker writer implements the documented durable key
``(tab_id, provider_event_id)``: equal digests return the first receipt and
one StreamItem, a different body under the same key is a conflict. A request
from another tab, another project, a foreign Origin, an invalid body, or an
unavailable Ingest never reaches the writer.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.record_token_usage import RecordTokenUsage
from application.use_cases.usage_result import UsageResult
from contracts.stream_dto import StreamItem
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.persistence.token_usage_telemetry import (
    SqliteTokenUsageTelemetry,
)
from presentation.transport.hook_ingest import HookIngest
from presentation.transport.hook_ingest_dto import (
    AuthenticatedTab,
    DecodedHookEvent,
    HookReceipt,
    HookRequest,
)
from presentation.transport.loopback_guard import LoopbackGuard

_PROJECT_A = "prj_t06_a"
_PROJECT_B = "prj_t06_b"
_TAB_A = "tab-t06-a"
_TAB_B = "tab-t06-b"
_ORIGIN = "http://127.0.0.1"
_FOREIGN_ORIGIN = "https://external.example"
_TOKEN_A = "token-t06-a"
_TOKEN_B = "token-t06-b"
_ORIGINS = frozenset((_ORIGIN, "http://localhost"))


@dataclass(frozen=True, slots=True)
class _Transport:
    origin: str
    token: str


@dataclass(frozen=True, slots=True)
class _Session:
    project_id: str
    token: str


@dataclass(frozen=True, slots=True)
class _Feature:
    available: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class _Db:
    use_case: RecordTokenUsage
    writer: SqliteWriterThread
    reads: SqliteReadPool


class _Broker:
    """A writer with the durable key and digest contract from the card."""

    def __init__(self, usage: RecordTokenUsage | None = None) -> None:
        self._usage: RecordTokenUsage | None = usage
        self.calls: list[tuple[str, str, str]] = []
        self.events: list[DecodedHookEvent] = []
        self.usages: list[UsageResult] = []
        self.streams: list[StreamItem] = []
        self.receipts: dict[tuple[str, str], tuple[str, HookReceipt]] = {}

    async def record(
        self,
        tab: AuthenticatedTab,
        event: DecodedHookEvent,
    ) -> HookReceipt:
        self.calls.append((tab.tab_id, event.provider_event_id, event.digest))
        self.events.append(event)
        usage: UsageResult | None = None
        if self._usage is not None and event.usage is not None:
            usage = await self._usage.execute(tab.project_id, event.usage)
            self.usages.append(usage)
        stored = self.receipts.get(event.key)
        if stored is not None:
            digest, receipt = stored
            if digest != event.digest:
                raise AconsoleError(
                    code=ErrorCode.INVALID_PARAMS,
                    category=ErrorCategory.VALIDATION,
                    message="Hook event id already names another payload",
                    details={"check": "digest", "provider_event_id": event.provider_event_id},
                )
            return replace(receipt, replayed=True, usage=usage or receipt.usage)
        receipt = HookReceipt.from_event(
            event,
            event_id=f"evt-{len(self.receipts) + 1}",
            usage=usage,
        )
        self.receipts[event.key] = (event.digest, receipt)
        self.streams.append(event.stream_item)
        return receipt


def _service(
    broker: _Broker,
    *,
    status: object | None = None,
) -> HookIngest:
    callable_status = None if status is None else lambda: status
    return HookIngest(
        broker,
        _ORIGINS,
        guard=LoopbackGuard(_ORIGINS),
        status=callable_status,
    )


def _tab(
    *,
    tab_id: str = _TAB_A,
    project_id: str = _PROJECT_A,
    session_id: str = "provider-session-a",
    provider: str = "codex",
) -> AuthenticatedTab:
    return AuthenticatedTab(
        tab_id=tab_id,
        project_id=project_id,
        session_id=session_id,
        token=_TOKEN_A,
        provider=provider,
    )


def _body(
    *,
    provider_event_id: str = "turn-1",
    input_tokens: int = 100,
    cache_read_tokens: int = 25,
    event_type: str = "PermissionRequest",
    tab_id: str | None = None,
    project_id: str | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {
        "provider": "codex",
        "model_name": "gpt-5.2-codex",
        "session_id": "provider-session-a",
        "provider_event_id": provider_event_id,
        "event_type": event_type,
        "input_tokens": input_tokens,
        "cache_read_tokens": cache_read_tokens,
        "tool_name": "Read",
        "tool_input": {"file_path": "/work/README.md"},
    }
    if tab_id is not None:
        body["tab_id"] = tab_id
    if project_id is not None:
        body["project_id"] = project_id
    return body


def _request(
    body: object,
    *,
    origin: str = _ORIGIN,
    token: str = _TOKEN_A,
    session_project: str = _PROJECT_A,
    session_token: str = _TOKEN_A,
    claimed_project: str = _PROJECT_A,
    request_tab: str | None = _TAB_A,
    provider: str = "codex",
    max_body_bytes: int | None = None,
) -> HookRequest:
    if isinstance(body, str):
        raw = body.encode("utf-8")
    elif isinstance(body, bytes):
        raw = body
    elif isinstance(body, bytearray):
        raw = bytes(body)
    elif isinstance(body, memoryview):
        raw = body.tobytes()
    else:
        raw = json.dumps(body, sort_keys=True).encode("utf-8")
    return HookRequest(
        transport=_Transport(origin, token),
        session=_Session(session_project, session_token),
        body=raw,
        project_id=claimed_project,
        tab_id="" if request_tab is None else request_tab,
        provider=provider,
        max_body_bytes=max_body_bytes,
    )


def test_duplicate_hook_is_one_receipt_and_one_stream_item() -> None:
    asyncio.run(_duplicate_hook())


async def _duplicate_hook() -> None:
    broker = _Broker()
    service = _service(broker)
    request = _request(_body())
    tab = _tab()

    first = await service.accept(request, tab)
    replay = await service.accept(request, tab)

    assert first.inserted is True
    assert first.replayed is False
    assert replay.duplicate is True
    assert replay.replayed is True
    assert replay.event_id == first.event_id
    assert replay.digest == first.digest
    assert replay.stream_item == first.stream_item
    assert replay.approval_id == first.approval_id == "turn-1"
    assert len(broker.receipts) == 1
    assert len(broker.streams) == 1
    assert broker.streams[0].tab_id == _TAB_A
    assert len(broker.calls) == 2
    assert broker.calls[0] == broker.calls[1]
    event = broker.events[0]
    assert event.project_id == _PROJECT_A
    assert event.tab_id == _TAB_A
    assert event.provider_event_id == "turn-1"
    assert event.usage is not None
    assert event.usage.fresh_input_tokens == 100
    assert event.usage.cache_read_tokens == 25
    assert event.usage.tab_id == _TAB_A
    assert event.usage.project_id == _PROJECT_A
    assert event.approval is not None
    assert event.approval.tool_name == "Read"


def test_changed_body_under_one_event_id_is_a_conflict() -> None:
    asyncio.run(_changed_digest())


async def _changed_digest() -> None:
    broker = _Broker()
    service = _service(broker)
    tab = _tab()
    _ = await service.accept(_request(_body()), tab)

    with pytest.raises(AconsoleError) as conflict:
        _ = await service.accept(_request(_body(input_tokens=101)), tab)

    assert conflict.value.code == ErrorCode.INVALID_PARAMS
    assert conflict.value.category == ErrorCategory.VALIDATION
    assert conflict.value.details["check"] == "digest"
    assert len(broker.receipts) == 1
    assert len(broker.streams) == 1


def test_foreign_tab_project_and_origin_stop_before_the_writer() -> None:
    asyncio.run(_foreign_inputs())


async def _foreign_inputs() -> None:
    broker = _Broker()
    service = _service(broker)
    tab = _tab()
    valid_body = _body()

    with pytest.raises(AconsoleError) as header:
        _ = await service.accept(_request(valid_body, request_tab=_TAB_B), tab)
    assert header.value.code == ErrorCode.INGEST_TAB_MISMATCH
    assert header.value.category == ErrorCategory.SECURITY
    assert header.value.details["check"] == "tab"

    with pytest.raises(AconsoleError) as payload_tab:
        _ = await service.accept(_request(_body(tab_id=_TAB_B)), tab)
    assert payload_tab.value.code == ErrorCode.INGEST_TAB_MISMATCH
    assert payload_tab.value.details["check"] == "tab"

    with pytest.raises(AconsoleError) as project:
        _ = await service.accept(
            _request(
                _body(project_id=_PROJECT_A),
                token=_TOKEN_B,
                session_project=_PROJECT_B,
                session_token=_TOKEN_B,
                claimed_project=_PROJECT_B,
                request_tab=_TAB_B,
            ),
            _tab(tab_id=_TAB_B, project_id=_PROJECT_B),
        )
    assert project.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert project.value.category == ErrorCategory.SECURITY
    assert project.value.details["check"] == "project"

    with pytest.raises(AconsoleError) as origin:
        _ = await service.accept(_request(valid_body, origin=_FOREIGN_ORIGIN), tab)
    assert origin.value.code == ErrorCode.INGEST_ORIGIN_FORBIDDEN
    assert origin.value.details["check"] == "origin"

    with pytest.raises(AconsoleError) as token:
        _ = await service.accept(_request(valid_body, token="other-token"), tab)
    assert token.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert token.value.details["check"] == "session"

    assert broker.calls == []
    assert broker.receipts == {}
    assert broker.streams == []


@pytest.mark.parametrize(
    ("body", "limit", "field"),
    (
        (b"{not-json", None, "body"),
        (b"[]", None, "body"),
        (b"{}", None, "body"),
        (b"", None, "body"),
        (
            json.dumps({"provider_event_id": "turn-1", "input_tokens": -1}).encode(),
            None,
            "fresh_input_tokens",
        ),
        (json.dumps({"provider_event_id": 7}).encode(), None, "provider_event_id"),
        (json.dumps({"provider_event_id": "turn-1"}).encode(), 8, "body"),
    ),
)
def test_invalid_body_is_a_typed_refusal_before_the_writer(
    body: bytes,
    limit: int | None,
    field: str,
) -> None:
    asyncio.run(_invalid_body(body, limit, field))


async def _invalid_body(body: bytes, limit: int | None, field: str) -> None:
    broker = _Broker()
    request = _request(body, max_body_bytes=limit)

    with pytest.raises(AconsoleError) as refused:
        _ = await _service(broker).accept(request, _tab())

    assert refused.value.code == ErrorCode.INGEST_PAYLOAD_INVALID
    assert refused.value.category == ErrorCategory.VALIDATION
    assert refused.value.details["check"] == "payload"
    assert refused.value.details["field"] == field
    assert broker.calls == []


def test_unavailable_ingest_is_refused_with_a_safe_reason() -> None:
    asyncio.run(_unavailable())


async def _unavailable() -> None:
    broker = _Broker()
    service = _service(broker, status=_Feature(False, "ingest_port_in_use"))

    with pytest.raises(AconsoleError) as refused:
        _ = await service.accept(_request(_body()), _tab())

    assert refused.value.code == ErrorCode.SERVER_BUSY
    assert refused.value.category == ErrorCategory.INFRA
    assert refused.value.retryable is True
    assert refused.value.details["check"] == "ingest"
    assert refused.value.details["reason"] == "ingest_port_in_use"
    assert broker.calls == []


@pytest.mark.thread_unsafe
def test_two_deliveries_commit_one_d16_row(tmp_path: Path) -> None:
    asyncio.run(_one_usage_row(tmp_path))


async def _one_usage_row(tmp_path: Path) -> None:
    db = await _open_db(tmp_path)
    broker = _Broker(db.use_case)
    service = _service(broker)
    request = _request(_body(event_type="token_count"))
    tab = _tab()
    try:
        first = await service.accept(request, tab)
        replay = await service.accept(request, tab)

        assert first.usage is not None and first.usage.inserted is True
        assert replay.usage is not None and replay.usage.inserted is False
        assert first.usage.event_count == replay.usage.event_count == 1
        assert first.usage.fresh_input_tokens == replay.usage.fresh_input_tokens == 100
        assert first.usage.cache_read_tokens == replay.usage.cache_read_tokens == 25
        assert first.usage.cache_read_pct == replay.usage.cache_read_pct == 20.0
        assert len(broker.streams) == 1
        assert _count(db.reads) == 1
        assert len(broker.usages) == 2
    finally:
        db.reads.close()
        await db.writer.aclose()


async def _open_db(tmp_path: Path) -> _Db:
    root = tmp_path / "project"
    root.mkdir()
    state_path = root / "state.db"
    _ = await asyncio.to_thread(upgrade, state_path)
    writer = SqliteWriterThread(state_path, connect=open_project_writer)
    writer.start()

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    _ = await writer.submit(ping)
    reads = SqliteReadPool(state_path, size=1, connect=open_project_reader)
    telemetry = SqliteTokenUsageTelemetry(writer, reads)
    return _Db(RecordTokenUsage(telemetry), writer, reads)


def _count(reads: SqliteReadPool) -> int:
    with reads.connection() as connection:
        cursor = connection.execute("SELECT COUNT(*) FROM token_usage_events")
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    if not _is_row(raw) or not raw:
        raise AssertionError("expected one scalar row")
    value = raw[0]
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
