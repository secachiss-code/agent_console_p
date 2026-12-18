"""Run one check of an installed package on a snapshot, inside bubblewrap."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import final

import msgspec

from application.interfaces.outbound.extension_runner_protocol import RunJob, RunOutcome
from contracts.extension_dto import PROTOCOL_VERSION, ExtensionManifest, RunRequest
from core.errors.aconsole_error import AconsoleError
from domain.analysis.analysis_enums import RunState
from infrastructure.extensions.input_snapshot import copy_inputs, python_environment
from infrastructure.extensions.package_storage import PackageStorage
from infrastructure.extensions.report_reader import MAX_REPORT, read_edits, read_report
from infrastructure.runtime.execution_target import ExecutionTarget, MountSpec, build_target
from infrastructure.runtime.isolated_launcher import ChildStdio
from infrastructure.runtime.process_wait import ProcessResult, collect_process
from infrastructure.runtime.runtime_profile import RuntimeProfile

_PIPE = asyncio.subprocess.PIPE
_LAUNCH_S = 15.0
_SETTINGS = msgspec.json.Decoder(dict[str, str | int | bool])


@final
class ExtensionRunner:
    """``manifest`` finds the installed manifest of a package hash.

    ``environment`` is the project whose virtual environment a check may read;
    it differs from ``root`` when a work copy of the project is checked."""

    def __init__(
        self, root: Path, storage: PackageStorage, runtime: Callable[[], RuntimeProfile],
        manifest: Callable[[str], ExtensionManifest | None], environment: Path | None = None,
    ) -> None:
        self._root = root
        self._environment = environment or root
        self._storage = storage
        self._runtime = runtime
        self._manifest = manifest

    async def run(self, job: RunJob) -> RunOutcome:
        check = job.check
        manifest = self._manifest(check.package_sha256)
        if manifest is None:
            return RunOutcome(RunState.UNAVAILABLE, "The extension is not installed")
        with (self._storage.hold(check.package_sha256) as package,
              tempfile.TemporaryDirectory(prefix="aconsole-inputs-") as scratch):
            snapshot = Path(scratch) / "work"
            snapshot.mkdir()
            records = {item.path: item for item in (*job.inputs, *job.files)}
            changed = await asyncio.to_thread(
                copy_inputs, self._root, records.values(), snapshot)
            if changed:
                return RunOutcome(RunState.CANCELLED, "The files changed before the run",
                                  changed=changed)
            entry = f"/ext/{manifest.entry}"
            try:
                runtime = self._runtime()
                mounts = [*runtime.mounts, MountSpec(package, "/ext", "ro")]
                if check.spec.environment == "python":
                    found = await asyncio.to_thread(python_environment, self._environment)
                    if found is not None:
                        mounts.append(MountSpec(found, "/env", "ro"))
                target = build_target(
                    "analysis", snapshot, allowed_programs=frozenset({entry}),
                    runtime_mounts=tuple(mounts))
                result = await self._execute(runtime, target, entry, _request(job),
                                             check.spec.timeout_s)
            except AconsoleError as error:
                return RunOutcome(RunState.UNAVAILABLE, error.message)
            except TimeoutError:
                return RunOutcome(RunState.UNAVAILABLE, "The isolated environment did not start")
            except (OSError, ValueError) as error:
                return RunOutcome(RunState.UNAVAILABLE,
                                  f"The isolated environment is unavailable: {error}")
            return await asyncio.to_thread(_outcome, result, job, snapshot)

    async def _execute(
        self, runtime: RuntimeProfile, target: ExecutionTarget, entry: str, request: bytes,
        timeout_s: int,
    ) -> ProcessResult:
        now = asyncio.get_running_loop().time
        process = await runtime.launcher().launch(
            target, (entry,), stdio=ChildStdio(_PIPE, _PIPE, _PIPE), deadline=now() + _LAUNCH_S)
        feeding = asyncio.create_task(_feed(process.stdin, request))
        try:
            return await collect_process(process, deadline=now() + timeout_s, cap=MAX_REPORT + 1)
        finally:
            _ = feeding.cancel()
            _ = await asyncio.gather(feeding, return_exceptions=True)


def _request(job: RunJob) -> bytes:
    return msgspec.json.encode(RunRequest(
        protocol=PROTOCOL_VERSION, check=job.check.spec.check_id, revision=job.revision,
        root="/work", paths=tuple(item.path for item in job.files),
        inputs=tuple(item.path for item in job.inputs),
        settings=_SETTINGS.decode(job.check.settings_json), mode=job.mode, focus=job.focus,
        rules=job.rules))


async def _feed(stdin: asyncio.StreamWriter | None, request: bytes) -> None:
    if stdin is None:
        return
    try:
        stdin.write(request)
        await stdin.drain()
        stdin.close()
        await stdin.wait_closed()
    except ConnectionError:
        return  # The exit code and the report tell what happened.


def _outcome(result: ProcessResult, job: RunJob, snapshot: Path) -> RunOutcome:
    if result.timed_out:
        return RunOutcome(RunState.TIMED_OUT,
                          f"The check did not finish in {job.check.spec.timeout_s} s")
    if result.exit_code != 0:
        tail = result.stderr[-4096:].decode("utf-8", "replace").strip().splitlines()
        detail = f": {tail[-1][:300]}" if tail else ""
        return RunOutcome(RunState.FAILED, f"The tool exited with {result.exit_code}{detail}")
    try:
        if job.mode == "fix":
            return RunOutcome(RunState.SUCCEEDED, edits=read_edits(result.stdout, job))
        return RunOutcome(RunState.SUCCEEDED, report=read_report(result.stdout, job, snapshot))
    except ValueError as error:
        return RunOutcome(RunState.FAILED, f"The tool sent no usable report: {error}")
