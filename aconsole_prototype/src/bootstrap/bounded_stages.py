"""Run close stages in order without ever waiting past the final deadline.

Each stage runs as its own task and is awaited with ``asyncio.wait``, so a
stage that ignores cancellation cannot hold the coordinator. Before ``D`` a
stage may use all time up to ``D``. At ``D`` a stage still running is asked to
cancel, and every stage that has not finished, the cancelled one included,
shares what is left of the window up to ``D + grace``: later stages still get
the chance to start closing in their order. Whatever is still running at the
final moment is named in the report; the caller decides what to do with it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

GRACE_S = 1.0

type Stage = tuple[str, Callable[[], Awaitable[None]]]


@dataclass(slots=True)
class StageReport:
    errors: list[Exception] = field(default_factory=list)
    unfinished: list[str] = field(default_factory=list)

    @property
    def timed_out(self) -> bool:
        return bool(self.unfinished) or any(isinstance(e, TimeoutError) for e in self.errors)


async def run_stages(stages: Sequence[Stage], deadline: float, grace: float = GRACE_S
                     ) -> StageReport:
    """Start ``stages`` one after another and collect their failures."""
    loop = asyncio.get_running_loop()
    final = deadline + grace
    report = StageReport()
    late: dict[asyncio.Task[None], str] = {}
    for index, (label, start) in enumerate(stages):
        task = asyncio.ensure_future(_call(start))
        timed_out = False
        if not await _settle(task, _limit(loop.time(), deadline, final, len(stages) - index)):
            _ = task.cancel()
            timed_out = True
            report.errors.append(TimeoutError(f"{label} exceeded the shutdown deadline"))
            # A cancelled stage usually ends at once; let it before the next one starts.
            if not await _settle(task, _limit(loop.time(), deadline, final,
                                              len(stages) - index)):
                late[task] = label
                continue
        _collect(task, report, timed_out=timed_out)
    if late:
        _ = await asyncio.wait(late, timeout=max(0.0, final - loop.time()))
        for task, label in late.items():
            if task.done():
                _collect(task, report, timed_out=True)
            else:
                report.unfinished.append(label)
    return report


def _limit(now: float, deadline: float, final: float, left: int) -> float:
    if now < deadline:
        return deadline - now
    return max(0.0, final - now) / max(1, left)


async def _settle(task: asyncio.Future[None], timeout: float) -> bool:
    if not task.done():
        _ = await asyncio.wait({task}, timeout=timeout)
    return task.done()


def _collect(task: asyncio.Future[None], report: StageReport, *, timed_out: bool) -> None:
    if task.cancelled():
        return
    error = task.exception()
    if error is None:
        return
    if isinstance(error, Exception) and not (timed_out and isinstance(error, TimeoutError)):
        report.errors.append(error)
    elif not isinstance(error, Exception):
        report.errors.append(RuntimeError(f"{type(error).__name__}: {error}"))


async def _call(start: Callable[[], Awaitable[None]]) -> None:
    await start()


__all__ = ["GRACE_S", "Stage", "StageReport", "run_stages"]
