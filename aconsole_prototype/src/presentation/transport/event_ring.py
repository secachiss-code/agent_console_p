from collections import deque
from dataclasses import dataclass
from typing import Literal

import msgspec

from contracts.snapshot_dto import EventDelta


@dataclass(frozen=True, slots=True)
class _EventBatch:
    latest_seq: int
    events: tuple[EventDelta, ...]


@dataclass(frozen=True, slots=True)
class _ResyncRequired:
    latest_seq: int
    reason: Literal["too_old", "ahead"]


EventBatch = _EventBatch
ResyncRequired = _ResyncRequired
type CatchupResult = _EventBatch | _ResyncRequired


class EventRing:
    def __init__(self, capacity: int, byte_capacity: int) -> None:
        if min(capacity, byte_capacity) < 1:
            raise ValueError("ring capacity must be positive")
        self._entries: deque[tuple[EventDelta, int]] = deque()
        self._capacity: int = capacity
        self._byte_capacity: int = byte_capacity
        self._bytes: int = 0
        self._seq: int = 0

    @property
    def latest_seq(self) -> int:
        return self._seq

    def append(self, event_type: str, body_json: str) -> EventDelta:
        seq = self._seq + 1
        if seq > 2**53 - 1:
            raise OverflowError("event epoch exhausted")
        if len(event_type) + len(body_json) > self._byte_capacity:
            raise ValueError("event is larger than history")
        event = EventDelta(seq=seq, event_type=event_type, body_json=body_json)
        size = len(msgspec.json.encode(event))
        if size > self._byte_capacity:
            raise ValueError("event is larger than history")
        while self._entries and (
            len(self._entries) == self._capacity
            or self._bytes + size > self._byte_capacity
        ):
            self._bytes -= self._entries.popleft()[1]
        self._entries.append((event, size))
        self._bytes += size
        self._seq = seq
        return event

    def catchup(self, since_seq: int) -> CatchupResult:
        if since_seq < 0:
            raise ValueError("negative event cursor")
        latest = self._seq
        if since_seq > latest:
            return ResyncRequired(latest, "ahead")
        oldest = self._entries[0][0].seq if self._entries else latest + 1
        if since_seq < oldest - 1:
            return ResyncRequired(latest, "too_old")
        events: list[EventDelta] = []
        for event, _size in reversed(self._entries):
            if event.seq <= since_seq:
                break
            events.append(event)
        return EventBatch(latest, tuple(reversed(events)))
