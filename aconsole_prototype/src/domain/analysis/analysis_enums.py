"""Vocabulary of the live project analysis."""

from __future__ import annotations

from enum import StrEnum


class FileState(StrEnum):
    """What the index knows about the current bytes of one file."""

    PARSED = "parsed"
    TEXT = "text"
    SYNTAX_ERROR = "syntax_error"
    UNREADABLE = "unreadable"
    TOO_LARGE = "too_large"


class CheckKind(StrEnum):
    LINT = "lint"
    SECURITY = "security"
    PROFILE = "profile"


class CheckScope(StrEnum):
    FILE = "file"
    PROJECT = "project"


class CheckTrigger(StrEnum):
    ON_CHANGE = "on_change"
    MANUAL = "manual"


class RunState(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    UNAVAILABLE = "unavailable"
    CANCELLED = "cancelled"


class TargetState(StrEnum):
    """Freshness of the report for the newest inputs of one check scope."""

    PENDING = "pending"
    FRESH = "fresh"
    FAILED = "failed"


class ProjectHealth(StrEnum):
    """One word for the whole project; anything but ``clean`` is not a pass."""

    UPDATING = "updating"
    NO_CHECKS = "no_checks"
    PARTIAL = "partial"
    FINDINGS = "findings"
    CLEAN = "clean"


class SessionMark(StrEnum):
    """How a current finding relates to the baseline of one session."""

    NEW = "new"
    WORSE = "worse"
    KNOWN = "known"
    NO_BASE = "no_base"
