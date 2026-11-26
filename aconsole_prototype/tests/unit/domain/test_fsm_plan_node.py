from __future__ import annotations

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import ActorRole, NodeStatus


def _node() -> PlanNode:
    return PlanNode("nod_1", "pln_1", "leaf", 1, ("src/leaf.py",))


def test_claim_fence_blast_and_recovery() -> None:
    node = _node()
    fence = node.claim("tab_a", "lease_1", ttl_seconds=10)
    assert fence == 1
    assert node.status == NodeStatus.IN_PROGRESS
    with pytest.raises(AconsoleError) as stale:
        node.assert_active_lease(0, now_s=node.lease_expires_at)
    assert stale.value.code == ErrorCode.LEASE_STALE_FENCE
    node.assert_active_lease(fence, now_s=node.lease_expires_at)
    with pytest.raises(AconsoleError) as expired:
        node.assert_active_lease(fence, now_s=node.lease_expires_at + 1)
    assert expired.value.code == ErrorCode.LEASE_EXPIRED
    node.handle_blast_verdict(False)
    assert node.status == NodeStatus.FAILED
    node.accept_commit(ActorRole.HUMAN, "abc", "report://1")
    assert node.status == NodeStatus.ACCEPTED
    with pytest.raises(AconsoleError) as caught:
        node.cancel(ActorRole.HUMAN)
    assert caught.value.code == ErrorCode.NODE_TRANSITION_INVALID


def test_supersede_from_pending_does_not_require_attempts() -> None:
    node = _node()
    node.mark_superseded(ActorRole.HUMAN, "nod_2")
    assert node.status == NodeStatus.SUPERSEDED
    assert node.superseded_by_node_id == "nod_2"


def test_attempt_budget_blocks_return_to_queue() -> None:
    node = _node()
    node.attempts_used = 4
    node.status = NodeStatus.FAILED
    with pytest.raises(AconsoleError) as caught:
        node.return_to_queue(ActorRole.HUMAN)
    assert caught.value.code == ErrorCode.ATTEMPTS_EXHAUSTED


@settings(max_examples=20, deadline=None)
@given(st.integers(min_value=0, max_value=30))
def test_wrong_fence_is_rejected(bad_fence: int) -> None:
    node = _node()
    fence = node.claim("tab_a", "lease_1")
    _ = assume(bad_fence != fence)
    with pytest.raises(AconsoleError) as caught:
        node.assert_active_lease(bad_fence, now_s=node.lease_expires_at)
    assert caught.value.code == ErrorCode.LEASE_STALE_FENCE
