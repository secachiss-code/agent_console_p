"""Browser commands of the agent-action approval feature."""

from __future__ import annotations

import msgspec


class ApprovalAnswerParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    approval_id: str
    decision: str
    """``allow``, ``deny`` or ``native`` (answer in the CLI's own prompt)."""
    remember: str = ""
    """Empty, or ``session``, ``project``, ``global``: also save a rule."""
    pattern: str = ""


class ApprovalSettingsParams(msgspec.Struct, frozen=True, kw_only=True,
                             forbid_unknown_fields=True):
    enabled: bool
    mode: str
    timeout_s: int
    on_timeout: str
    auto_read: bool
    auto_edit: bool
    auto_safe_shell: bool
    agents: dict[str, bool]
    risk_threshold: str = "low"
    """Mode ``risk`` allows up to this level: ``low`` or ``medium``."""


class ApprovalRuleParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    effect: str
    kind: str = ""
    pattern: str = ""
    agent: str = ""
    scope: str = "global"
    session_id: str = ""


class ApprovalRuleIdParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    rule_id: str
