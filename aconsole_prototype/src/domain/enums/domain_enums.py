from __future__ import annotations

from enum import StrEnum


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


class L2StepCursor(StrEnum):
    SPEC = "spec"
    PATCH = "patch"
    TEST = "test"
    VERIFY = "verify"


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


class JobKind(StrEnum):
    PERPLEXITY_DEEP = "perplexity_deep"
    GATE_BLAST = "gate_blast"
    CODE_PROFILE = "code_profile"
    CI_RUN = "ci_run"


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
