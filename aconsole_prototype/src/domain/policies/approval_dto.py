"""Values of the agent-action approval policy."""

from __future__ import annotations

from dataclasses import dataclass, field

from domain.policies.approval_enums import ActionKind, ApprovalMode, Effect, RiskLevel, RuleScope

KNOWN_AGENTS = ("claude", "codex", "opencode")


@dataclass(frozen=True, slots=True)
class ToolRequest:
    """One tool call in a CLI-neutral shape.

    ``paths`` are absolute. ``command`` is the shell text for ``shell`` calls,
    ``detail`` a URL, query, or other short context for the person. ``cwd`` is
    where the command runs; it may differ from the project root.
    """

    agent: str
    tool: str
    kind: ActionKind
    command: str = ""
    paths: tuple[str, ...] = ()
    detail: str = ""
    cwd: str = ""
    recognized: bool = True
    """False when the CLI sent a shape the reader does not understand."""
    escalated: bool = False
    """The agent asked to run outside its own sandbox."""
    question: bool = False
    """The agent asks the person something; only the CLI can show and return the answer."""
    internal: bool = False
    """The agent's own bookkeeping (plans, questions); it touches nothing itself."""
    own: bool = False
    """A read-only project method of AConsole itself."""
    linked: tuple[str, ...] = ()
    """Real targets, outside the project, of links that a shell command names."""

    @property
    def summary(self) -> str:
        if self.command:
            return self.command
        if self.paths:
            return " ".join(self.paths)
        return f"{self.tool} {self.detail}".strip()


@dataclass(frozen=True, slots=True)
class Verdict:
    """The policy answer. ``effect`` is ``None`` when the policy has no opinion."""

    effect: Effect | None
    reason: str = ""
    source: str = ""
    level: RiskLevel | None = None


@dataclass(frozen=True, slots=True)
class ApprovalRule:
    """A remembered Allow, Deny, or Ask.

    ``pattern`` is a command prefix for ``shell`` (tokens may use ``*``), a path
    glob for ``edit`` and ``read`` (relative to the project root), and a tool
    name glob otherwise. An empty ``kind``, ``agent``, or ``pattern`` matches all.
    """

    id: str
    effect: Effect
    kind: str = ""
    pattern: str = ""
    agent: str = ""
    scope: RuleScope = RuleScope.GLOBAL
    project_id: str = ""
    session_id: str = ""
    created_ms: int = 0


def _all_agents() -> dict[str, bool]:
    return dict.fromkeys(KNOWN_AGENTS, True)


@dataclass(frozen=True, slots=True)
class ApprovalSettings:
    """User settings of the approval feature (one set per daemon)."""

    enabled: bool = True
    mode: ApprovalMode = ApprovalMode.AUTO
    timeout_s: int = 300
    on_timeout: str = "native"
    auto_read: bool = True
    auto_edit: bool = False
    auto_safe_shell: bool = True
    agents: dict[str, bool] = field(default_factory=_all_agents)
    risk_threshold: RiskLevel = RiskLevel.LOW

    def covers(self, agent: str) -> bool:
        return self.enabled and self.agents.get(agent, False)


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Where a request comes from: used to pick rules and resolve paths."""

    root: str
    project_id: str
    session_id: str
