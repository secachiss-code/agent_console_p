"""What a batch of fixes shows: fixed scope, independent counts, current task, tokens."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from contracts.finding_fix_dto import FixItem
from contracts.fix_batch_dto import FixBatch, FixBatchView, FixTokens

OPEN = ("queued", "running")
LEGACY = "legacy"
"""Names the fixes made before batches existed."""
DECIDE = ("review",)
ENDED = ("applied", "applied_pending_check", "applied_unconfirmed", "failed", "conflict",
         "skipped", "cancelled", "discarded")


def batch_view(batch: FixBatch, items: list[FixItem], offset: int = 0,
               limit: int = 0, states: tuple[str, ...] = ()) -> FixBatchView:
    counts = Counter(item.state for item in items)
    current = next((item for item in items if item.state == "running"), None)
    if batch.stopped:
        state = "stopped"
    elif counts["running"] or (counts["queued"] and not batch.paused):
        state = "running"
    elif counts["queued"]:
        state = "paused"
    elif counts["review"]:
        state = "review"
    else:
        state = "done"
    listed = [item for item in items if item.state in states] if states else items
    page = listed[offset:offset + limit] if limit else []
    more = offset + len(page) if limit and offset + len(page) < len(listed) else None
    return FixBatchView(
        batch=batch, state=state, counts=dict(counts),
        processed=sum(counts[name] for name in (*ENDED, *DECIDE)),
        confirmed=counts["applied"], current=current, items=tuple(page), next_offset=more,
        tokens=tokens(items))


def tokens(items: Iterable[FixItem]) -> FixTokens:
    """Sums of the model runs; a run read from the provider's log replaced the CLI's totals."""
    ran = [item for item in items if item.usage]
    canonical = sum(item.usage == "canonical" for item in ran)
    coverage = "none" if not ran else "canonical" if canonical == len(ran) \
        else "partial" if canonical else "cli"
    return FixTokens(
        fresh_in=sum(item.tokens_in for item in ran),
        cache_read=sum(item.tokens_cached for item in ran),
        cache_write=sum(item.tokens_write for item in ran),
        output=sum(item.tokens_out for item in ran),
        cost_usd=sum(item.cost_usd for item in ran), runs=len(ran), canonical_runs=canonical,
        coverage=coverage)


def legacy_batch(items: list[FixItem]) -> FixBatch:
    """The fixes made before batches existed: shown together, nothing invented about them."""
    return FixBatch(batch_id=LEGACY, title="Ранее (до партий)",
                    created_at_ms=min((item.created_at_ms for item in items), default=0),
                    method="", total=len(items), scope="история прежней версии")
