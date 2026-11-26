from __future__ import annotations

import msgspec


class CatchupParams(msgspec.Struct, frozen=True, kw_only=True):
    since_seq: int


class AcquireWriterParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    tab_id: str


class HandoffParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    tab_id: str


class ReleaseWriterParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    tab_id: str


class ArchiveParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    workspace_removed: bool = False


class RestoreParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str


class IntegratePreviewParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    source_oid: str
    target_oid: str


class IntegrateParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    source_oid: str
    target_oid: str
    confirm_token: str


class FreezeItemParams(msgspec.Struct, frozen=True, kw_only=True):
    node_key: str
    level: int
    paths: tuple[str, ...]
    parent_paths: tuple[str, ...] | None = None


class FreezeParams(msgspec.Struct, frozen=True, kw_only=True):
    plan_id: str
    items: tuple[FreezeItemParams, ...]
    edges: tuple[tuple[str, str], ...]


class RegisterAdditionParams(msgspec.Struct, frozen=True, kw_only=True):
    plan_id: str
    count: int
    is_replacement: bool = False


class PlanIdParams(msgspec.Struct, frozen=True, kw_only=True):
    plan_id: str


class ClaimParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    tab_id: str
    lease_id: str


class HeartbeatParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    fence: int


class ReturnToQueueParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str


class AcceptCommitParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    commit_oid: str
    report_ref: str


class SupersedeParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    replacement_node_id: str


class CancelNodeParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str


class ApproveVerifyingParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str


class ApprovalDecideParams(msgspec.Struct, frozen=True, kw_only=True):
    approval_id: str
    decision: str
    nonce: str
    remember_for_tab: bool = False


class StreamSubscribeParams(msgspec.Struct, frozen=True, kw_only=True):
    tab_id: str
