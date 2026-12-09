"""Small wire values shared by the WebSocket gateway and its frame queues."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class FrameKind(StrEnum):
    CONTROL = "control"
    PTY = "pty"


@dataclass(frozen=True, slots=True)
class OutboundFrame:
    """One queued wire frame. Control frames are text, PTY frames are bytes."""

    kind: FrameKind
    data: str | bytes

    @classmethod
    def control(cls, text: str) -> OutboundFrame:
        return cls(FrameKind.CONTROL, text)

    @classmethod
    def pty(cls, data: bytes) -> OutboundFrame:
        return cls(FrameKind.PTY, data)

    @property
    def is_control(self) -> bool:
        return self.kind is FrameKind.CONTROL

    @property
    def is_pty(self) -> bool:
        return self.kind is FrameKind.PTY


Frame = OutboundFrame


@dataclass(frozen=True, slots=True)
class ConnectionStats:
    """Observable queue limits of one admitted connection."""

    project_id: str
    control_depth: int
    pty_depth: int
    dropped_pty_frames: int
    resync_required: bool
    closed: bool


@dataclass(frozen=True, slots=True)
class StreamSubscription:
    """Server-approved session id to attach to this connection."""

    session_id: str


@dataclass(frozen=True, slots=True)
class PtySubscription:
    pty_id: UUID
    history: bytes
