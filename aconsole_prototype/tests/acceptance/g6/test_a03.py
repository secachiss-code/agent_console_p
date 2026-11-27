from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.node_attempt import NodeAttempt
from domain.policies.scope_policy import ScopePolicy


def test_overlap_is_a_component_prefix() -> None:
    assert ScopePolicy.paths_overlap(("src/a",), ("src/ab",)) is False
    assert ScopePolicy.paths_overlap(("src/ab",), ("src/a",)) is False
    assert ScopePolicy.paths_overlap(("src/a",), ("src/a/b",)) is True
    assert ScopePolicy.paths_overlap(("src/a/b",), ("src/a",)) is True
    assert ScopePolicy.paths_overlap(("./src/a",), ("src/a/b",)) is True
    assert ScopePolicy.paths_overlap(("src/a/b",), ("./src/a",)) is True


def test_containment_uses_the_same_components() -> None:
    assert ScopePolicy.normalize_prefix("./src/a") == ("src", "a")
    assert ScopePolicy.normalize_prefix("src/./a/") == ("src", "a")
    assert ScopePolicy.scope_contains(("src/a",), ("src/a/b",))
    assert not ScopePolicy.scope_contains(("src/a",), ("src/ab",))
    assert ScopePolicy.scope_contains(("./src",), ("src/aconsole/app.py",))
    assert not ScopePolicy.scope_contains(("src",), ("docs/readme.md",))
    assert not ScopePolicy.scope_contains((), ("src/a.py",))


def test_parent_component_is_scope_violation() -> None:
    with pytest.raises(AconsoleError) as canonical:
        _ = ScopePolicy.normalize_prefix("../a")
    assert canonical.value.code == ErrorCode.SCOPE_VIOLATION
    with pytest.raises(AconsoleError) as overlap:
        _ = ScopePolicy.paths_overlap(("../a",), ("a",))
    assert overlap.value.code == ErrorCode.SCOPE_VIOLATION
    with pytest.raises(AconsoleError) as contained:
        _ = ScopePolicy.scope_contains(("a",), ("./../a",))
    assert contained.value.code == ErrorCode.SCOPE_VIOLATION


def test_node_attempt_filters_artifacts_by_component() -> None:
    changed = {"src/a/b.py": "nested", "src/ab.py": "sibling"}
    sibling_only = NodeAttempt.compute_state_hash({"src/ab.py": "sibling"}, ())
    assert NodeAttempt.compute_state_hash(changed, ("src/a",)) == sibling_only
    assert NodeAttempt.compute_state_hash(changed, ("src/ab",)) == NodeAttempt.compute_state_hash(
        changed, ()
    )
    with pytest.raises(AconsoleError) as caught:
        _ = NodeAttempt.compute_state_hash({"src/a.py": "digest"}, ("../a",))
    assert caught.value.code == ErrorCode.SCOPE_VIOLATION
