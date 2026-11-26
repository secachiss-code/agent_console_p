from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.node_attempt import NodeAttempt
from domain.enums.domain_enums import AttemptStatus, L2StepCursor


def _attempt(number: int = 1) -> NodeAttempt:
    return NodeAttempt("att_1", "nod_1", number, "base", "contract")


def test_first_attempt_walks_the_l2_cursor() -> None:
    attempt = _attempt()
    assert attempt.get_cursor() == L2StepCursor.SPEC
    _ = attempt.record_step(L2StepCursor.SPEC, "d1")
    _ = attempt.record_step(L2StepCursor.PATCH, "d2")
    _ = attempt.record_step(L2StepCursor.TEST, "d3")
    with pytest.raises(AconsoleError) as caught:
        attempt.mark_passed()
    assert caught.value.code == ErrorCode.NODE_TRANSITION_INVALID
    _ = attempt.record_step(L2StepCursor.VERIFY, "d4", receipt_hash="r")
    attempt.mark_passed()
    assert attempt.status == AttemptStatus.PASSED
    assert attempt.blocks[-1].prev_block_hash == attempt.blocks[-2].block_hash()


def test_retry_skips_spec() -> None:
    attempt = _attempt(2)
    assert attempt.get_cursor() == L2StepCursor.PATCH
    with pytest.raises(AconsoleError) as caught:
        _ = attempt.record_step(L2StepCursor.SPEC, "d")
    assert caught.value.code == ErrorCode.NODE_TRANSITION_INVALID


def test_state_hash_excludes_artifact_paths() -> None:
    changed = {"src/app.py": "aaa", "reports/out.txt": "bbb"}
    without_artifact = NodeAttempt.compute_state_hash({"src/app.py": "aaa"}, ())
    with_artifact = NodeAttempt.compute_state_hash(changed, ("reports",))
    assert with_artifact == without_artifact
    assert NodeAttempt.compute_state_hash(changed, ()) != without_artifact


def test_attempt_number_is_bounded() -> None:
    with pytest.raises(AconsoleError) as caught:
        _ = _attempt(5)
    assert caught.value.code == ErrorCode.ATTEMPTS_EXHAUSTED
