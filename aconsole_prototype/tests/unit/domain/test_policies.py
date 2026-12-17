from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import QuotaSeverity
from domain.policies.gate_profile_spec import GateProfileSpec
from domain.policies.gate_profile_validator import GateProfileValidator
from domain.policies.quota_policy import QuotaPolicy
from domain.policies.quota_window_state import QuotaWindowState
from domain.policies.scope_policy import ScopePolicy

_GATE = GateProfileSpec(
    format_argv=("ruff", "format"),
    fix_argv=("ruff", "check", "--fix"),
    lint_argv=("ruff", "check"),
    types_argv=("basedpyright",),
    tests_argv=("pytest",),
)


def test_scope_contains_nested_child() -> None:
    assert ScopePolicy.scope_contains(("src",), ("src/aconsole/app.py",))
    assert not ScopePolicy.scope_contains(("src",), ("docs/readme.md",))
    assert not ScopePolicy.scope_contains((), ("src/a.py",))


def test_gate_profile_requires_five_commands() -> None:
    GateProfileValidator.require_complete("root", _GATE.as_mapping())
    broken = dict(_GATE.as_mapping())
    broken["tests"] = ()
    with pytest.raises(AconsoleError) as caught:
        GateProfileValidator.require_complete("root", broken)
    assert caught.value.code == ErrorCode.INVALID_PARAMS


def test_l1_cannot_override_gate_or_leave_parent() -> None:
    with pytest.raises(AconsoleError) as caught:
        ScopePolicy.validate_node_contract(
            node_key="leaf",
            level=1,
            paths=("src/a.py",),
            parent_paths=("src",),
            invariants="keep",
            gate_profile=None,
        )
    assert caught.value.code == ErrorCode.INVALID_PARAMS
    with pytest.raises(AconsoleError) as escaped:
        ScopePolicy.validate_node_contract(
            node_key="leaf",
            level=1,
            paths=("docs/a.py",),
            parent_paths=("src",),
            invariants=None,
            gate_profile=None,
        )
    assert escaped.value.code == ErrorCode.SCOPE_VIOLATION


def test_quota_reroutes_critical_leaf() -> None:
    policy = QuotaPolicy()
    critical = policy.evaluate(
        QuotaWindowState("claude", "5h", 96.0),
        is_leaf_l2_task=True,
    )
    assert critical.severity == QuotaSeverity.CRITICAL
    assert critical.should_reroute
    assert critical.fallback_provider == "opencode"
    nested = policy.evaluate(
        QuotaWindowState("opencode", "5h", 95.0),
        is_leaf_l2_task=True,
    )
    assert nested.fallback_provider == "chatgpt_instant"
    warn = policy.evaluate(QuotaWindowState("codex", "7d", 80.0), is_leaf_l2_task=True)
    assert warn.severity == QuotaSeverity.WARN
    assert not warn.should_reroute
    idle = policy.evaluate(QuotaWindowState("claude", "5h", 10.0), is_leaf_l2_task=False)
    assert idle.severity == QuotaSeverity.OK
    unknown = policy.evaluate(QuotaWindowState("claude", "5h", None), is_leaf_l2_task=True)
    assert unknown.severity == QuotaSeverity.UNKNOWN
    assert not unknown.should_reroute


@settings(max_examples=30, deadline=None)
@given(st.text(alphabet="abc", min_size=1, max_size=6))
def test_child_path_stays_inside_parent(name: str) -> None:
    assert ScopePolicy.scope_contains((name,), (f"{name}/child.py",))
    assert ScopePolicy.paths_overlap((name,), (f"{name}/child.py",))
