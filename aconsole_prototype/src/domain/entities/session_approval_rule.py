from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import ApprovalDecision


@dataclass(frozen=True, slots=True)
class SessionApprovalRule:
    tab_id: str
    tool_name: str
    command_prefix: str
    behavior: ApprovalDecision
