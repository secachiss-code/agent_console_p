"""What the queue of fixes shows: the whole queue, its batches, one batch, one log."""

from __future__ import annotations

from collections import Counter

import msgspec

from bootstrap.fix_batch_views import LEGACY, OPEN, batch_view, legacy_batch
from contracts.finding_fix_dto import FixItem, FixQueue
from contracts.fix_batch_dto import FixBatches, FixBatchView, FixEventsPage
from infrastructure.persistence.fix_event_log import FixEventLog
from infrastructure.persistence.fix_history import FixHistory

_BATCHES = 30


class FixQueueView:
    paused: bool

    def __init__(self, history: FixHistory, events: FixEventLog) -> None:
        self.history: FixHistory = history
        self.events: FixEventLog = events
        self.paused = False

    def view(self, limit: int) -> FixQueue:
        """The whole queue as before batches: counts of every state, newest items first."""
        items = list(self.history.items.values())
        counts = Counter(item.state for item in items)
        state = "paused" if self.paused and counts["queued"] else \
            "running" if counts["running"] or counts["queued"] else "idle"
        items = [msgspec.structs.replace(item, activity=self._activity(item.attempt_id))
                 if item.state == "running" else item for item in items]
        waiting = [item.created_at_ms for item in items if item.state in OPEN]
        batch = [item for item in items if waiting and item.created_at_ms >= min(waiting)]
        return FixQueue(state=state, counts=dict(counts), total=len(items),
                        items=tuple(reversed(items[-limit:])), batch_total=len(batch),
                        batch_done=sum(item.state not in OPEN for item in batch),
                        trend=tuple(self.history.trend))

    def batches(self) -> FixBatches:
        """Batches newest first: the running ones, those with decisions, then the rest."""
        views = [batch_view(batch, self.batch_items(batch.batch_id))
                 for batch in reversed(self.history.batches.values())]
        old = self.batch_items(LEGACY)
        if old:
            views.append(batch_view(legacy_batch(old), old))
        order = {"running": 0, "paused": 0, "review": 1}
        views.sort(key=lambda view: order.get(view.state, 2))
        keep = [view for view in views if view.state in order] or views[:1]
        rest = [view for view in views if view not in keep]
        return FixBatches(items=tuple(keep + rest[:max(0, _BATCHES - len(keep))]),
                          busy_profiles=self.busy_profiles())

    def busy_profiles(self) -> tuple[str, ...]:
        """CLI profiles of running fixes and of fixes queued in batches that will run: frozen
        from the start of a batch to its end or pause, not only while one agent works."""
        return tuple(sorted({item.profile_id for item in self.history.items.values()
                             if item.profile_id and (item.state == "running" or (
                                 item.state == "queued" and self._runnable(item)))}))

    def _runnable(self, item: FixItem) -> bool:
        batch = self.history.batches.get(item.batch_id)
        return not self.paused and (batch is None or not (batch.paused or batch.stopped))

    def batch(
        self, batch_id: str, offset: int, limit: int, states: tuple[str, ...] = (),
    ) -> FixBatchView:
        items = self.batch_items(batch_id)
        known = self.history.batches.get(batch_id)
        if known is None and (batch_id != LEGACY or not items):
            raise ValueError("Нет такой партии исправлений")
        return batch_view(known or legacy_batch(items), items, offset, limit, states)

    def batch_items(self, batch_id: str) -> list[FixItem]:
        own = "" if batch_id == LEGACY else batch_id
        return [item for item in self.history.items.values() if item.batch_id == own]

    def events_page(self, fix_id: str, attempt_id: str, after: int, limit: int) -> FixEventsPage:
        item = self.history.items.get(fix_id)
        if item is None:
            raise ValueError("Нет такого исправления")
        attempt = attempt_id or item.attempt_id
        if not attempt.startswith(f"{fix_id}_"):
            raise ValueError("Эта попытка относится к другому исправлению")
        found, more = self.events.read(attempt, after, limit)
        return FixEventsPage(
            attempt_id=attempt, items=tuple(found), more=more,
            next_seq=found[-1].seq if found else after, truncated=attempt in self.events.cut,
            running=item.state == "running" and attempt == item.attempt_id)

    def pending_confirmations(self) -> list[FixItem]:
        return [item for item in self.history.items.values()
                if item.state == "applied_pending_check"]

    def _activity(self, attempt: str) -> tuple[str, ...]:
        """What the agent of a running attempt did last."""
        del attempt
        return ()
