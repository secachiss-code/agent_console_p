from __future__ import annotations

import asyncio
import json
import os
import tempfile
from asyncio.subprocess import Process
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import msgspec

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.runtime.bwrap_plan import bwrap_command
from infrastructure.runtime.execution_target import ExecutionTarget
from infrastructure.runtime.mount_expectation import expected_environment
from infrastructure.runtime.process_wait import terminate_and_reap
from infrastructure.security.effective_environment_dto import (
    EffectiveEnvironment,
    MountFact,
)
from infrastructure.security.fail_closed_inspector import inspect_effective

_Observation = tuple[
    list[tuple[str, str, bool, tuple[int, int]]],
    list[tuple[str, str]],
    tuple[int, int],
    str,
]

_LIMIT = 65536
_OBSERVATION = msgspec.json.Decoder(_Observation)
@dataclass(frozen=True, slots=True)
class _ChildStdio:
    stdin: int
    stdout: int
    stderr: int


class _ChildLauncher(Protocol):
    async def launch(
        self, target: ExecutionTarget, argv: tuple[str, ...], *,
        stdio: _ChildStdio, deadline: float,
    ) -> Process: ...


ChildStdio = _ChildStdio
ChildLauncher = _ChildLauncher


def _failure(code: ErrorCode, message: str) -> AconsoleError:
    return AconsoleError(code, ErrorCategory.SECURITY, message)


_BACKEND = Path("/usr/bin/bwrap")


class IsolatedLauncher:
    def __init__(self, backend: Path = _BACKEND) -> None:
        self._backend: Path = backend

    async def launch(
        self, target: ExecutionTarget, argv: tuple[str, ...], *,
        stdio: ChildStdio, deadline: float,
    ) -> Process:
        if not self._backend.is_absolute() or not os.access(self._backend, os.X_OK):
            raise _failure(ErrorCode.POLICY_UNSUPPORTED, "bubblewrap unavailable")
        if (
            not argv or not argv[0].startswith("/") or argv[0] not in target.allowed_programs
            or not target.private_network or any("\x00" in arg for arg in argv)
        ):
            raise _failure(ErrorCode.ISOLATION_VIOLATION, "launch outside target policy")
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        with tempfile.TemporaryDirectory(prefix="aconsole-control-") as scratch:
            return await self._launch(target, argv, stdio, deadline, Path(scratch))

    async def _launch(
        self, target: ExecutionTarget, argv: tuple[str, ...],
        stdio: ChildStdio, deadline: float, scratch: Path,
    ) -> Process:
        peer: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = (
            asyncio.get_running_loop().create_future()
        )

        def on_connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            if peer.done():
                writer.close()
            else:
                peer.set_result((reader, writer))

        socket_path = scratch / "launch.sock"
        server = await asyncio.start_unix_server(on_connect, path=socket_path, limit=_LIMIT)
        process: Process | None = None
        try:
            async with server, asyncio.timeout_at(deadline):
                with bwrap_command(self._backend, target, scratch) as (command, fds, sources):
                    process = await _spawn(command, fds, stdio)
                reader, writer = await _wait_for_helper(process, peer)
                try:
                    socket_path.unlink()
                    await _authorize(reader, writer, target, argv, sources, scratch)
                finally:
                    writer.close()
            return process
        except BaseException:
            if process is not None:
                await terminate_and_reap(process)
            raise
        finally:
            if peer.done() and not peer.cancelled():
                peer.result()[1].close()


async def _wait_for_helper(
    process: Process,
    peer: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]],
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    exited = asyncio.create_task(process.wait())
    try:
        _ = await asyncio.wait((peer, exited), return_when=asyncio.FIRST_COMPLETED)
        if peer.done():
            return peer.result()
        raise _failure(ErrorCode.ISOLATION_VIOLATION, "sandbox helper did not start")
    finally:
        if not exited.done():
            _ = exited.cancel()
        _ = await asyncio.gather(exited, return_exceptions=True)


async def _spawn(
    command: tuple[str, ...], fds: tuple[int, ...], stdio: ChildStdio,
) -> Process:
    task = asyncio.create_task(asyncio.create_subprocess_exec(
        *command, stdin=stdio.stdin, stdout=stdio.stdout, stderr=stdio.stderr,
        start_new_session=True, pass_fds=fds, env={"LC_ALL": "C"},
    ))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        process = await task
        await terminate_and_reap(process)
        raise


async def _authorize(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
    target: ExecutionTarget, argv: tuple[str, ...],
    sources: dict[str, tuple[int, int]], scratch: Path,
) -> None:
    try:
        payload = json.dumps((argv, tuple(dict(target.env)), tuple(dict(target.env).values())))
        encoded = payload.encode() + b"\n"
        if len(encoded) > _LIMIT:
            raise ValueError("launch payload too large")
        writer.write(encoded)
        await writer.drain()
        mounts, env, network, cwd = _OBSERVATION.decode(await reader.readline())
        observed = EffectiveEnvironment(tuple(
            MountFact(path, fs, readonly, identity)
            for path, fs, readonly, identity in mounts
        ), tuple(env), network, cwd)
        expected = expected_environment(target, sources, observed, scratch)
    except (ValueError, TypeError, OSError, msgspec.DecodeError) as exc:
        raise _failure(ErrorCode.ISOLATION_VIOLATION, "invalid launch observation") from exc
    inspect_effective(expected, observed)
    writer.write(b"go\n")
    await writer.drain()


