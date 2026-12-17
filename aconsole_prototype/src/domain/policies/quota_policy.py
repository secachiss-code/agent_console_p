from __future__ import annotations

from domain.enums.domain_enums import QuotaSeverity
from domain.policies.pace_verdict import PaceVerdict
from domain.policies.quota_window_state import QuotaWindowState


class QuotaPolicy:
    """Sliding-window pace. Critical Claude/Codex leaves reroute to a fallback."""

    def __init__(self, warn_pct: float = 80.0, critical_pct: float = 95.0) -> None:
        self._warn_pct: float = warn_pct
        self._critical_pct: float = critical_pct

    def evaluate(self, state: QuotaWindowState, is_leaf_l2_task: bool) -> PaceVerdict:
        if state.utilization_pct is None:
            return PaceVerdict(
                severity=QuotaSeverity.UNKNOWN,
                should_reroute=False,
                fallback_provider=None,
                reason=f"{state.provider_id} {state.window_kind}: no confirmed window",
            )
        if state.utilization_pct >= self._critical_pct:
            fallback = _fallback(state.provider_id, is_leaf_l2_task)
            reached = f"{state.provider_id} {state.window_kind} at {state.utilization_pct:.1f}%"
            return PaceVerdict(
                severity=QuotaSeverity.CRITICAL,
                should_reroute=fallback is not None,
                fallback_provider=fallback,
                reason=reached,
            )
        if state.utilization_pct >= self._warn_pct:
            warning = f"{state.provider_id} {state.window_kind} warn {state.utilization_pct:.1f}%"
            return PaceVerdict(
                severity=QuotaSeverity.WARN,
                should_reroute=False,
                fallback_provider=None,
                reason=warning,
            )
        return PaceVerdict(
            severity=QuotaSeverity.OK,
            should_reroute=False,
            fallback_provider=None,
            reason="Within normal pace",
        )


def _fallback(provider_id: str, is_leaf_l2_task: bool) -> str | None:
    if not is_leaf_l2_task:
        return None
    if provider_id in ("claude", "codex"):
        return "opencode"
    if provider_id == "opencode":
        return "chatgpt_instant"
    return None
