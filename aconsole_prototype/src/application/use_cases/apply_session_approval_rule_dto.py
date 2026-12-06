"""Public values of the T10 session approval rule boundary."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar, final, override

from domain.entities.session_approval_rule import SessionApprovalRule as ApprovalRule
from domain.enums.domain_enums import ApprovalDecision

_ALLOW = "allow"
_DENY = "deny"
_PENDING = "pending"
_VALUES = frozenset((_ALLOW, _DENY, _PENDING))


@dataclass(frozen=True, slots=True, init=False)
class Scope:
    """The confirmed tool scope of one approval request.

    ``paths`` holds the requested file or command scopes before the existing
    ``ScopePolicy`` parser normalizes them. ``tool_name`` is empty when the
    caller only supplies a path; matching then skips the tool filter.
    """

    tool_name: str
    paths: tuple[str, ...]

    def __init__(
        self,
        *args: str | Sequence[str],
        tool_name: str = "",
        tool: str | None = None,
        path: str | Sequence[str] | None = None,
        paths: str | Sequence[str] | None = None,
        scope: str | Sequence[str] | None = None,
    ) -> None:
        positional = tuple(args)
        if len(positional) == 1:
            if path is None and paths is None and scope is None:
                path = positional[0]
        elif len(positional) == 2:
            if path is None and paths is None and scope is None and not tool_name and tool is None:
                first, second = positional
                if not isinstance(first, str) or not isinstance(second, str):
                    raise TypeError("Scope expects text tool and path")
                tool = first
                path = second
        elif positional:
            raise TypeError("Scope accepts at most one tool and one path")
        chosen_tool = tool if tool is not None else tool_name
        chosen_paths = path if path is not None else paths if paths is not None else scope
        source = () if chosen_paths is None else (chosen_paths,)
        object.__setattr__(self, "tool_name", chosen_tool.strip())
        object.__setattr__(self, "paths", _text_paths(source))

    @property
    def path(self) -> str:
        """The first requested path, or an empty string when there is none."""
        return self.paths[0] if self.paths else ""

    @property
    def scope(self) -> str:
        """Alias used by callers that name the request scope ``scope``."""
        return self.path

    @property
    def tool(self) -> str:
        """Alias used by callers that name the request tool ``tool``."""
        return self.tool_name


def _text_paths(source: tuple[str | Sequence[str], ...]) -> tuple[str, ...]:
    values: list[str] = []
    for item in source:
        if isinstance(item, str):
            if item:
                values.append(item)
            continue
        values.extend(part for part in item if part)
    return tuple(values)


@final
class RuleVerdict:
    """The result of matching one request against the remembered rules.

    ``ALLOW`` and ``DENY`` are matched singletons, ``PENDING`` is the miss that
    leaves the request with T07. The class deliberately compares like its wire
    text and like an :class:`ApprovalDecision` so adapters can use either form.
    """

    __slots__ = ("rule", "value")

    ALLOW: ClassVar[RuleVerdict]
    DENY: ClassVar[RuleVerdict]
    PENDING: ClassVar[RuleVerdict]

    def __init__(self, value: str | ApprovalDecision, rule: ApprovalRule | None = None) -> None:
        text = value.value if isinstance(value, ApprovalDecision) else value
        if text not in _VALUES:
            raise ValueError(f"unsupported rule verdict: {value!r}")
        self.value: str = text
        self.rule: ApprovalRule | None = rule

    @property
    def decision(self) -> ApprovalDecision | None:
        """The approval decision, or ``None`` when the request stays pending."""
        if self.value == _ALLOW:
            return ApprovalDecision.ALLOW
        if self.value == _DENY:
            return ApprovalDecision.DENY
        return None

    @property
    def behavior(self) -> ApprovalDecision | None:
        """Alias for the decision-shaped result."""
        return self.decision

    @property
    def status(self) -> str:
        """The wire value: ``allow``, ``deny`` or ``pending``."""
        return self.value

    @property
    def name(self) -> str:
        """The upper-case spelling used by enum-like callers."""
        return self.value.upper()

    @property
    def pending(self) -> bool:
        """True only for the miss that does not settle the request."""
        return self.value == _PENDING

    @property
    def matched(self) -> bool:
        """True when a stored rule produced an Allow or Deny."""
        return self.value != _PENDING

    @property
    def allowed(self) -> bool:
        """True for an effective Allow."""
        return self.value == _ALLOW

    @property
    def denied(self) -> bool:
        """True for an effective Deny."""
        return self.value == _DENY

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, RuleVerdict):
            return self.value == other.value
        if isinstance(other, ApprovalDecision):
            return self.decision is other
        if isinstance(other, str):
            return self.value == other
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self.value)

    @override
    def __str__(self) -> str:
        return self.value

    @override
    def __repr__(self) -> str:
        return f"RuleVerdict({self.value!r})"


RuleVerdict.ALLOW = RuleVerdict(_ALLOW)
RuleVerdict.DENY = RuleVerdict(_DENY)
RuleVerdict.PENDING = RuleVerdict(_PENDING)


__all__ = ["ApprovalRule", "RuleVerdict", "Scope"]
