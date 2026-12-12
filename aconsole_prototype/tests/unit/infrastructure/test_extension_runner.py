from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from pathlib import Path

import pytest
from extension_rig import MARKS, package  # pyright: ignore[reportImplicitRelativeImport]

from application.interfaces.outbound.extension_runner_protocol import RunJob, RunOutcome
from domain.analysis.analysis_dto import CheckSpec, EnabledCheck, FileRecord
from domain.analysis.analysis_enums import FileState, RunState
from infrastructure.extensions.extension_error import refused
from infrastructure.extensions.extension_runner import ExtensionRunner
from infrastructure.extensions.package_storage import PackageStorage
from infrastructure.extensions.worker_runtime import system_runtime
from infrastructure.runtime.runtime_profile import RuntimeProfile

pytestmark = pytest.mark.thread_unsafe

_HEAD = "#!/usr/bin/python3 -IS\nimport json, os, sys, time\nrequest = json.load(sys.stdin)\n"


def _run(base: Path, source: str, *, timeout_s: int = 20, edit: bool = False,
         runtime: Callable[[], RuntimeProfile] | None = None) -> RunOutcome:
    root = base / "project"
    root.mkdir()
    _ = (root / "a.py").write_text("x = 1\ny = 2  # FIXME later\n", encoding="utf-8")
    _ = (root / ".env").write_text("TOKEN=1\n", encoding="utf-8")
    storage = PackageStorage(base / "extensions")
    sha256, manifest = storage.add(package(base, source=source))
    digest = hashlib.sha256((root / "a.py").read_bytes()).hexdigest()
    record = FileRecord("a.py", digest, (root / "a.py").stat().st_size, FileState.PARSED)
    if edit:
        _ = (root / "a.py").write_text("x = 2\n", encoding="utf-8")
    declared = manifest.checks[0]
    check = EnabledCheck("marks", sha256, CheckSpec(
        declared.id, declared.title, declared.kind, declared.scope, declared.trigger,
        declared.files, declared.inputs, timeout_s))
    runner = ExtensionRunner(
        root, storage, runtime or (lambda: system_runtime(base / "worker")), lambda _: manifest)
    return asyncio.run(runner.run(RunJob(check, (record,), (), 1)))


def test_report_of_an_unknown_tool_becomes_findings(tmp_path: Path) -> None:
    outcome = _run(tmp_path, MARKS)
    assert (outcome.state, outcome.reason) == (RunState.SUCCEEDED, "")
    (finding,) = outcome.report.findings
    assert (finding.rule, finding.path, finding.line) == ("MARK1", "a.py", 2)
    assert finding.fingerprint


def test_tool_sees_only_the_package_and_its_inputs(tmp_path: Path) -> None:
    probe = _HEAD + f'''
import socket
seen = [os.path.exists(path) for path in ({str(tmp_path)!r}, "/etc/passwd", "/work/.env", "/run")]
for place in ("/work/new", "/ext/new"):
    try:
        open(place, "w")
        seen.append(True)
    except OSError:
        seen.append(False)
try:
    socket.create_connection(("1.1.1.1", 53), 1)
    seen.append(True)
except OSError:
    seen.append(False)
seen.append(any(key.startswith(("ACONSOLE", "USER")) for key in os.environ))
open("/tmp/ok", "w").write("private")
print(json.dumps({{"protocol": 1, "findings": [{{"rule": "R", "severity": "info",
    "path": "a.py", "line": 1, "message": json.dumps(seen)}}]}}))
'''
    outcome = _run(tmp_path, probe)
    assert outcome.state is RunState.SUCCEEDED, outcome.reason
    assert outcome.report.findings[0].message == str([False] * 8).lower()


@pytest.mark.parametrize(("source", "state", "reason"), [
    (_HEAD + "sys.exit('no config')", RunState.FAILED, "exited with 1: no config"),
    (_HEAD + "print('{\"protocol\": 1, \"findings\": [')", RunState.FAILED, "not valid"),
    (_HEAD + "print('{\"protocol\": 2, \"findings\": []}')", RunState.FAILED, "protocol 2"),
    (_HEAD + "print('{\"protocol\": 1}')", RunState.FAILED, "no findings list"),
    (_HEAD + "print(' ' * (9 << 20))", RunState.FAILED, "longer than"),
    (_HEAD + "print('')", RunState.FAILED, "not valid"),
    (_HEAD + "print(json.dumps({'protocol': 1, 'findings': [{'rule': 'R', 'line': 1,"
     + "'severity': 'info', 'path': '../b.py', 'message': ''}]}))", RunState.FAILED,
     "a file it was not given"),
])
def test_broken_tool_never_counts_as_a_pass(
    tmp_path: Path, source: str, state: RunState, reason: str,
) -> None:
    outcome = _run(tmp_path, source)
    assert outcome.state is state
    assert reason in outcome.reason
    assert outcome.report.findings == ()


def test_time_limit_ends_the_tool(tmp_path: Path) -> None:
    outcome = _run(tmp_path, _HEAD + "time.sleep(60)", timeout_s=1)
    assert outcome.state is RunState.TIMED_OUT


def test_changed_input_is_not_analysed_under_the_old_revision(tmp_path: Path) -> None:
    outcome = _run(tmp_path, MARKS, edit=True)
    assert (outcome.state, outcome.changed) == (RunState.CANCELLED, frozenset({"a.py"}))


def test_missing_isolation_is_named_as_the_reason(tmp_path: Path) -> None:
    def missing() -> RuntimeProfile:
        raise refused("Isolation is unavailable: bubblewrap is not installed")

    outcome = _run(tmp_path, MARKS, runtime=missing)
    assert outcome.state is RunState.UNAVAILABLE
    assert "bubblewrap" in outcome.reason
