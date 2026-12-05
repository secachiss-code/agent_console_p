"""Own the consumer task and the readiness deadline of optional Ingest."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from typing import TypeGuard

from bootstrap.ingest_dto import (
    IngestContext,
    IngestReadinessTimeout,
    IngestStoppedBeforeReady,
)

_STOP_TIMEOUT = 2.0


def start_consumer(
    consumer: object,
    context: IngestContext,
) -> asyncio.Task[None]:
    """Run one consumer and keep its result owned until ``stop_consumer``."""
    return asyncio.create_task(
        _run_consumer(consumer, context),
        name="ingest-consumer",
    )


async def wait_for_readiness(
    readiness: object,
    consumer: asyncio.Task[None] | None,
    timeout: float,
) -> None:
    """Wait for readiness, fail on early consumer exit, and enforce ``timeout``."""
    ready = _readiness_wait(readiness)
    try:
        async with asyncio.timeout(timeout):
            if consumer is None:
                _ = await ready
                return
            done, pending = await asyncio.wait(
                (ready, consumer),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if ready in done:
                _ = ready.result()
                return
            for task in pending:
                _ = task.cancel()
            if consumer in done:
                failure = consumer.exception()
                if failure is not None:
                    raise IngestStoppedBeforeReady(
                        "Ingest consumer stopped before readiness",
                    ) from failure
            raise IngestStoppedBeforeReady()
    except TimeoutError as error:
        raise IngestReadinessTimeout(
            "Ingest did not confirm readiness before the deadline",
        ) from error
    finally:
        if not ready.done():
            _ = ready.cancel()
        _ = await asyncio.gather(ready, return_exceptions=True)


async def close_server(server: asyncio.AbstractServer | None) -> None:
    """Stop accepting on a listener that may not have become ready."""
    if server is None:
        return
    server.close()
    try:
        await server.wait_closed()
    except ConnectionError, OSError:
        return


async def stop_consumer(
    task: asyncio.Task[None] | None,
    consumer: object | None,
) -> None:
    """Stop a consumer, always extract its task result, and never leak it."""
    if consumer is not None:
        await _call_stop(consumer)
    if task is not None and not task.done():
        _ = task.cancel()
    if task is not None:
        _ = await asyncio.gather(task, return_exceptions=True)


async def _run_consumer(consumer: object, context: IngestContext) -> None:
    value = _call_consumer(consumer, context)
    _ = await _await_value(value)


def _call_consumer(consumer: object, context: IngestContext) -> object:
    if inspect.isawaitable(consumer):
        return consumer
    start = getattr(consumer, "start_until_ready", None)
    target: object = start if callable(start) else consumer
    if not callable(target):
        raise TypeError("Ingest consumer must be callable or awaitable")
    try:
        signature = inspect.signature(target)
    except TypeError, ValueError:
        return target(context)
    positional = tuple(
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    )
    if len(positional) == 0:
        return target()
    if len(positional) == 1:
        return target(context)
    return target(context.endpoint, context.ready)


def _readiness_wait(readiness: object) -> asyncio.Task[object]:
    if isinstance(readiness, asyncio.Event):
        return asyncio.create_task(readiness.wait(), name="ingest-readiness")
    if inspect.isawaitable(readiness):
        return asyncio.create_task(
            _await_ready(readiness),
            name="ingest-readiness",
        )
    if callable(readiness):
        return asyncio.create_task(
            _poll_predicate(readiness),
            name="ingest-readiness",
        )
    raise TypeError("Ingest readiness must be an event, awaitable, or predicate")


async def _await_ready(readiness: object) -> object:
    return await _await_value(readiness)


async def _poll_predicate(predicate: Callable[[], object]) -> bool:
    while True:
        value = await _await_value(predicate())
        if bool(value):
            return True
        await asyncio.sleep(0.005)


async def _call_stop(consumer: object) -> None:
    stop = getattr(consumer, "stop", None)
    if not callable(stop):
        stop = getattr(consumer, "aclose", None)
    if not callable(stop):
        return
    try:
        value = stop()
        if inspect.isawaitable(value):
            _ = await asyncio.wait_for(_await_value(value), timeout=_STOP_TIMEOUT)
    except Exception:
        return


async def _await_value(value: object) -> object:
    if _is_awaitable(value):
        return await value
    return value


def _is_awaitable(value: object) -> TypeGuard[Awaitable[object]]:
    return inspect.isawaitable(value)


__all__ = [
    "close_server",
    "start_consumer",
    "stop_consumer",
    "wait_for_readiness",
]
