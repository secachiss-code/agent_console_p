"""Words of the agent-action approval policy."""

from __future__ import annotations

from enum import StrEnum


class Effect(StrEnum):
    """What a rule or a guard says about one tool call."""

    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


class ActionKind(StrEnum):
    """The class of a tool call, shared by every CLI adapter."""

    SHELL = "shell"
    EDIT = "edit"
    READ = "read"
    WEB = "web"
    MCP = "mcp"
    OTHER = "other"


class ApprovalMode(StrEnum):
    """How much the policy may decide without a person.

    ``manual`` never allows on its own, ``auto`` allows by rules and asks a
    person on a miss, ``autonomous`` refuses a miss so an unattended agent
    keeps going instead of waiting. ``allow``, ``deny`` and ``risk`` name the
    answer for an action without a rule; ``risk`` allows up to a chosen level.
    """

    MANUAL = "manual"
    AUTO = "auto"
    AUTONOMOUS = "autonomous"
    ALLOW = "allow"
    DENY = "deny"
    RISK = "risk"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RuleScope(StrEnum):
    GLOBAL = "global"
    PROJECT = "project"
    SESSION = "session"
