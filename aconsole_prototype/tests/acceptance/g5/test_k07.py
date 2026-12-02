"""K07: select an available model profile by level and current quota.

The test builds L2 profiles from configuration and evaluates the real
``QuotaPolicy`` against an OpenCode window. Below the critical threshold the
available OpenCode profile is selected. At the critical threshold the policy
names a fallback provider; K07 selects that configured fallback and never
reuses OpenCode. Without a usable fallback the decision is an explicit pause
returned before any launch.

The boundary checks cover an unavailable OpenCode, an unavailable fallback,
profiles for another level, an incompatible capability set, configured order,
and the separate provider cursors kept in the routing decision.
"""

from __future__ import annotations

from typing import cast

import pytest

from application.use_cases.route_model_profile import (
    ModelProfile,
    NodeLevel,
    ProviderCursor,
    RoutingDecision,
    choose,
)
from domain.enums.domain_enums import QuotaSeverity
from domain.policies.pace_verdict import PaceVerdict
from domain.policies.quota_policy import QuotaPolicy
from domain.policies.quota_window_state import QuotaWindowState

_SESSION = "ses_k07_model_route"
_OPENCODE_CURSOR = "cursor-opencode-7"
_CLAUDE_CURSOR = "cursor-claude-3"
_CHATGPT_CURSOR = "cursor-chatgpt-2"

_POLICY = QuotaPolicy(warn_pct=80.0, critical_pct=95.0)
_L2 = frozenset({NodeLevel.L2})


def test_l2_selects_opencode_then_configured_fallback_at_critical_quota() -> None:
    profiles = _profiles()

    normal = _POLICY.evaluate(_window("opencode", 50.0), is_leaf_l2_task=True)
    before = choose(NodeLevel.L2, normal, profiles)

    assert normal.severity is QuotaSeverity.OK
    assert before.paused is False
    assert before.profile is not None
    assert before.provider_id == "opencode"
    assert before.profile_id == "profile-opencode"
    assert before.session_id == _SESSION
    assert before.cursor_for("opencode") == _OPENCODE_CURSOR
    assert before.cursor_for("claude") == _CLAUDE_CURSOR
    assert before.cursor_for("chatgpt_instant") == _CHATGPT_CURSOR

    critical = _POLICY.evaluate(_window("opencode", 99.0), is_leaf_l2_task=True)
    after = choose(NodeLevel.L2, critical, profiles)

    assert critical.severity is QuotaSeverity.CRITICAL
    assert critical.should_reroute is True
    assert critical.fallback_provider == "chatgpt_instant"
    assert after.paused is False
    assert after.profile is not None
    assert after.provider_id == "chatgpt_instant"
    assert after.provider_id != before.provider_id
    assert after.session_id == _SESSION
    assert after.cursor_for("opencode") == _OPENCODE_CURSOR
    assert after.cursor_for("chatgpt_instant") == _CHATGPT_CURSOR


def test_l2_pauses_when_no_configured_fallback_is_usable() -> None:
    critical = _POLICY.evaluate(_window("opencode", 99.0), is_leaf_l2_task=True)
    opencode = _opencode(available=True)

    no_fallback = choose(NodeLevel.L2, critical, (opencode,))
    unavailable_fallback = choose(
        NodeLevel.L2,
        critical,
        (opencode, _fallback(available=False)),
    )
    wrong_level_fallback = choose(
        NodeLevel.L2,
        critical,
        (opencode, _fallback(levels=frozenset({NodeLevel.L1}))),
    )

    for decision in (no_fallback, unavailable_fallback, wrong_level_fallback):
        assert decision.paused is True
        assert decision.profile is None
        assert decision.selected is None
        assert decision.provider_id is None
        assert decision.reason.startswith("pause:")


def test_unavailable_opencode_uses_fallback_and_unavailable_primary_never_launches() -> None:
    normal = _POLICY.evaluate(_window("opencode", 10.0), is_leaf_l2_task=True)

    fallback = choose(
        NodeLevel.L2,
        normal,
        (_opencode(available=False), _fallback(available=True)),
    )
    paused = choose(
        NodeLevel.L2,
        normal,
        (_opencode(available=False), _fallback(available=False)),
    )

    assert fallback.provider_id == "chatgpt_instant"
    assert fallback.paused is False
    assert paused.paused is True
    assert paused.profile is None


