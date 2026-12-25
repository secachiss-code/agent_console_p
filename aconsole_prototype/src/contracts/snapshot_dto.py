from __future__ import annotations

import msgspec


class SessionSnapshot(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    project_id: str
    title: str
    status: str
    writer_tab_id: str | None = None
    web: bool = False
    """AConsole itself works here, through the sites of the person's browser."""


class NodeSnapshot(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    node_key: str
    status: str
    fence: int


class AppSnapshot(msgspec.Struct, frozen=True, kw_only=True):
    seq: int
    sessions: tuple[SessionSnapshot, ...]
    nodes: tuple[NodeSnapshot, ...]


class FeatureSnapshot(msgspec.Struct, frozen=True, kw_only=True):
    name: str
    state: str
    status: str
    available: bool
    reason: str | None = None
    message: str | None = None


class SnapshotEnvelope(msgspec.Struct, frozen=True, kw_only=True):
    epoch: str
    snapshot: AppSnapshot
    features: dict[str, FeatureSnapshot] = msgspec.field(default_factory=dict)


class EventDelta(msgspec.Struct, frozen=True, kw_only=True):
    seq: int
    event_type: str
    body_json: str
