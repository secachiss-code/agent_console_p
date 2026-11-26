from __future__ import annotations

import time
from dataclasses import dataclass

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus, RiskTag


@dataclass(slots=True)
class ApprovalRecord:
    approval_id: str
    nonce: str
    tab_id: str
    tool_name: str
    input_sha256: str
    risk_tags: tuple[RiskTag, ...]
    created_at_epoch_s: float
    hold_seconds: int = 540
    status: ApprovalStatus = ApprovalStatus.PENDING
    remember_for_tab: bool = False

    def decide(
        self,
        decision: ApprovalDecision,
        provided_nonce: str,
        remember_for_tab: bool = False,
        now_epoch_s: float | None = None,
    ) -> ApprovalStatus:
        if self.status != ApprovalStatus.PENDING:
            raise AconsoleError(
                code=ErrorCode.APPROVAL_NOT_FOUND,
                category=ErrorCategory.SECURITY,
                message=f"Approval '{self.approval_id}' already resolved as '{self.status.value}'",
            )
        if provided_nonce != self.nonce:
            raise AconsoleError(
                code=ErrorCode.CONFIRM_TOKEN_INVALID,
                category=ErrorCategory.SECURITY,
                message="Approval nonce mismatch (stale UI card)",
            )
        now = time.time() if now_epoch_s is None else now_epoch_s
        if (now - self.created_at_epoch_s) > self.hold_seconds:
            self.status = ApprovalStatus.EXPIRED
            raise AconsoleError(
                code=ErrorCode.APPROVAL_EXPIRED,
                category=ErrorCategory.SECURITY,
                message="Approval hold window expired; all decision buttons are locked",
                hint="Answer directly in the agent terminal (fail-to-native)",
            )
        if decision == ApprovalDecision.ALLOW:
            self.status = ApprovalStatus.APPROVED
            self.remember_for_tab = remember_for_tab
        elif decision == ApprovalDecision.DENY:
            self.status = ApprovalStatus.REJECTED
            self.remember_for_tab = remember_for_tab
        elif decision == ApprovalDecision.RELEASE_TO_NATIVE:
            self.status = ApprovalStatus.RELEASED_TO_NATIVE
        else:
            self.status = ApprovalStatus.EXPIRED
        return self.status