def test_configured_order_level_scope_and_capabilities_decide_the_profile() -> None:
    normal = _POLICY.evaluate(_window("opencode", 10.0), is_leaf_l2_task=True)
    l0_first = ModelProfile(
        profile_id="profile-l0",
        provider_id="claude",
        levels=frozenset({NodeLevel.L0}),
        available=True,
    )
    first_primary = ModelProfile(
        profile_id="profile-first",
        provider_id="codex",
        levels=frozenset({NodeLevel.L2}),
        available=True,
    )
    incompatible = ModelProfile(
        profile_id="profile-incompatible",
        provider_id="chatgpt_instant",
        levels=frozenset({NodeLevel.L2}),
        available=True,
        capabilities=frozenset({"read"}),
        required_capabilities=frozenset({"write"}),
    )
    second_primary = _opencode(available=True)

    decision = choose(
        NodeLevel.L2,
        normal,
        (l0_first, first_primary, incompatible, second_primary),
    )

    assert decision.profile_id == "profile-first"
    assert decision.provider_id == "codex"


def test_only_a_configured_fallback_is_used_and_fallback_order_is_stable() -> None:
    critical = PaceVerdict(
        severity=QuotaSeverity.CRITICAL,
        should_reroute=True,
        fallback_provider="unknown_provider",
        reason="fixture",
    )
    first_fallback = _fallback(profile_id="profile-fallback-a", provider_id="a")
    second_fallback = _fallback(profile_id="profile-fallback-b", provider_id="b")
    primary = _opencode(available=True)

    fallback = choose(
        NodeLevel.L2,
        critical,
        (primary, first_fallback, second_fallback),
    )
    no_configured_fallback = choose(
        NodeLevel.L2,
        critical,
        (primary, _fallback(available=True, fallback=False)),
    )

    assert fallback.profile_id == "profile-fallback-a"
    assert fallback.provider_id == "a"
    assert no_configured_fallback.paused is True
    assert no_configured_fallback.profile is None


def test_critical_without_reroute_pauses_before_launch() -> None:
    critical = PaceVerdict(
        severity=QuotaSeverity.CRITICAL,
        should_reroute=False,
        fallback_provider=None,
        reason="fixture",
    )

    decision = choose(NodeLevel.L2, critical, (_opencode(available=True), _fallback()))

    assert decision == RoutingDecision(
        profile=None,
        reason=decision.reason,
        paused=True,
        session_id=_SESSION,
        provider_cursors={
            "opencode": _OPENCODE_CURSOR,
            "claude": _CLAUDE_CURSOR,
            "chatgpt_instant": _CHATGPT_CURSOR,
        },
    )


def test_provider_cursors_are_separate_and_aliases_remain_read_only() -> None:
    normal = _POLICY.evaluate(_window("opencode", 10.0), is_leaf_l2_task=True)
    decision = choose(NodeLevel.L2, normal, _profiles())

    assert decision.cursors is decision.provider_cursors
    assert (
        decision.provider_cursors["opencode"]
        != decision.provider_cursors["claude"]
        != decision.provider_cursors["chatgpt_instant"]
    )
    with pytest.raises(TypeError):
        cast(dict[str, str], decision.provider_cursors)["opencode"] = "moved"


def test_provider_cursor_entries_can_be_read_from_the_decision() -> None:
    normal = _POLICY.evaluate(_window("opencode", 10.0), is_leaf_l2_task=True)
    decision = choose(NodeLevel.L2, normal, _profiles())

    assert ProviderCursor("opencode", _OPENCODE_CURSOR).provider_id == "opencode"
    assert decision.cursor_for("chatgpt_instant") == _CHATGPT_CURSOR
    assert decision.cursor_for("missing") is None


def _profiles() -> tuple[ModelProfile, ...]:
    l0 = ModelProfile(
        profile_id="profile-l0",
        provider_id="claude",
        levels=frozenset({NodeLevel.L0}),
        session_id=_SESSION,
        provider_cursors={"claude": _CLAUDE_CURSOR},
    )
    return (l0, _opencode(), _fallback())


def _opencode(*, available: bool = True) -> ModelProfile:
    return ModelProfile(
        profile_id="profile-opencode",
        provider_id="opencode",
        levels=frozenset({NodeLevel.L2}),
        available=available,
        session_id=_SESSION,
        provider_cursors={"opencode": _OPENCODE_CURSOR, "claude": _CLAUDE_CURSOR},
    )


def _fallback(
    *,
    profile_id: str = "profile-chatgpt",
    provider_id: str = "chatgpt_instant",
    available: bool = True,
    levels: frozenset[NodeLevel] = _L2,
    fallback: bool = True,
) -> ModelProfile:
    return ModelProfile(
        profile_id=profile_id,
        provider_id=provider_id,
        levels=levels,
        available=available,
        fallback=fallback,
        session_id=_SESSION,
        provider_cursors={
            "opencode": _OPENCODE_CURSOR,
            "claude": _CLAUDE_CURSOR,
            "chatgpt_instant": _CHATGPT_CURSOR,
        },
    )


def _window(provider_id: str, percent: float) -> QuotaWindowState:
    return QuotaWindowState(
        provider_id=provider_id,
        window_kind="5h",
        utilization_pct=percent,
    )
