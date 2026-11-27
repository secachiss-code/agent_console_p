from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

type _Outcome[T] = Done[T] | _Failed


@dataclass(frozen=True, slots=True)
class Done[T]:
    value: T


@dataclass(frozen=True, slots=True)
class _Failed:
    error: BaseException


def deliver_if_pending[T](future: asyncio.Future[T], outcome: _Outcome[T]) -> None:
    """Complete ``future`` unless that wait was already cancelled."""
    if future.done():
        return
    if isinstance(outcome, _Failed):
        error = outcome.error
        if not isinstance(error, Exception) or isinstance(error, StopIteration):
            error = RuntimeError("writer operation aborted")
        future.set_exception(error)
        return
    future.set_result(outcome.value)


def schedule_outcome[T](
    loop: asyncio.AbstractEventLoop,
    future: asyncio.Future[T],
    outcome: _Outcome[T],
) -> None:
    try:
        _ = loop.call_soon_threadsafe(deliver_if_pending, future, outcome)
    except RuntimeError:
        if not loop.is_closed():
            raise
        logging.getLogger(__name__).warning("writer outcome abandoned after loop close")

Failed = _Failed
