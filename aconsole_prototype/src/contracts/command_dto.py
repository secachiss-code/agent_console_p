from __future__ import annotations

import msgspec


class AppSnapshotParams(msgspec.Struct, frozen=True, kw_only=True):
    project_id: str


class CatchupParams(msgspec.Struct, frozen=True, kw_only=True):
    since_seq: int
    epoch: str = ""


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
    expected_target_ref: str = ""


class IntegrateParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    source_oid: str
    target_oid: str
    confirm_token: str
    preview_id: str = ""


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
    expected_revision: int = 0


class ClaimParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    tab_id: str
    lease_id: str
    expected_version: int = 0


class HeartbeatParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    fence: int


class ReturnToQueueParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    expected_version: int = 0


class AcceptCommitParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    commit_oid: str
    report_ref: str


class SupersedeParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    replacement_node_id: str
    replacement_level: int = 0
    replacement_paths: tuple[str, ...] = ()
    replacement_parent_key: str | None = None


class CancelNodeParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    expected_version: int = 0


class ApproveVerifyingParams(msgspec.Struct, frozen=True, kw_only=True):
    node_id: str
    receipt_id: str = ""
    expected_hash: str = ""


class ApprovalDecideParams(msgspec.Struct, frozen=True, kw_only=True):
    approval_id: str
    decision: str
    nonce: str
    remember_for_tab: bool = False


class StreamSubscribeParams(msgspec.Struct, frozen=True, kw_only=True):
    tab_id: str
    session_id: str = ""


class ApprovalReleaseParams(msgspec.Struct, frozen=True, kw_only=True):
    approval_id: str
    nonce: str


class PtyCreateParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    profile_id: str | None = None
    cols: int = 80
    rows: int = 24


class PtyResizeParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    pty_id: str
    cols: int
    rows: int


class PtySubscribeParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    pty_id: str


class PtyStopParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    pty_id: str


class CreateSessionParams(msgspec.Struct, frozen=True, kw_only=True):
    project_id: str
    request_id: str
    title: str
    profile_id: str


class RemoveApprovalRuleParams(msgspec.Struct, frozen=True, kw_only=True):
    project_id: str | None = None
    session_id: str
    rule_id: str


class ActivateFeatureParams(msgspec.Struct, frozen=True, kw_only=True):
    project_id: str
    session_id: str
    feature: str = "pty"
    profile_id: str | None = None


class OpenWorkspaceParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    root: str


class SessionRefParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str


class RenameSessionParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    title: str


class ForgetProjectParams(msgspec.Struct, frozen=True, kw_only=True):
    root: str


class RegisterProfileParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    name: str
    executable: str


class PtyStatusParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str


class WorkspacePanelParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    session_id: str
    panel: str
    selection: str | None = None
