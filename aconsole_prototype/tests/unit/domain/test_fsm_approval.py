from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.approval_record import ApprovalRecord
from domain.entities.session_approval_rule import SessionApprovalRule
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus, RiskTag


def _record() -> ApprovalRecord:
    return ApprovalRecord(
        approval_id="apr_1",
        nonce="nonce",
        tab_id="tab_1",
        tool_name="shell",
        input_sha256="abc",
        risk_tags=(RiskTag.NETWORK,),
        created_at_epoch_s=1_000.0,
    )


def test_allow_and_deny_can_both_be_remembered() -> None:
    allowed = _record()
    assert allowed.decide(ApprovalDecision.ALLOW, "nonce", True, now_epoch_s=1_100.0) == (
        ApprovalStatus.APPROVED
    )
    assert allowed.remember_for_tab
    denied = _record()
    assert denied.decide(ApprovalDecision.DENY, "nonce", True, now_epoch_s=1_200.0) == (
        ApprovalStatus.REJECTED
    )
    assert denied.remember_for_tab
    rule = SessionApprovalRule("tab_1", "shell", "rm", ApprovalDecision.DENY)
    assert rule.behavior == ApprovalDecision.DENY


def test_hold_window_locks_every_decision() -> None:
    record = _record()
    with pytest.raises(AconsoleError) as caught:
        _ = record.decide(ApprovalDecision.ALLOW, "nonce", False, now_epoch_s=1_000.0 + 541)
    assert caught.value.code == ErrorCode.APPROVAL_EXPIRED
    assert record.status == ApprovalStatus.EXPIRED
    with pytest.raises(AconsoleError) as again:
        _ = record.decide(ApprovalDecision.DENY, "nonce", False, now_epoch_s=1_100.0)
    assert again.value.code == ErrorCode.APPROVAL_NOT_FOUND


def test_nonce_mismatch() -> None:
    with pytest.raises(AconsoleError) as caught:
        _ = _record().decide(ApprovalDecision.ALLOW, "other", False, now_epoch_s=1_010.0)
    assert caught.value.code == ErrorCode.CONFIRM_TOKEN_INVALID
