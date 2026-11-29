from __future__ import annotations

import asyncio
import os
import signal
from asyncio.subprocess import Process
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProcessResult:
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool


async def collect_process(
    process: Process, *, deadline: float, cap: int,
) -> ProcessResult:
    stdout, stderr = bytearray(), bytearray()
    try:
        async with asyncio.timeout_at(deadline):
            async with asyncio.TaskGroup() as group:
                _ = group.create_task(_read_into(process.stdout, stdout, cap))
                _ = group.create_task(_read_into(process.stderr, stderr, cap))
                waiter = group.create_task(process.wait())
        return ProcessResult(waiter.result(), bytes(stdout), bytes(stderr), False)
    except TimeoutError:
        await terminate_and_reap(process)
        return ProcessResult(None, bytes(stdout), bytes(stderr), True)
    except BaseException:
        await terminate_and_reap(process)
        raise

async def _read_into(
    stream: asyncio.StreamReader | None, kept: bytearray, cap: int,
) -> None:
    if stream is not None:
        while chunk := await stream.read(65536):
            kept.extend(chunk[:max(0, cap - len(kept))])


def _signal_group(process: Process, sig: signal.Signals) -> None:
    try:
        os.killpg(process.pid, sig)
    except ProcessLookupError:
        pass


async def terminate_and_reap(process: Process) -> None:
    async def drain() -> None:
        async with asyncio.TaskGroup() as group:
            _ = group.create_task(_read_into(process.stdout, bytearray(), 0))
            _ = group.create_task(_read_into(process.stderr, bytearray(), 0))
            _ = group.create_task(process.wait())

    task = asyncio.create_task(drain())
    try:
        _signal_group(process, signal.SIGTERM)
        try:
            await asyncio.wait_for(asyncio.shield(task), 0.5)
        except TimeoutError:
            _signal_group(process, signal.SIGKILL)
            await asyncio.wait_for(asyncio.shield(task), 1.0)
    finally:
        if not task.done():
            _signal_group(process, signal.SIGKILL)
            _ = task.cancel()
            _ = await asyncio.gather(task, return_exceptions=True)
