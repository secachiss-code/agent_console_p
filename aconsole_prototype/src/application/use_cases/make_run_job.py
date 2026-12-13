"""Choose the files of one run from the inventory its targets were planned for."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from application.interfaces.outbound.extension_runner_protocol import RunJob
from domain.analysis.analysis_dto import EnabledCheck, FileRecord, Target
from domain.analysis.analysis_enums import CheckKind, CheckScope
from domain.analysis.check_keys import readable


def make_job(
    check: EnabledCheck, targets: Iterable[Target], files: Mapping[str, FileRecord],
    inputs: tuple[FileRecord, ...], revision: int,
) -> RunJob:
    """A project check and a profiler read every matching file, a file check its targets."""
    spec = check.spec
    if spec.kind is CheckKind.PROFILE or spec.scope is CheckScope.PROJECT:
        chosen = tuple(readable(files, spec.files))
    else:
        chosen = tuple(files[item.scope] for item in targets if item.scope in files)
    return RunJob(check, chosen, inputs, revision)
