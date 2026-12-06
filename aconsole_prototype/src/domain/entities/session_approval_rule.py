"""One remembered Allow or Deny for a confirmed session scope.

The durable row keeps ``session_id``, ``tool_name``, ``command_prefix`` and
``behavior``. The optional fields below let the T10 application boundary carry
the normalized scope and risk tag without a second storage shape. Older
callers that construct the four positional fields keep the same meaning.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import ApprovalDecision


@dataclass(frozen=True, slots=True)
class SessionApprovalRule:
    """A session-scoped decision that may answer a later approval request."""

    tab_id: str = ""
    tool_name: str = ""
    command_prefix: str = ""
    behavior: ApprovalDecision = ApprovalDecision.DENY
    rule_id: str = ""
    session_id: str = ""
    risk_tag: str = ""
    risk_tags: tuple[str, ...] = ()
    scope: str = ""
    created_at_epoch_ms: int = 0

    @property
    def decision(self) -> ApprovalDecision:
        """Alias used by callers that spell the stored behavior as a decision."""
        return self.behavior

    @property
    def effective_scope(self) -> str:
        """Return the explicit T10 scope, falling back to the stored prefix."""
        return self.scope or self.command_prefix

    @property
    def effective_session(self) -> str:
        """Return the session id, falling back to the legacy tab key."""
        return self.session_id or self.tab_id

    @property
    def risk_values(self) -> tuple[str, ...]:
        """Return every risk tag that narrows this rule."""
        values: list[str] = []
        if self.risk_tag:
            values.append(self.risk_tag)
        values.extend(tag for tag in self.risk_tags if tag)
        return tuple(dict.fromkeys(values))


__all__ = ["SessionApprovalRule"]
