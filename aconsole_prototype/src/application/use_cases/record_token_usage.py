"""Apply one token-usage fact and project the committed aggregate.

D10 reserves one unique ``event_fingerprint`` per observed provider event.
D16 writes through that key: the telemetry port performs
``INSERT ... ON CONFLICT DO NOTHING`` in the project's
own writer transaction and reports whether a row was inserted. A repeated
delivery therefore cannot add its counters twice. The aggregate is a
projection over committed rows, so a rolled-back insert leaves no trace and
the next delivery of the same event is accepted.

The fingerprint names the provider event, not the local row. The same
upstream id in another provider session or tab therefore addresses another
row. For an existing fingerprint the persisted payload is compared with the
incoming one; the repeat is idempotent only when every stored field matches.
``fresh_input_tokens`` and ``cache_read_tokens`` stay separate. The cache
read share uses the whole input as its denominator; a zero denominator has no
defined share and is returned as ``None``. The cache read share is not the
use of a subscription: without a confirmed quota window the state carries no
utilization and ``QuotaPolicy`` answers ``UNKNOWN`` without rerouting.

Hook and tab events keep this contract and carry no provider request key; the
key of revision 0021 is written only by confirmed log and API sources.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import final

from application.use_cases.token_usage_event import TokenUsageEvent, fingerprint_for
from application.use_cases.token_usage_protocol import TokenUsageTelemetry
from application.use_cases.token_usage_reading import committed_totals, find_committed
from application.use_cases.token_usage_validation import reject_conflict, validated
from application.use_cases.usage_result import UsageResult
from application.use_cases.usage_totals import UsageTotals
from domain.policies.pace_verdict import PaceVerdict
from domain.policies.quota_policy import QuotaPolicy
from domain.policies.quota_window_state import QuotaWindowState


@final
class RecordTokenUsage:
    """Apply one usage fact, then evaluate ``QuotaPolicy`` on committed totals."""

    def __init__(
        self,
        telemetry: TokenUsageTelemetry,
        quota: QuotaPolicy | None = None,
        *,
        policy: QuotaPolicy | None = None,
        quota_policy: QuotaPolicy | None = None,
    ) -> None:
        self._telemetry: TokenUsageTelemetry = telemetry
        chosen = quota if quota is not None else policy
        if chosen is None:
            chosen = quota_policy
        self._quota: QuotaPolicy = QuotaPolicy() if chosen is None else chosen

    async def execute(self, project_id: str, event: TokenUsageEvent) -> UsageResult:
        """Apply ``event`` once and return the committed aggregate + verdict."""
        prepared = validated(project_id, event)
        if not prepared.event_id:
            prepared = replace(prepared, event_id=_mint_event_id())

        inserted = await self._telemetry.insert_if_absent(
            prepared.fingerprint,
            prepared,
        )
        existing: TokenUsageEvent | None = None
        if not inserted:
            existing = await find_committed(self._telemetry, prepared.fingerprint)
            if existing is not None:
                reject_conflict(prepared, existing)

        totals = await committed_totals(self._telemetry, project_id)
        quota_state, verdict = self._project(prepared, totals)
        event_id = existing.event_id if existing is not None else prepared.event_id
        return UsageResult(
            project_id=project_id,
            event_id=event_id,
            fingerprint=prepared.fingerprint,
            inserted=inserted,
            totals=totals,
            quota_state=quota_state,
            verdict=verdict,
        )

    def _project(
        self,
        event: TokenUsageEvent,
        totals: UsageTotals,
    ) -> tuple[QuotaWindowState, PaceVerdict]:
        del totals  # a confirmed window is not wired yet; see the plan of 0.2.24, § 2.3
        state = QuotaWindowState(
            provider_id=event.provider or event.agent_kind,
            window_kind=event.window_kind,
            utilization_pct=None,
            resets_at_epoch_s=event.resets_at_epoch_s,
        )
        return state, self._quota.evaluate(state, event.is_leaf_l2_task)


def _mint_event_id() -> str:
    return f"tok_{uuid.uuid7().hex}"


__all__ = [
    "RecordTokenUsage",
    "TokenUsageEvent",
    "TokenUsageTelemetry",
    "UsageResult",
    "UsageTotals",
    "fingerprint_for",
]
