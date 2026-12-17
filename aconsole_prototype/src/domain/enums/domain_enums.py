from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import override


class ActorRole(StrEnum):
    HUMAN = "human"
    AGENT = "agent"
    SYSTEM = "system"


class SessionStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class TopologyPhase(StrEnum):
    DRAFT = "draft"
    FROZEN = "frozen"
    COMPLETED = "completed"
    ABORTED = "aborted"


class NodeStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    VERIFYING = "verifying"
    BLOCKED = "blocked"
    FAILED = "failed"
    DONE = "done"
    ACCEPTED = "accepted"
    SUPERSEDED = "superseded"
    CANCELLED = "cancelled"


class AttemptStatus(StrEnum):
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    ABANDONED = "abandoned"


class NodeLevel(IntEnum):
    """The three plan levels that can own model work."""

    L0 = 0
    L1 = 1
    L2 = 2

    @classmethod
    @override
    def _missing_(cls, value: object) -> NodeLevel | None:
        normalized = _level_label(value)
        if normalized is None or not normalized.isdigit():
            return None
        number = int(normalized)
        return cls(number) if number in cls._value2member_map_ else None

    @classmethod
    def coerce(cls, value: object) -> NodeLevel:
        """Accept a level enum, its integer value, or a label such as ``L2``."""
        if isinstance(value, cls):
            return value
        if isinstance(value, int) and not isinstance(value, bool):
            try:
                return cls(value)
            except ValueError:
                pass
        normalized = _level_label(value)
        if normalized is not None and normalized.isdigit():
            try:
                return cls(int(normalized))
            except ValueError:
                pass
        raise ValueError(f"unknown node level: {value!r}")


def _level_label(value: object) -> str | None:
    if isinstance(value, str):
        text = value.strip()
    elif isinstance(value, int) and not isinstance(value, bool):
        text = str(value)
    else:
        return None
    if not text:
        return None
    normalized = text.casefold().removeprefix("level")
    if normalized.startswith("l") and len(normalized) == 2:
        normalized = normalized[1:]
    return normalized


class L2StepCursor(StrEnum):
    SPEC = "spec"
    PATCH = "patch"
    TEST = "test"
    VERIFY = "verify"


class EscalationReason(StrEnum):
    """Canonical reasons an executor may hand blocked work to the operator."""

    ATTEMPTS_EXHAUSTED = "attempts_exhausted"
    SCOPE_REQUEST = "scope_request"
    REVIEW_NEEDED = "review_needed"
    BLOCKED = "blocked"
    FAILED = "failed"
    SCOPE_VIOLATION = "scope_violation"
    CONTRACT_CONFLICT = "contract_conflict"
    ENVIRONMENT = "environment"
    OTHER = "other"
    ATTEMPTS = "attempts_exhausted"
    SCOPE = "scope_request"
    REVIEW = "review_needed"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    RELEASED_TO_NATIVE = "released_to_native"


class ApprovalDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    TIMEOUT = "timeout"
    RELEASE_TO_NATIVE = "release_to_native"


class RiskTag(StrEnum):
    DESTRUCTIVE = "destructive"
    OUTSIDE_WORKTREE = "outside_worktree"
    NETWORK = "network"
    PUBLISH = "publish"
    SECRETS = "secrets"
    PRIVILEGE = "privilege"


class QuotaSeverity(StrEnum):
    OK = "ok"
    WARN = "warn"
    CRITICAL = "critical"
    UNKNOWN = "unknown"
    """No confirmed subscription window: nothing to compare, nothing to reroute."""


class JobKind(StrEnum):
    PERPLEXITY_DEEP = "perplexity_deep"
    GATE_BLAST = "gate_blast"
    CODE_PROFILE = "code_profile"
    CI_RUN = "ci_run"
    REVIEW_DIFF = "review_diff"


class JobOutcomeKind(StrEnum):
    COMPLETE = "complete"
    ACTION_REQUIRED = "action_required"
    RETRYABLE_FAILURE = "retryable_failure"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
