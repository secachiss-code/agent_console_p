"""Commands of the fix queue: start a batch, pause, resume, stop, retry an attempt."""

from __future__ import annotations

from abc import ABC, abstractmethod
from uuid import uuid4

import msgspec

from bootstrap.fix_batch_views import OPEN
from bootstrap.fix_queue_view import FixQueueView
from bootstrap.fix_steps import now_ms
from contracts.finding_fix_dto import FixItem, FixTarget
from contracts.fix_batch_dto import FixBatch

_RETRYABLE = ("failed", "cancelled", "conflict", "skipped", "discarded", "applied_unconfirmed")


class FixQueueCommands(FixQueueView, ABC):
    """The serving queue gives ``_start``, ``_show`` and ``_stop_running``."""

    paused: bool

    @abstractmethod
    def _start(self) -> None: ...

    @abstractmethod
    def _show(self, item: FixItem | None) -> None: ...

    @abstractmethod
    def _stop_running(self, batch_id: str) -> None: ...

    def find_request(self, request_id: str) -> FixBatch | None:
        if not request_id:
            return None
        return next((batch for batch in self.history.batches.values()
                     if batch.request_id == request_id), None)

    def add(self, targets: tuple[FixTarget, ...], method: str, profile: str, model: str, *,
            apply: str = "review_model", request_id: str = "", title: str = "",
            session_id: str = "", scope: str = "", parallel: int = 1) -> tuple[str, int, int]:
        """Start a batch; the answer is its id, how many fixes it took and how many findings
        were already waiting. The same ``request_id`` again names the same batch."""
        known = self.find_request(request_id)
        if known is not None:
            return known.batch_id, known.total, 0
        waiting = {_name(item.target) for item in self.history.items.values()
                   if item.state in OPEN}
        batch_id = f"batch_{uuid4().hex[:12]}"
        taken: list[FixTarget] = []
        for target in targets:
            if _name(target) not in waiting:
                waiting.add(_name(target))
                taken.append(target)
        if taken:
            self.history.save_batch(FixBatch(
                batch_id=batch_id, title=title or _title(taken), created_at_ms=now_ms(),
                method=method, profile_id=profile, model=model, apply=apply, total=len(taken),
                session_id=session_id, request_id=request_id, scope=scope, parallel=parallel))
        for target in taken:
            fix_id = f"fix_{uuid4().hex[:16]}"
            self.history.save(FixItem(
                fix_id=fix_id, state="queued", method=method, target=target, profile_id=profile,
                model=model, created_at_ms=now_ms(), record=2, batch_id=batch_id,
                attempt_id=f"{fix_id}_1", apply=apply))
        self._start()
        self._show(None)
        return (batch_id if taken else ""), len(taken), len(targets) - len(taken)

    def control(self, action: str, batch_id: str = "") -> None:
        """Pause, resume or stop one batch, or every batch when ``batch_id`` is empty."""
        batches = [batch for batch in self.history.batches.values()
                   if batch_id in ("", batch.batch_id)]
        if action in ("pause", "resume"):
            if not batch_id:
                self.paused = action == "pause"
            for batch in batches:
                self.history.save_batch(msgspec.structs.replace(batch, paused=action == "pause"))
        elif action == "stop":
            for item in tuple(self.history.items.values()):
                if item.state == "queued" and batch_id in ("", item.batch_id):
                    self.history.save(ended(item, "cancelled", "Остановлено"))
            self._stop_running(batch_id)
            for batch in batches:
                self.history.save_batch(msgspec.structs.replace(batch, stopped=True,
                                                                finished_at_ms=now_ms()))
        elif action == "retry":
            for item in tuple(self.history.items.values()):
                if item.state in ("failed", "cancelled", "conflict") \
                        and batch_id in ("", item.batch_id):
                    _ = self.retry(item.fix_id)
            self.paused = False
        self._start()
        self._show(None)

    def retry(self, fix_id: str, profile: str | None = None, model: str | None = None) -> FixItem:
        """A new attempt of a fix that ended without a change in the project."""
        item = self.history.items.get(fix_id)
        if item is None or item.state not in _RETRYABLE:
            raise ValueError("Повторить можно только завершённую без результата попытку")
        attempt = item.attempt + 1
        again = FixItem(
            fix_id=item.fix_id, state="queued", method=item.method, target=item.target,
            profile_id=item.profile_id if profile is None else profile,
            model=item.model if model is None else model, created_at_ms=now_ms(), record=2,
            batch_id=item.batch_id, attempt=attempt, attempt_id=f"{item.fix_id}_{attempt}",
            apply=item.apply)
        batch = self.history.batches.get(item.batch_id)
        if batch is not None and batch.stopped:
            self.history.save_batch(msgspec.structs.replace(batch, stopped=False))
        self._show(again)
        self._start()
        return again

    def _decided(self, fix_id: str, *done: str) -> FixItem:
        item = self.history.items.get(fix_id)
        if item is None or (item.state != "review" and item.state not in done):
            raise ValueError("Это исправление не ждёт решения")
        return item

    def _runnable(self, item: FixItem) -> bool:
        batch = self.history.batches.get(item.batch_id)
        return not self.paused and (batch is None or not (batch.paused or batch.stopped))

    def _running(self) -> FixItem | None:
        return next((item for item in self.history.items.values() if item.state == "running"),
                    None)



def ended(item: FixItem, state: str, reason: str) -> FixItem:
    return msgspec.structs.replace(item, state=state, step="", reason=reason,
                                   finished_at_ms=now_ms())


def _name(target: FixTarget) -> tuple[str, str, str, str, int, str]:
    return (target.extension_id, target.check_id, target.rule, target.path, target.line,
            target.message)


def _title(targets: list[FixTarget]) -> str:
    rules = sorted({target.rule for target in targets})
    named = rules[0] if len(rules) == 1 else f"{len(rules)} правил"
    return f"Исправления · {named} · {len(targets)}"
