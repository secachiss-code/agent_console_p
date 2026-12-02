"""K09: read one provider tail and advance its cursor only after ACK.

The fixture uses three messages for one provider and two for another provider
in the same session. The confirmed cursor is after the second provider message.
Two reads return only the third message and propose the third cursor; the store
does not move. ACK moves it, the next read is empty, and a foreign session or a
backwards cursor is refused. The other provider keeps its own independent
cursor throughout.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest

from application.use_cases.read_provider_delta import (
    ProviderCursor,
    ProviderDelta,
    ReadProviderDelta,
    acknowledge,
    read_delta,
)
from application.use_cases.read_provider_delta_dto import ProviderMessage
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode

_PROJECT = "prj_k09"
_OTHER_PROJECT = "prj_k09_other"
_SESSION = "ses_k09_delta"
_OTHER_SESSION = "ses_k09_foreign"
_PROVIDER = "perplexity"
_OTHER_PROVIDER = "chatgpt"


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str = _PROJECT
    project_ids: frozenset[str] = frozenset({_PROJECT})


@dataclass
class _Reader:
    project_id: str
    messages: list[ProviderMessage]
    calls: list[tuple[str, ProviderCursor | None]] = field(default_factory=list)

    def read_after(
        self,
        session_id: str,
        provider_cursor: ProviderCursor | None,
    ) -> list[ProviderMessage]:
        self.calls.append((session_id, provider_cursor))
        selected = [message for message in self.messages if message.session_id == session_id]
        if provider_cursor is None:
            return selected
        same = [
            message for message in selected if message.provider_id == provider_cursor.provider_id
        ]
        anchor = next(
            (message for message in same if message.cursor == provider_cursor.cursor),
            None,
        )
        if anchor is None:
            return []
        return [message for message in same if message.sequence > anchor.sequence]


@dataclass
class _Store:
    project_id: str
    sessions: dict[str, str]
    saved: dict[tuple[str, str], str] = field(default_factory=dict)
    advances: list[tuple[str, str, str | None, str]] = field(default_factory=list)
    reject_next_advance: bool = False

    def session_project(self, session_id: str) -> str | None:
        return self.sessions.get(session_id)

    def read_cursor(self, session_id: str, provider_id: str) -> str | None:
        return self.saved.get((session_id, provider_id))

    def advance_cursor(
        self,
        session_id: str,
        provider_id: str,
        expected: str | None,
        next_cursor: str,
    ) -> bool:
        self.advances.append((session_id, provider_id, expected, next_cursor))
        if self.reject_next_advance:
            self.reject_next_advance = False
            return False
        key = (session_id, provider_id)
        if self.saved.get(key) != expected:
            return False
        self.saved[key] = next_cursor
        return True


def _message(
    message_id: str,
    provider_id: str,
    sequence: int,
    cursor: str,
    *,
    session_id: str = _SESSION,
) -> ProviderMessage:
    return ProviderMessage(
        message_id=message_id,
        session_id=session_id,
        provider_id=provider_id,
        role="assistant",
        text=f"message {message_id}",
        cursor=cursor,
        sequence=sequence,
    )


def _messages() -> list[ProviderMessage]:
    """Deliberately not in cursor order; K09 must return provider order."""
    return [
        _message("m3", _PROVIDER, 3, "0003"),
        _message("m1", _PROVIDER, 1, "0001"),
        _message("q2", _OTHER_PROVIDER, 12, "0002"),
        _message("m2", _PROVIDER, 2, "0002"),
        _message("q1", _OTHER_PROVIDER, 11, "0001"),
    ]


def _store() -> _Store:
    return _Store(
        project_id=_PROJECT,
        sessions={_SESSION: _PROJECT, _OTHER_SESSION: _OTHER_PROJECT},
        saved={(_SESSION, _PROVIDER): "0002"},
    )


def _use_case(store: _Store, reader: _Reader) -> ReadProviderDelta:
    return ReadProviderDelta(reader, store)


@pytest.mark.thread_unsafe
def test_two_reads_return_the_same_tail_until_ack_moves_the_cursor() -> None:
    asyncio.run(_two_reads_until_ack())


@pytest.mark.thread_unsafe
def test_ack_rejects_a_foreign_session_provider_mismatch_and_backwards_cursor() -> None:
    asyncio.run(_ack_refusals())


@pytest.mark.thread_unsafe
def test_another_provider_keeps_its_own_cursor() -> None:
    asyncio.run(_separate_provider_cursor())


@pytest.mark.thread_unsafe
def test_explicit_cursor_bootstraps_an_empty_store_and_order_is_provider_order() -> None:
    asyncio.run(_bootstrap_and_order())


@pytest.mark.thread_unsafe
def test_lost_compare_and_set_is_retryable_and_leaves_the_cursor_unchanged() -> None:
    asyncio.run(_lost_compare_and_set())


async def _two_reads_until_ack() -> None:
    store = _store()
    reader = _Reader(_PROJECT, _messages())
    use_case = _use_case(store, reader)
    confirmed_after_two = ProviderCursor(_PROVIDER, "0002")
    proposed_after_three = ProviderCursor(_PROVIDER, "0003")

    first = await use_case.read_delta(_Principal(), _SESSION, _PROVIDER, confirmed_after_two)
    second = await use_case.read_delta(
        _Principal(),
        _SESSION,
        _PROVIDER,
        confirmed_after_two,
    )

    for delta in (first, second):
        assert isinstance(delta, ProviderDelta)
        assert [message.message_id for message in delta.messages] == ["m3"]
        assert delta.count == 1
        assert delta.empty is False
        assert delta.last_message is not None
        assert delta.last_message.cursor == "0003"
        assert delta.proposed_next == proposed_after_three
        assert delta.next_cursor == proposed_after_three
        assert delta.confirmed_cursor == confirmed_after_two
    assert first == second
    assert store.saved[(_SESSION, _PROVIDER)] == "0002"
    assert store.advances == []

    acked = await use_case.acknowledge(
        _Principal(),
        _SESSION,
        _PROVIDER,
        proposed_after_three,
    )
    assert acked == proposed_after_three
    assert store.saved[(_SESSION, _PROVIDER)] == "0003"

    after_ack = await use_case.read_delta(_Principal(), _SESSION, _PROVIDER, None)
    assert after_ack.empty is True
    assert after_ack.messages == ()
    assert after_ack.count == 0
    assert after_ack.last_message is None
    assert after_ack.proposed_next == proposed_after_three
    assert after_ack.confirmed_cursor == proposed_after_three

    # The confirmed position wins over a stale caller cursor, so a delivered
    # message cannot be replayed simply by passing the old cursor again.
    stale_read = await use_case.read_delta(
        _Principal(),
        _SESSION,
        _PROVIDER,
        confirmed_after_two,
    )
    assert stale_read.empty is True
    assert stale_read.confirmed_cursor == proposed_after_three


async def _ack_refusals() -> None:
    store = _store()
    reader = _Reader(_PROJECT, _messages())
    use_case = _use_case(store, reader)
    proposed = ProviderCursor(_PROVIDER, "0003")

    with pytest.raises(AconsoleError) as foreign:
        _ = await use_case.acknowledge(
            _Principal(),
            _OTHER_SESSION,
            _PROVIDER,
            proposed,
        )
    assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
    assert foreign.value.details["check"] == "session"
    assert (_OTHER_SESSION, _PROVIDER) not in store.saved

    with pytest.raises(AconsoleError) as provider:
        _ = await use_case.acknowledge(
            _Principal(),
            _SESSION,
            _PROVIDER,
            ProviderCursor(_OTHER_PROVIDER, "0003"),
        )
    assert provider.value.code is ErrorCode.INVALID_PARAMS
    assert provider.value.details["check"] == "provider"
    assert store.saved[(_SESSION, _PROVIDER)] == "0002"

    _ = await use_case.acknowledge(_Principal(), _SESSION, _PROVIDER, proposed)
    with pytest.raises(AconsoleError) as stale:
        _ = await use_case.acknowledge(
            _Principal(),
            _SESSION,
            _PROVIDER,
            ProviderCursor(_PROVIDER, "0002"),
        )
    assert stale.value.code is ErrorCode.INVALID_PARAMS
    assert stale.value.details["check"] == "cursor"
    assert stale.value.details["reason"] == "stale"
    assert store.saved[(_SESSION, _PROVIDER)] == "0003"

    repeated = await use_case.acknowledge(_Principal(), _SESSION, _PROVIDER, proposed)
    assert repeated == proposed
    assert store.saved[(_SESSION, _PROVIDER)] == "0003"


async def _separate_provider_cursor() -> None:
    store = _store()
    store.saved[(_SESSION, _OTHER_PROVIDER)] = "0001"
    reader = _Reader(_PROJECT, _messages())
    use_case = _use_case(store, reader)

    delta = await use_case.read_delta(_Principal(), _SESSION, _OTHER_PROVIDER, None)
    assert [message.message_id for message in delta.messages] == ["q2"]
    assert delta.proposed_next == ProviderCursor(_OTHER_PROVIDER, "0002")
    assert store.saved[(_SESSION, _OTHER_PROVIDER)] == "0001"
    assert store.saved[(_SESSION, _PROVIDER)] == "0002"

    _ = await use_case.acknowledge(
        _Principal(),
        _SESSION,
        _OTHER_PROVIDER,
        ProviderCursor(_OTHER_PROVIDER, "0002"),
    )
    assert store.saved[(_SESSION, _OTHER_PROVIDER)] == "0002"
    assert store.saved[(_SESSION, _PROVIDER)] == "0002"

    primary = await use_case.read_delta(_Principal(), _SESSION, _PROVIDER, None)
    assert [message.message_id for message in primary.messages] == ["m3"]
    assert primary.proposed_next == ProviderCursor(_PROVIDER, "0003")


async def _bootstrap_and_order() -> None:
    store = _Store(
        project_id=_PROJECT,
        sessions={_SESSION: _PROJECT},
    )
    reader = _Reader(_PROJECT, _messages())

    delta = await read_delta(
        _Principal(),
        _SESSION,
        _PROVIDER,
        ProviderCursor(_PROVIDER, "0001"),
        messages=reader,
        cursors=store,
    )
    assert [message.message_id for message in delta.messages] == ["m2", "m3"]
    assert delta.proposed_next == ProviderCursor(_PROVIDER, "0003")
    assert store.saved == {}

    empty = await read_delta(
        _Principal(),
        _SESSION,
        _PROVIDER,
        None,
        messages=reader,
        cursors=store,
    )
    assert [message.message_id for message in empty.messages] == ["m1", "m2", "m3"]
    assert empty.confirmed_cursor is None
    assert empty.proposed_next == ProviderCursor(_PROVIDER, "0003")

    with pytest.raises(AconsoleError) as wrong_provider:
        _ = await read_delta(
            _Principal(),
            _SESSION,
            _PROVIDER,
            ProviderCursor(_OTHER_PROVIDER, "0001"),
            messages=reader,
            cursors=store,
        )
    assert wrong_provider.value.details["check"] == "provider"

    with pytest.raises(AconsoleError) as unknown_session:
        _ = await read_delta(
            _Principal(),
            "ses_k09_missing",
            _PROVIDER,
            None,
            messages=reader,
            cursors=store,
        )
    assert unknown_session.value.code is ErrorCode.INVALID_PARAMS
    assert unknown_session.value.details["check"] == "session"

    with pytest.raises(AconsoleError) as foreign_project:
        _ = await read_delta(
            _Principal(_OTHER_PROJECT, frozenset({_OTHER_PROJECT})),
            _SESSION,
            _PROVIDER,
            None,
            messages=reader,
            cursors=store,
        )
    assert foreign_project.value.code is ErrorCode.INGEST_UNAUTHORIZED
    assert foreign_project.value.details["check"] == "project"


async def _lost_compare_and_set() -> None:
    store = _store()
    reader = _Reader(_PROJECT, _messages())
    _ = _use_case(store, reader)
    store.reject_next_advance = True

    with pytest.raises(AconsoleError) as conflict:
        _ = await acknowledge(
            _Principal(),
            _SESSION,
            _PROVIDER,
            ProviderCursor(_PROVIDER, "0003"),
            cursors=store,
        )
    assert conflict.value.code is ErrorCode.INVALID_PARAMS
    assert conflict.value.details["check"] == "cursor"
    assert conflict.value.details["reason"] == "concurrent"
    assert conflict.value.retryable is True
    assert store.saved[(_SESSION, _PROVIDER)] == "0002"
    assert store.advances == [(_SESSION, _PROVIDER, "0002", "0003")]
