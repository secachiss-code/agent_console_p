"""The states and events of one attempt: every new state is saved, shown and logged."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from typing import final

import msgspec

from contracts.finding_fix_dto import FixItem
from infrastructure.persistence.fix_event_log import FixEventLog

STAGE_WORDS = {
    "check": "Проверка свежего замечания", "safe": "Автоисправление анализатором",
    "wait": "Ожидание свободного агента", "copy": "Подготовка копии и контекста",
    "model": "Работа агента",
    "verify": "Проверка копии анализатором", "review": "Ожидает решения",
    "apply": "Применение к проекту", "confirm": "Подтверждение после индексации",
}


def now_ms() -> int:
    return time.time_ns() // 1_000_000


@final
class FixSteps:
    """``show`` saves the item and announces it; ``None`` only announces."""

    def __init__(self, events: FixEventLog, show: Callable[[FixItem | None], None]) -> None:
        self.events = events
        self._show = show
        self._activity: dict[str, deque[str]] = {}
        """What the agent of each running attempt did last, newest last."""

    def activity(self, attempt: str) -> tuple[str, ...]:
        return tuple(self._activity.get(attempt, ()))

    def begin(self, attempt: str) -> None:
        self._activity[attempt] = deque(maxlen=12)

    def step(self, item: FixItem, stage: str, step: str = "") -> FixItem:
        now = now_ms()
        step = step or STAGE_WORDS.get(stage, stage)
        if item.stage and item.stage != stage and item.state == "running":
            _ = self.events.add(item.attempt_id, "stage", f"✓ {STAGE_WORDS.get(item.stage, '')}",
                                item.stage)
        seq = self.events.add(item.attempt_id, "stage", step, stage)
        item = msgspec.structs.replace(
            item, state="running", stage=stage, step=step, stage_at_ms=now,
            started_at_ms=item.started_at_ms or now, stages=spent(item, now), events=seq)
        self._show(item)
        return item

    def end(self, item: FixItem, state: str, reason: str) -> FixItem:
        now = now_ms()
        seq = self.events.add(item.attempt_id, "state", f"{state}: {reason}", item.stage)
        item = msgspec.structs.replace(
            item, state=state, step="", reason=reason, finished_at_ms=now, stage_at_ms=0,
            stages=spent(item, now), activity=self.activity(item.attempt_id), events=seq)
        _ = self._activity.pop(item.attempt_id, None)
        self._show(item)
        return item

    def seen(self, attempt: str, line: str) -> None:
        """One action of the agent, as the CLI described it."""
        self._activity.setdefault(attempt, deque(maxlen=12)).append(
            f"{time.strftime('%H:%M:%S')} {line}")
        _ = self.events.add(attempt, "activity", line, "model")
        self._show(None)

    def output(self, attempt: str, kind: str, line: str) -> None:
        """One line the CLI printed on stdout (``out``) or stderr (``err``)."""
        _ = self.events.add(attempt, kind, line, "model")
        self._show(None)

    def note(self, item: FixItem, text: str) -> None:
        _ = self.events.add(item.attempt_id, "note", text, item.stage)


def spent(item: FixItem, now: int) -> dict[str, int]:
    """The time per stage, with the present stage counted up to ``now``."""
    stages = dict(item.stages)
    if item.stage and item.stage_at_ms:
        stages[item.stage] = stages.get(item.stage, 0) + now - item.stage_at_ms
    return stages
