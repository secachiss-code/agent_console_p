"""In-memory state of the approval service: launches, open cards, the decision log."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from domain.policies.approval_dto import ToolRequest


@dataclass(frozen=True, slots=True)
class AgentLaunch:
    """One running CLI process that may ask the daemon for decisions."""

    token: str
    project_id: str
    session_id: str
    agent: str
    root: str


@dataclass(slots=True)
class ApprovalCard:
    """A request that waits for a person in the browser."""

    id: str
    launch: AgentLaunch
    request: ToolRequest
    reason: str
    suggestion: str
    created_ms: int
    expires_ms: int
    future: asyncio.Future[str] = field(repr=False)

    def wire(self) -> dict[str, object]:
        return {
            "id": self.id, "agent": self.launch.agent, "session_id": self.launch.session_id,
            "tool": self.request.tool, "kind": self.request.kind.value,
            "summary": self.request.summary, "command": self.request.command,
            "paths": list(self.request.paths), "detail": self.request.detail,
            "reason": self.reason, "suggestion": self.suggestion,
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

    def wire(self) -> dict[str, object]:
        return {"at_ms": self.at_ms, "agent": self.agent, "session_id": self.session_id,
                "summary": self.summary[:300], "decision": self.decision, "by": self.by,
                "reason": self.reason}
