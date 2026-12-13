"""In-memory state of the approval service: launches, open cards, the decision log."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from domain.policies.approval_dto import ToolRequest
from domain.policies.approval_enums import RiskLevel

type Decision = tuple[str, str]
"""``allow``, ``deny``, ``ask`` or ``none`` (the CLI decides), and the reason."""
type Deliver = Callable[[str], Awaitable[bool]]
"""Send ``allow`` or ``deny`` to the CLI; True when the CLI confirmed it."""

type Started = Callable[[str, str | None], Awaitable[None]]
"""The CLI opened a provider session: its id and, when known, the path of its log."""

type Context = Callable[[], Awaitable[str]]
"""A note for the model about the project state; empty when nothing has changed."""


@dataclass(frozen=True, slots=True)
class AgentLaunch:
    """One running CLI process that may ask the daemon for decisions."""

    token: str
    project_id: str
    session_id: str
    agent: str
    root: str
    started: Started | None = field(default=None, compare=False)
    context: Context | None = field(default=None, compare=False)


@dataclass(slots=True)
class Coverage:
    """Whether AConsole sees the permission requests of one session's CLI."""

    project_id: str
    session_id: str
    agent: str
    state: str
    """``active``, ``partial``, ``lost`` or ``unavailable``."""
    detail: str = ""


@dataclass(slots=True)
class ApprovalCard:
    """A request that waits for a person in the browser."""

    id: str
    launch: AgentLaunch
    request: ToolRequest
    phase: str
    reason: str
    level: RiskLevel | None
    suggestion: str
    created_ms: int
    expires_ms: int
    native: bool
    """True when the CLI is sure to ask in its own terminal if AConsole steps back."""
    on_timeout: str
    """``none`` (hand over to the terminal) or ``deny``."""
    future: asyncio.Future[Decision] = field(repr=False)
    deliver: Deliver | None = field(default=None, repr=False)
    answering: bool = False
    gone: bool = False
    """The CLI stopped waiting while an answer was on its way."""
    overdue: bool = False
    """The time limit passed while an answer was on its way."""

    def wire(self) -> dict[str, object]:
        return {
            "id": self.id, "agent": self.launch.agent, "session_id": self.launch.session_id,
            "tool": self.request.tool, "kind": self.request.kind.value,
            "summary": self.request.summary, "command": self.request.command,
            "paths": list(self.request.paths), "detail": self.request.detail,
            "cwd": self.request.cwd, "reason": self.reason, "level": self.level,
            "suggestion": self.suggestion, "native": self.native,
            "created_ms": self.created_ms, "expires_ms": self.expires_ms,
        }


@dataclass(frozen=True, slots=True)
class DecisionEntry:
    """One line of the decision log shown in Settings."""

    at_ms: int
    agent: str
    session_id: str
    summary: str
    decision: str
    by: str
    reason: str
    level: RiskLevel | None = None
    project_id: str = ""

    def wire(self) -> dict[str, object]:
        return {"at_ms": self.at_ms, "agent": self.agent, "session_id": self.session_id,
                "summary": self.summary[:300], "decision": self.decision, "by": self.by,
                "reason": self.reason, "level": self.level}
