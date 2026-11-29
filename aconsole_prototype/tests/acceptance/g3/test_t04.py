"""T04: snapshot and catchup observe each mutation exactly once.

The stream owns the sequencer, ring, and epoch. The reader models one state
read. A publisher either appends an event or commits state before publishing;
both run under the same sequencer as the capture.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import final

import pytest

from application.use_cases.read_app_snapshot import (
    Principal,
    ProjectStream,
    ReadAppSnapshot,
)
from contracts.snapshot_dto import NodeSnapshot, SessionSnapshot, SnapshotEnvelope
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.event_ring import EventBatch, EventRing

_PROJECT_A = "prj_a"
_PROJECT_B = "prj_b"


@dataclass(slots=True)
class _State:
    sessions: list[SessionSnapshot] = field(default_factory=list)
    nodes: list[NodeSnapshot] = field(default_factory=list)


@final
class _Reader:
    """A single-transaction reader whose state can change between reads."""

    def __init__(self, state: _State, *, block: bool = False) -> None:
        self._state = state
        self._block = block
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def read_snapshot(self) -> tuple[list[SessionSnapshot], list[NodeSnapshot]]:
        if self._block:
            self.entered.set()
            _ = await self.release.wait()
        return list(self._state.sessions), list(self._state.nodes)


@dataclass(frozen=True, slots=True)
class _Source:
    streams: dict[str, ProjectStream]
    readers: dict[str, _Reader]

    def stream_for(self, project_id: str) -> ProjectStream:
        return self.streams[project_id]

    def reader_for(self, project_id: str) -> _Reader:
        return self.readers[project_id]


def test_delta_published_during_snapshot_arrives_once_through_catchup() -> None:
    asyncio.run(_delta_during_snapshot())


def test_capture_cannot_observe_state_between_commit_and_publish() -> None:
    asyncio.run(_commit_publish_barrier())


def test_snapshot_keeps_the_principal_project_scope() -> None:
    asyncio.run(_project_scope())


def test_foreign_session_row_cannot_enter_a_project_snapshot() -> None:
    asyncio.run(_foreign_session_is_rejected())


def test_cancelled_capture_releases_the_shared_sequencer() -> None:
    asyncio.run(_cancel_releases_sequencer())


async def _delta_during_snapshot() -> None:
    ring = EventRing(capacity=8, byte_capacity=4096)
    stream = ProjectStream(project_id=_PROJECT_A, epoch="epoch-a", ring=ring)
    state = _State(sessions=[_session("ses_a1", _PROJECT_A)])
    reader = _Reader(state, block=True)
    use_case = ReadAppSnapshot(_Source({_PROJECT_A: stream}, {_PROJECT_A: reader}))

    capture_task = asyncio.create_task(
        use_case.execute(_principal(_PROJECT_A), _PROJECT_A),
    )
    assert await asyncio.wait_for(reader.entered.wait(), 5)
    attempted = asyncio.Event()

    async def publish_after_attempt() -> None:
        attempted.set()
        _ = await stream.publish("session.created", '{"session_id":"ses_a2"}')

    publish_task = asyncio.create_task(publish_after_attempt())
    _ = await asyncio.wait_for(attempted.wait(), 5)
    await asyncio.sleep(0)
    assert not publish_task.done()

    reader.release.set()
    envelope = await asyncio.wait_for(capture_task, 5)
    _ = await asyncio.wait_for(publish_task, 5)

    assert envelope.epoch == "epoch-a"
    assert envelope.snapshot.seq == 0
    assert [item.session_id for item in envelope.snapshot.sessions] == ["ses_a1"]
    batch = _batch(ring.catchup(envelope.snapshot.seq))
    assert [event.seq for event in batch.events] == [1]
    assert _seen(envelope, batch).count("ses_a2") == 1


async def _commit_publish_barrier() -> None:
    ring = EventRing(capacity=8, byte_capacity=4096)
    stream = ProjectStream(project_id=_PROJECT_A, epoch="epoch-a", ring=ring)
    state = _State(sessions=[_session("ses_a1", _PROJECT_A)])
    reader = _Reader(state)
    use_case = ReadAppSnapshot(_Source({_PROJECT_A: stream}, {_PROJECT_A: reader}))
    committed = asyncio.Event()
    release = asyncio.Event()

    async def commit_then_publish() -> None:
        async with stream.sequencer:
            state.sessions.append(_session("ses_a2", _PROJECT_A))
            committed.set()
            _ = await release.wait()
            _ = stream.ring.append("session.created", '{"session_id":"ses_a2"}')

    publisher = asyncio.create_task(commit_then_publish())
    assert await asyncio.wait_for(committed.wait(), 5)
    capture_task = asyncio.create_task(
        use_case.execute(_principal(_PROJECT_A), _PROJECT_A),
    )
    await asyncio.sleep(0)
    assert not capture_task.done()

    release.set()
    envelope = await asyncio.wait_for(capture_task, 5)
    await asyncio.wait_for(publisher, 5)

    assert envelope.snapshot.seq == 1
    assert [item.session_id for item in envelope.snapshot.sessions] == [
        "ses_a1",
        "ses_a2",
    ]
    batch = _batch(ring.catchup(envelope.snapshot.seq))
    assert batch.events == ()
    assert _seen(envelope, batch).count("ses_a2") == 1


async def _project_scope() -> None:
    ring_a = EventRing(capacity=8, byte_capacity=4096)
    ring_b = EventRing(capacity=8, byte_capacity=4096)
    stream_a = ProjectStream(project_id=_PROJECT_A, epoch="epoch-a", ring=ring_a)
    stream_b = ProjectStream(project_id=_PROJECT_B, epoch="epoch-b", ring=ring_b)
    reader_a = _Reader(_State(sessions=[_session("ses_a1", _PROJECT_A)]))
    reader_b = _Reader(_State(sessions=[_session("ses_b1", _PROJECT_B)]))
    use_case = ReadAppSnapshot(
        _Source(
            {_PROJECT_A: stream_a, _PROJECT_B: stream_b},
            {_PROJECT_A: reader_a, _PROJECT_B: reader_b},
        ),
    )

    envelope_a = await use_case.execute(_principal(_PROJECT_A), _PROJECT_A)
    envelope_b = await use_case.execute(_principal(_PROJECT_B), _PROJECT_B)

    assert envelope_a.epoch == "epoch-a"
    assert envelope_b.epoch == "epoch-b"
    assert [item.session_id for item in envelope_a.snapshot.sessions] == ["ses_a1"]
    assert [item.session_id for item in envelope_b.snapshot.sessions] == ["ses_b1"]
    assert all(item.project_id == _PROJECT_A for item in envelope_a.snapshot.sessions)
    assert all(item.project_id == _PROJECT_B for item in envelope_b.snapshot.sessions)

    with pytest.raises(AconsoleError) as caught:
        _ = await use_case.execute(_principal(_PROJECT_A), _PROJECT_B)
    assert caught.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert caught.value.category == ErrorCategory.SECURITY
    assert caught.value.details["check"] == "project"


async def _foreign_session_is_rejected() -> None:
    ring = EventRing(capacity=8, byte_capacity=4096)
    stream = ProjectStream(project_id=_PROJECT_A, epoch="epoch-a", ring=ring)
    reader = _Reader(
        _State(
            sessions=(
                [_session("ses_a1", _PROJECT_A), _session("ses_b1", _PROJECT_B)]
            ),
        ),
    )
    use_case = ReadAppSnapshot(_Source({_PROJECT_A: stream}, {_PROJECT_A: reader}))

    with pytest.raises(AconsoleError) as caught:
        _ = await use_case.execute(_principal(_PROJECT_A), _PROJECT_A)
    assert caught.value.code == ErrorCode.SCOPE_VIOLATION
    assert caught.value.category == ErrorCategory.SECURITY
    assert caught.value.details["check"] == "snapshot_project"
    assert ring.latest_seq == 0


async def _cancel_releases_sequencer() -> None:
    ring = EventRing(capacity=8, byte_capacity=4096)
    stream = ProjectStream(project_id=_PROJECT_A, epoch="epoch-a", ring=ring)
    state = _State(sessions=[_session("ses_a1", _PROJECT_A)])
    reader = _Reader(state, block=True)
    use_case = ReadAppSnapshot(_Source({_PROJECT_A: stream}, {_PROJECT_A: reader}))
    capture_task = asyncio.create_task(
        use_case.execute(_principal(_PROJECT_A), _PROJECT_A),
    )
    assert await asyncio.wait_for(reader.entered.wait(), 5)

    _ = capture_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        _ = await capture_task
    assert not stream.sequencer.locked()

    event = await stream.publish("session.created", '{"session_id":"ses_a1"}')
    assert event.seq == 1
    reader.release.set()
    envelope = await use_case.execute(_principal(_PROJECT_A), _PROJECT_A)
    assert envelope.snapshot.seq == 1


def _principal(project_id: str) -> Principal:
    return Principal(project_id=project_id)


def _session(session_id: str, project_id: str) -> SessionSnapshot:
    return SessionSnapshot(
        session_id=session_id,
        project_id=project_id,
        title=session_id,
        status="active",
    )


def _batch(result: object) -> EventBatch:
    assert isinstance(result, EventBatch)
    return result


def _seen(envelope: SnapshotEnvelope, batch: EventBatch) -> list[str]:
    seen = [item.session_id for item in envelope.snapshot.sessions]
    seen.extend(
        "ses_a2" for event in batch.events if event.event_type == "session.created"
    )
    return seen
